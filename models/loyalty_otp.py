import hashlib
import hmac
import logging
import secrets
import smtplib
from datetime import timedelta

import requests

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.addons.base.models.ir_mail_server import MailDeliveryException
from odoo.exceptions import UserError
from odoo.tools import formataddr

from .loyalty_program import LoyaltyError

_logger = logging.getLogger(__name__)

VALID_FOR = timedelta(minutes=5)
RESEND_AFTER = timedelta(seconds=60)
MAX_ATTEMPTS = 5
MAX_PER_ADDRESS_HOUR = 5
MAX_PER_IP_HOUR = 100  # every customer of a shop may be behind the same wifi

ZALO_OAUTH = 'https://oauth.zaloapp.com/v4/oa/access_token'
ZALO_SEND = 'https://business.openapi.zalo.me/message/template'
ZALO_BAD_TOKEN = (-124, -216)


class OtpNotSent(Exception):
    """Why a code could not be sent, for the manager and the log. The customer reads a plain sentence."""


class IsdLoyaltyOtp(models.Model):
    """One-time codes that prove a customer holds the phone number they log in with.

    An email proves nothing about a phone number. So a code goes only to the email already tied to the
    member, and a number that is not yet a member signs up by email only when the program allows it.
    """
    _name = 'isd.loyalty.otp'
    _description = 'Loyalty Login Code'
    _order = 'id desc'

    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='cascade')
    phone = fields.Char('Số điện thoại', required=True, index=True)
    email = fields.Char('Email', readonly=True, index='btree_not_null')
    channel = fields.Char('Gửi qua', readonly=True)
    code_hash = fields.Char(required=True, groups=fields.NO_ACCESS)
    test_code = fields.Char('Mã (chạy thử)', readonly=True)
    expires_at = fields.Datetime('Hết hạn', required=True)
    attempts = fields.Integer('Số lần nhập sai')
    used = fields.Boolean('Đã dùng')
    failed = fields.Boolean('Gửi lỗi', readonly=True)
    ip = fields.Char('IP')

    def _hash(self, code):
        key = self.env['ir.config_parameter'].sudo().get_param('database.secret') or ''
        return hmac.new(key.encode(), ('isd_loyalty:%s:%s' % (self.phone, code)).encode(), hashlib.sha256).hexdigest()

    # ------------------------------------------------------------------ asking for a code
    @api.model
    def _request(self, program, phone, ip=None, email=None):
        """Make a code and send it. ``email`` only counts for a number that is not a member yet."""
        Member = self.env['isd.loyalty.member']
        phone = Member._clean_phone(phone)
        member = Member._find(program, phone)
        address = member.email
        if program.otp_channel == 'email' and not address:
            if member or not program.otp_email_signup:
                raise LoyaltyError(_('Số này chưa gắn email. Nhờ nhân viên ở quầy gắn email để đăng nhập.'),
                                   'email_missing', 409)
            address = Member._clean_email(email)
            if not address:
                raise LoyaltyError(_('Nhập email để đăng ký.'), 'email_needed')
        self._check_limits(program, phone, address if program.otp_channel == 'email' else None, ip)

        code = '%06d' % secrets.randbelow(1000000)
        otp = self.create({
            'program_id': program.id, 'phone': phone, 'ip': ip, 'code_hash': 'new',
            'channel': program.otp_channel,
            'email': address if program.otp_channel == 'email' else False,
            'expires_at': fields.Datetime.now() + VALID_FOR,
            'test_code': code if program.otp_channel == 'test' else False,
        })
        otp.code_hash = otp._hash(code)
        try:
            try:
                self._deliver(program, program.otp_channel, phone, address, code)
            except OtpNotSent as error:
                if program.otp_channel == 'email' or not (program._uses_email() and address):
                    raise
                _logger.warning('Loyalty: code of program %s sent by email instead: %s', program.code, error)
                self._deliver(program, 'email', phone, address, code)
                otp.write({'channel': 'email', 'email': address})
        except OtpNotSent as error:
            _logger.warning('Loyalty: no code could be sent for program %s: %s', program.code, error)
            otp.write({'failed': True, 'used': True})
            raise LoyaltyError(_('Không gửi được mã. Vui lòng thử lại sau.'), 'otp_not_sent', 502) from None
        return otp

    def _check_limits(self, program, phone, email, ip):
        now = fields.Datetime.now()
        hour = [('create_date', '>', now - timedelta(hours=1))]
        recent = self.search([('program_id', '=', program.id), ('phone', '=', phone)] + hour)
        sent = recent.filtered(lambda otp: not otp.failed)
        if sent and sent[0].create_date > now - RESEND_AFTER:
            raise LoyaltyError(_('Mã vừa được gửi. Chờ 1 phút rồi thử lại.'), 'too_many_requests', 429)
        if len(recent) >= MAX_PER_ADDRESS_HOUR \
                or (email and self.search_count([('email', '=', email)] + hour) >= MAX_PER_ADDRESS_HOUR) \
                or (ip and self.search_count([('ip', '=', ip)] + hour) >= MAX_PER_IP_HOUR):
            raise LoyaltyError(_('Bạn yêu cầu mã quá nhiều lần. Thử lại sau 1 giờ.'), 'too_many_requests', 429)

    # ------------------------------------------------------------------ sending
    @api.model
    def _deliver(self, program, channel, phone, email, code):
        getattr(self, '_send_%s' % channel)(program.sudo(), phone, email, code)

    def _send_test(self, program, phone, email, code):
        """Nothing leaves the server: a manager reads the code in the backend."""

    def _send_email(self, program, phone, email, code):
        Server = self.env['ir.mail_server'].sudo()
        company_email = program.company_id.email
        sender = program.otp_email_from or Server._get_default_from_address() \
            or (company_email and formataddr((program.name, company_email)))
        if not sender:
            raise OtpNotSent(_('Chưa có địa chỉ gửi. Điền ở ô "Gửi từ địa chỉ".'))
        # build_email up to Odoo 18, _build_email__ from Odoo 19, same arguments
        build_email = getattr(Server, 'build_email', None) or Server._build_email__
        try:
            Server.send_email(build_email(
                email_from=sender, email_to=[email],
                subject=_('%(code)s là mã đăng nhập %(program)s', code=code, program=program.name),
                body=_('Mã đăng nhập %(program)s của bạn là %(code)s, có hiệu lực trong 5 phút.\n\n'
                       'Không đưa mã này cho ai. Nếu bạn không yêu cầu mã, hãy bỏ qua email này.',
                       code=code, program=program.name)))
        except (MailDeliveryException, UserError, smtplib.SMTPException, OSError, AssertionError) as error:
            raise OtpNotSent('Email: %s' % error) from None

    def _send_http(self, program, phone, email, code):
        """POST {phone, code, message} to the gateway of the program."""
        if not program.otp_url:
            raise OtpNotSent(_('Chưa điền URL dịch vụ gửi tin.'))
        headers = {'Authorization': program.otp_authorization} if program.otp_authorization else {}
        try:
            response = requests.post(program.otp_url, headers=headers, timeout=10, json={
                'phone': phone,
                'code': code,
                'message': _('%(code)s la ma dang nhap %(program)s, co hieu luc 5 phut.',
                             code=code, program=program.name),
            })
        except requests.RequestException as error:
            raise OtpNotSent(type(error).__name__) from None  # its text holds the address, maybe with a key
        if not response.ok:
            raise OtpNotSent('HTTP %d' % response.status_code)

    def _send_zalo(self, program, phone, email, code):
        """A ZNS message: the template is approved by Zalo beforehand and holds one parameter, the code."""
        if not program.zalo_template_id:
            raise OtpNotSent(_('Chưa điền ID mẫu tin OTP của Zalo.'))
        token = self._zalo_token(program)
        for last in (False, True):
            answer = self._zalo_post(ZALO_SEND, headers={'access_token': token}, json={
                'phone': '84' + phone[1:],
                'template_id': program.zalo_template_id,
                'template_data': {program.zalo_otp_param or 'otp': code},
                'tracking_id': secrets.token_hex(12),
            })
            if answer.get('error') in ZALO_BAD_TOKEN and not last:
                token = self._zalo_token(program, refused=token)
                continue
            break
        if answer.get('error'):
            raise OtpNotSent('Zalo %s: %s' % (answer.get('error'), answer.get('message')))

    @api.model
    def _zalo_post(self, url, **kwargs):
        try:
            answer = requests.post(url, timeout=10, **kwargs).json()
        except (requests.RequestException, ValueError) as error:
            raise OtpNotSent('Zalo: %s' % type(error).__name__) from None
        return answer if isinstance(answer, dict) else {'error': -1, 'message': 'unexpected answer'}

    @api.model
    def _zalo_token(self, program, refused=None):
        """A usable access token.

        A refresh token works once, and its successor must survive whatever happens to the call that asked
        for it: the exchange has its own database transaction, and one at a time.
        """
        def usable(record):
            return record.zalo_access_token and record.zalo_access_token != refused \
                and record.zalo_token_expires_at and record.zalo_token_expires_at > fields.Datetime.now()

        if usable(program):
            return program.zalo_access_token
        with self.env.registry.cursor() as cr:
            # NO KEY: the caller has just written a code that points to this program
            cr.execute('SELECT id FROM isd_loyalty_program WHERE id = %s FOR NO KEY UPDATE', [program.id])
            fresh = api.Environment(cr, SUPERUSER_ID, {})['isd.loyalty.program'].browse(program.id)
            if usable(fresh):
                return fresh.zalo_access_token
            if not (fresh.zalo_app_id and fresh.zalo_secret_key and fresh.zalo_refresh_token):
                raise OtpNotSent(_('Chưa điền đủ App ID, Secret key và Refresh token của Zalo.'))
            answer = self._zalo_post(ZALO_OAUTH, headers={'secret_key': fresh.zalo_secret_key}, data={
                'app_id': fresh.zalo_app_id,
                'grant_type': 'refresh_token',
                'refresh_token': fresh.zalo_refresh_token,
            })
            if not answer.get('access_token'):
                raise OtpNotSent(_('Zalo không cấp token mới (%s). Lấy Refresh token mới rồi điền lại.',
                                   answer.get('error_name') or answer.get('error') or answer.get('message')))
            fresh.write({
                'zalo_access_token': answer['access_token'],
                'zalo_refresh_token': answer.get('refresh_token') or fresh.zalo_refresh_token,
                'zalo_token_expires_at': fields.Datetime.now()
                + timedelta(seconds=max(int(answer.get('expires_in') or 3600) - 300, 60)),
            })
            return answer['access_token']

    # ------------------------------------------------------------------ checking a code
    @api.model
    def _last(self, program, phone):
        return self.search([('program_id', '=', program.id),
                            ('phone', '=', self.env['isd.loyalty.member']._clean_phone(phone))], limit=1)

    @api.model
    def _verify(self, program, phone, code):
        """The code record when the code is right, else an empty one. A wrong one counts, so the caller
        must not roll back."""
        otp = self._last(program, phone)
        if not otp or otp.used or otp.expires_at < fields.Datetime.now() or otp.attempts >= MAX_ATTEMPTS:
            return self.browse()
        self.env.cr.execute('SELECT id FROM isd_loyalty_otp WHERE id = %s FOR UPDATE', [otp.id])
        if not hmac.compare_digest(otp.code_hash, otp._hash((code or '').strip())):
            otp.attempts += 1
            return self.browse()
        otp.used = True
        return otp

    def _login_member(self):
        """The member this code opens, created when the number is new."""
        self.ensure_one()
        Member = self.env['isd.loyalty.member']
        member = Member._find(self.program_id, self.phone)
        if member and self.email and member.email != self.email:
            # The number became a member, or changed its email, since the code was sent
            raise LoyaltyError(_('Email của số này vừa thay đổi. Hãy lấy mã mới.'), 'email_changed', 409)
        member = member or Member._find_or_create(self.program_id, self.phone, email=self.email)
        member._check_usable()
        return member

    @api.autovacuum
    def _gc_codes(self):
        self.search([('create_date', '<', fields.Datetime.now() - timedelta(days=1))]).unlink()
