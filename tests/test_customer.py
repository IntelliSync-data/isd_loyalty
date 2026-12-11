import re
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, tagged

from .common import LoyaltyCommon


@tagged('post_install', '-at_install')
class TestCustomer(LoyaltyCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()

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
        with patch('odoo.addons.isd_loyalty.models.loyalty_otp.requests.post') as post:
            otp = Otp._request(self.program, '0901234567')
        sent = post.call_args.kwargs
        self.assertFalse(otp.test_code)
        self.assertEqual((sent['json']['phone'], sent['headers']), ('0901234567', {'Authorization': 'key'}))
        self.assertTrue(Otp._verify(self.program, '0901234567', sent['json']['code']))

    def test_unknown(self):
        self.assertEqual(self.url_open('/loyalty/nope').status_code, 404)
        self.assertIn('Không tìm thấy', self.url_open('/loyalty/default/c/nope').text)
        self.assertEqual(self.url_open('/loyalty/reward/%d/image' % self.reward.id).status_code, 404)
        self.assertTrue(self.url_open('/loyalty').url.endswith('/loyalty/default'))
