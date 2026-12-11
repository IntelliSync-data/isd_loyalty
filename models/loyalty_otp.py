import hmac
import hashlib
import logging
import secrets
from datetime import timedelta

import requests

from odoo import _, api, fields, models

from .loyalty_program import LoyaltyError

_logger = logging.getLogger(__name__)

VALID_FOR = timedelta(minutes=5)
RESEND_AFTER = timedelta(seconds=60)
MAX_ATTEMPTS = 5
MAX_PER_PHONE_HOUR = 5
MAX_PER_IP_HOUR = 100  # every customer of a shop may be behind the same wifi


class IsdLoyaltyOtp(models.Model):
    """One-time codes that prove a customer holds the phone number they log in with."""
    _name = 'isd.loyalty.otp'
    _description = 'Loyalty Login Code'
    _order = 'id desc'

    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='cascade')
    phone = fields.Char('Số điện thoại', required=True, index=True)
    code_hash = fields.Char(required=True, groups=fields.NO_ACCESS)
    test_code = fields.Char('Mã (chạy thử)', readonly=True)
    expires_at = fields.Datetime('Hết hạn', required=True)
    attempts = fields.Integer('Số lần nhập sai')
    used = fields.Boolean('Đã dùng')
    ip = fields.Char('IP')

    def _hash(self, code):
        key = self.env['ir.config_parameter'].sudo().get_param('database.secret') or ''
        return hmac.new(key.encode(), ('isd_loyalty:%s:%s' % (self.phone, code)).encode(), hashlib.sha256).hexdigest()

    @api.model
    def _request(self, program, phone, ip=None):
        """Make a code and send it."""
        phone = self.env['isd.loyalty.member']._clean_phone(phone)
        now = fields.Datetime.now()
        hour = [('create_date', '>', now - timedelta(hours=1))]
        recent = self.search([('program_id', '=', program.id), ('phone', '=', phone)] + hour)
        if recent and recent[0].create_date > now - RESEND_AFTER:
            raise LoyaltyError(_('Mã vừa được gửi. Chờ 1 phút rồi thử lại.'), 'too_many_requests', 429)
        if len(recent) >= MAX_PER_PHONE_HOUR or (ip and self.search_count([('ip', '=', ip)] + hour) >= MAX_PER_IP_HOUR):
            raise LoyaltyError(_('Bạn yêu cầu mã quá nhiều lần. Thử lại sau 1 giờ.'), 'too_many_requests', 429)
        code = '%06d' % secrets.randbelow(1000000)
        otp = self.create({
            'program_id': program.id, 'phone': phone, 'ip': ip, 'code_hash': 'new',
            'expires_at': now + VALID_FOR,
            'test_code': code if program.otp_channel == 'test' else False,
        })
        otp.code_hash = otp._hash(code)
        getattr(otp, '_send_%s' % program.otp_channel)(code)
        return otp

    def _send_test(self, code):
        """Nothing leaves the server: a manager reads the code in the backend."""

    def _send_http(self, code):
        """POST {phone, code, message} to the gateway of the program."""
        program = self.program_id.sudo()
        if not program.otp_url:
            raise LoyaltyError(_('Chương trình chưa cấu hình dịch vụ gửi tin.'), 'otp_not_configured', 503)
        headers = {'Authorization': program.otp_authorization} if program.otp_authorization else {}
        try:
            response = requests.post(program.otp_url, headers=headers, timeout=10, json={
                'phone': self.phone,
                'code': code,
                'message': _('%(code)s la ma dang nhap %(program)s, co hieu luc 5 phut.',
                             code=code, program=program.name),
            })
            response.raise_for_status()
        except requests.RequestException as error:
            # Not the address nor the body: both hold things that do not belong in a log
            _logger.warning('Loyalty: the OTP gateway of program %s failed: %s', program.code, type(error).__name__)
            raise LoyaltyError(_('Không gửi được mã. Vui lòng thử lại sau.'), 'otp_not_sent', 502) from None

    @api.model
    def _verify(self, program, phone, code):
        """Whether the code is right. A wrong one counts, so the caller must not roll back."""
        phone = self.env['isd.loyalty.member']._clean_phone(phone)
        otp = self.search([('program_id', '=', program.id), ('phone', '=', phone)], limit=1)
        if not otp or otp.used or otp.expires_at < fields.Datetime.now() or otp.attempts >= MAX_ATTEMPTS:
            return False
        self.env.cr.execute('SELECT id FROM isd_loyalty_otp WHERE id = %s FOR UPDATE', [otp.id])
        if not hmac.compare_digest(otp.code_hash, otp._hash((code or '').strip())):
            otp.attempts += 1
            return False
        otp.used = True
        return True

    @api.autovacuum
    def _gc_codes(self):
        self.search([('create_date', '<', fields.Datetime.now() - timedelta(days=1))]).unlink()
