import re
from datetime import timedelta
from unittest.mock import Mock, patch

from odoo import fields
from odoo.addons.base.models import ir_mail_server
from odoo.exceptions import UserError
from odoo.tests import HttpCase, tagged

from ..models.loyalty_otp import ZALO_OAUTH, OtpNotSent
from .common import LoyaltyCommon

POST = 'odoo.addons.isd_loyalty.models.loyalty_otp.requests.post'
# The class is IrMailServer up to Odoo 18, IrMail_Server from Odoo 19
MAIL = 'odoo.addons.base.models.ir_mail_server.%s.send_email' % next(
    name for name in ('IrMail_Server', 'IrMailServer') if hasattr(ir_mail_server, name))


def _mailed_code(send):
    return re.search(r'\d{6}', str(send.call_args.args[0]['Subject'])).group()


class FakeZalo:
    """Refresh tokens work once, as at Zalo."""

    def __init__(self, error=0):
        self.refresh, self.access, self.error, self.sent = 'R0', None, error, []
        self.exchanges = 0

    def __call__(self, url, headers=None, data=None, json=None, **kwargs):
        answer = Mock()
        if url == ZALO_OAUTH:
            if data['refresh_token'] != self.refresh or headers['secret_key'] != 'secret':
                answer.json.return_value = {'error': -14014, 'error_name': 'Invalid refresh token.'}
            else:
                self.exchanges += 1
                self.refresh, self.access = 'R%d' % self.exchanges, 'A%d' % self.exchanges
                answer.json.return_value = {
                    'access_token': self.access, 'refresh_token': self.refresh, 'expires_in': '90000'}
        elif headers['access_token'] != self.access:
            answer.json.return_value = {'error': -124, 'message': 'Access token invalid'}
        else:
            self.sent.append(json)
            answer.json.return_value = {'error': self.error, 'message': 'x'}
        return answer


@tagged('post_install', '-at_install')
class TestCustomer(LoyaltyCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()
        cls.program.otp_email_from = 'Shop <shop@example.com>'

    def _post(self, path, page, **data):
        data['csrf_token'] = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        response = self.url_open('/loyalty/default' + path, data=data)
        self.assertEqual(response.status_code, 200)
        return response

    def _code(self):
        self.env.invalidate_all()
        return self.env['isd.loyalty.otp'].search([], limit=1).test_code

    def _login(self, phone='0901234567', start='/loyalty/default', **data):
        page = self._post('/otp', self.url_open(start), phone=phone, **data)
        return self._post('/login', page, phone=phone, otp=self._code(), **data)

    def test_claim_from_qr(self):
        sale = self._sale()
        url = '/loyalty/default/c/' + sale.claim_code
        page = self.url_open(url)
        self.assertIn('+150', page.text.replace('<t>', ''))
        self.assertFalse(sale.member_id, 'opening the link gives nothing by itself')
        page = self._login(start=url, claim=sale.claim_code)
        self.assertTrue(page.url.endswith(url))
        self.assertIn('Nhận điểm', page.text)
        page = self._post('/claim', page, claim=sale.claim_code)
        self.env.invalidate_all()
        self.assertEqual((sale.member_id, self.member.balance), (self.member, 150))
        self.assertIn('đã nhận điểm', self.url_open(url).text)

    def test_home(self):
        self._give(1234)
        page = self._login()
        self.assertIn('1.234', page.text)
        self.assertIn('data:image/svg+xml;base64,', page.text)
        self.assertIn('Móc khoá', self.url_open('/loyalty/default?tab=rewards').text)
        self.assertIn('+1234', self.url_open('/loyalty/default?tab=history&page=99').text)
        page = self._post('/profile', page, name='<b>Lan</b>')
        self.assertIn('&lt;b&gt;Lan&lt;/b&gt;', page.text)
        page = self._post('/logout', page)
        self.assertNotIn('1.234', page.text)

    def test_new_member(self):
        self._login('0933333333')
        self.assertTrue(self.env['isd.loyalty.member'].search([('phone', '=', '0933333333')]))

    def test_wrong_code(self):
        page = self._post('/otp', self.url_open('/loyalty/default'), phone='0901234567')
        code = self._code()
        wrong = '%06d' % ((int(code) + 1) % 1000000)
        for _attempt in range(5):
            page = self._post('/login', page, phone='0901234567', otp=wrong)
            self.assertIn('không đúng', page.text)
        page = self._post('/login', page, phone='0901234567', otp=code)
        self.assertIn('không đúng', page.text, 'five mistakes burn the code')
        page = self._post('/otp', page, phone='0901234567')
        self.assertIn('1 phút', page.text)

    def test_code_is_used_once(self):
        page = self._login()
        code = self._code()
        page = self._post('/logout', page)
        self.assertIn('không đúng', self._post('/login', page, phone='0901234567', otp=code).text)

    def test_code_limits(self):
        Otp = self.env['isd.loyalty.otp']
        self.env.cr.execute("SELECT 1")
        for _i in range(5):
            otp = Otp._request(self.program, '0901234567', '1.1.1.1')
            self.env.flush_all()
            self.env.cr.execute("UPDATE isd_loyalty_otp SET create_date = create_date - interval '2 minutes'")
            self.env.invalidate_all()
        self._refused('too_many_requests', Otp._request, self.program, '0901234567', '1.1.1.1')
        otp.expires_at = fields.Datetime.now() - timedelta(seconds=1)
        self.assertFalse(Otp._verify(self.program, '0901234567', otp.test_code))

    def test_gateway(self):
        self.program.write({'otp_channel': 'http', 'otp_url': 'https://sms.example', 'otp_authorization': 'key'})
        Otp = self.env['isd.loyalty.otp']
        with patch(POST) as post:
            otp = Otp._request(self.program, '0901234567')
        sent = post.call_args.kwargs
        self.assertFalse(otp.test_code)
        self.assertEqual((sent['json']['phone'], sent['headers']), ('0901234567', {'Authorization': 'key'}))
        self.assertTrue(Otp._verify(self.program, '0901234567', sent['json']['code']))

    # ---------------------------------------------------------------- email
    def test_email_login(self):
        self.program.otp_channel = 'email'
        page = self._post('/otp', self.url_open('/loyalty/default'), phone='0901234567')
        self.assertIn('chưa gắn email', page.text)
        self.program.otp_email_signup = True
        page = self._post('/otp', page, phone='0901234567', email='thief@example.com')
        self.assertIn('chưa gắn email', page.text, 'a member is never opened by an email typed at login')

        self.member.email = ' Lan@Example.com '
        with patch(MAIL) as send:
            page = self._post('/otp', page, phone='0901234567', email='thief@example.com')
        self.assertEqual(send.call_args.args[0]['To'], 'lan@example.com')
        self.assertIn('tới email của số', page.text)
        self.assertNotIn('lan@example.com', page.text)
        page = self._post('/login', page, phone='0901234567', otp=_mailed_code(send))
        self.assertIn('Đăng xuất', page.text)
        self.assertIn('không hợp lệ', self._post('/profile', page, name='Lan', email='xx').text)
        self._post('/profile', page, name='Lan', email='new@example.com')
        self.env.invalidate_all()
        self.assertEqual(self.member.email, 'new@example.com')

    def test_email_signup(self):
        self.program.write({'otp_channel': 'email', 'otp_email_signup': True})
        page = self._post('/otp', self.url_open('/loyalty/default'), phone='0955555555')
        self.assertIn('chưa là thành viên', page.text)
        with patch(MAIL) as send:
            page = self._post('/otp', page, phone='0955555555', email='moi@example.com')
        code = _mailed_code(send)
        Member = self.env['isd.loyalty.member']
        self.assertFalse(Member.search([('phone', '=', '0955555555')]))
        page = self._post('/login', page, phone='0955555555', otp=code)
        self.assertIn('Đăng xuất', page.text)
        self.assertEqual(Member.search([('phone', '=', '0955555555')]).email, 'moi@example.com')

    def test_email_signup_race(self):
        """The number becomes a member between the code and the login: the points are not opened."""
        self.program.write({'otp_channel': 'email', 'otp_email_signup': True})
        Otp = self.env['isd.loyalty.otp']
        with patch(MAIL) as send:
            Otp._request(self.program, '0955555555', email='a@example.com')
        self.env['isd.loyalty.member'].create({'phone': '0955555555', 'program_id': self.program.id})
        self._refused('email_changed', Otp._verify(self.program, '0955555555', _mailed_code(send))._login_member)

    def test_email_fails(self):
        self.program.otp_channel = 'email'
        self.member.email = 'lan@example.com'
        Otp = self.env['isd.loyalty.otp']
        with patch(MAIL, side_effect=OSError('refused')):
            self._refused('otp_not_sent', Otp._request, self.program, '0901234567')
        with patch(MAIL):
            self.assertTrue(Otp._request(self.program, '0901234567'), 'no wait after a failure')

    # ---------------------------------------------------------------- Zalo
    def _use_zalo(self):
        self.program.write({
            'otp_channel': 'zalo', 'zalo_app_id': '1', 'zalo_secret_key': 'secret', 'zalo_refresh_token': 'R0',
            'zalo_template_id': '777', 'zalo_otp_param': 'ma'})
        self.env.flush_all()

    def test_zalo(self):
        self._use_zalo()
        zalo, Otp = FakeZalo(), self.env['isd.loyalty.otp']
        with patch(POST, zalo):
            otp = Otp._request(self.program, '0901234567')
            self.assertEqual((zalo.sent[0]['phone'], zalo.sent[0]['template_id']), ('84901234567', '777'))
            self.assertTrue(Otp._verify(self.program, '0901234567', zalo.sent[0]['template_data']['ma']))
            self.env.invalidate_all()
            self.assertEqual((self.program.zalo_refresh_token, self.program.zalo_access_token), ('R1', 'A1'))
            Otp._request(self.program, '0902222222')
            self.assertEqual(zalo.exchanges, 1, 'the token is kept')
            zalo.access = 'revoked'
            Otp._request(self.program, '0903333333')
            self.assertEqual((zalo.exchanges, len(zalo.sent)), (2, 3))
        self.assertEqual(otp.channel, 'zalo')
        self.program.zalo_secret_key = 'other'
        self.assertFalse(self.program.zalo_access_token)

    def test_zalo_falls_back(self):
        self._use_zalo()
        self.member.email = 'lan@example.com'
        Otp = self.env['isd.loyalty.otp']
        with patch(POST, FakeZalo(error=-118)), patch(MAIL) as send:
            otp = Otp._request(self.program, '0901234567')
            self.assertEqual(otp.channel, 'email')
            self.assertEqual(Otp._verify(self.program, '0901234567', _mailed_code(send))._login_member(), self.member)
            self._refused('otp_not_sent', Otp._request, self.program, '0902222222')
        self.program.otp_email_fallback = False
        with patch(POST, FakeZalo(error=-118)), patch(MAIL) as send:
            with self.assertRaises(OtpNotSent):
                Otp._deliver(self.program, 'zalo', '0901234567', False, '1')
            self.assertFalse(send.called)

    def test_manager_test_button(self):
        self.program.otp_channel = 'email'
        wizard = self.env['isd.loyalty.otp.test'].create({'program_id': self.program.id, 'email': 'me@example.com'})
        self.assertEqual(wizard.channel, 'email')
        with patch(MAIL) as send:
            self.assertEqual(wizard.action_send()['tag'], 'display_notification')
        self.assertEqual(_mailed_code(send), '123456')
        with patch(MAIL, side_effect=OSError('refused')), self.assertRaisesRegex(UserError, 'refused'):
            wizard.action_send()

    def test_unknown(self):
        self.assertEqual(self.url_open('/loyalty/nope').status_code, 404)
        self.assertIn('Không tìm thấy', self.url_open('/loyalty/default/c/nope').text)
        self.assertEqual(self.url_open('/loyalty/reward/%d/image' % self.reward.id).status_code, 404)
        self.assertTrue(self.url_open('/loyalty').url.endswith('/loyalty/default'))
