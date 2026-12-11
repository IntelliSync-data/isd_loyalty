import json

from odoo.tests import HttpCase, tagged

from .common import LoyaltyCommon


@tagged('post_install', '-at_install')
class TestApi(LoyaltyCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()
        cls.token = cls.env['isd.loyalty.api.token'].generate(cls.program.id, 'test')

    def _call(self, path, body=None, status=200, token=None):
        response = self.url_open(
            '/api/loyalty/v1' + path, data=json.dumps(body) if body is not None else None,
            headers={'Authorization': 'Bearer ' + (token or self.token), 'Content-Type': 'application/json'})
        self.assertEqual(response.status_code, status, response.text)
        answer = response.json()
        self.assertEqual(answer['success'], status == 200)
        return answer['data'] if status == 200 else answer['error_code']

    def test_token(self):
        self.assertEqual(self.url_open('/api/loyalty/v1/rewards').json()['error_code'], 'missing_token')
        self.assertEqual(self._call('/rewards', status=401, token='isdly_nope'), 'unauthorized')
        record = self.env['isd.loyalty.api.token'].search([], limit=1)
        self.assertFalse(record.expires_at)
        self._call('/rewards')
        record.invalidate_recordset()
        self.assertTrue(record.last_used_at)
        record.action_revoke()
        self.assertEqual(self._call('/rewards', status=401), 'unauthorized')

    def test_sale_to_gift(self):
        sale = self._call('/transactions', {'external_ref': 5001, 'amount': 150000, 'status': 'pending', 'branch': 'Q1'})
        self.assertEqual((sale['points'], sale['claimed'], sale['branch']), (150, False, 'Q1'))
        self.assertIn('/loyalty/default/c/' + sale['claim_code'], sale['claim_url'])
        claim = {'phone': '0912345678', 'claim_code': sale['claim_code'], 'name': 'Hoa'}
        self.assertEqual(self._call('/claim', claim, 409), 'not_paid')
        self.assertEqual(self._call('/members/0912345678', status=404), 'member_not_found')
        self._call('/transactions', {'external_ref': '5001', 'amount': 150000, 'status': 'paid'})
        self.assertEqual(self._call('/claim', claim)['member']['balance'], 150)
        self.assertEqual(self._call('/claim', claim, 409), 'already_claimed')
        self.assertEqual(self._call('/transactions/5001')['claimed_by'], '0912345678')

        gift = self._call('/rewards')[0]
        order = {'phone': '+84912345678', 'reward_id': gift['id'], 'idempotency_key': 'order-1'}
        done = self._call('/redemptions', order)
        self.assertEqual(self._call('/redemptions', order)['move']['id'], done['move']['id'])
        self.assertEqual(done['member']['balance'], 50)
        self.assertEqual(self._call('/redemptions', dict(order, idempotency_key='order-2'), 409), 'not_enough_points')
        self.assertEqual(self._call('/redemptions/%d/cancel' % done['move']['id'], {})['member']['balance'], 150)
        history = self._call('/members/0912345678/history?page_size=2')
        self.assertEqual((history['total'], [m['type'] for m in history['items']]), (3, ['reverse', 'redeem']))
        self._call('/transactions', {'external_ref': '5001', 'amount': 150000, 'status': 'cancelled'})
        self.assertEqual(self._call('/members/0912345678')['balance'], 0)

    def test_phone_in_sale(self):
        body = {'external_ref': 'a', 'amount': 20000, 'status': 'paid', 'phone': '0901234567'}
        self.assertTrue(self._call('/transactions', body)['claimed'])
        self._call('/transactions', body)
        self.assertEqual(self._call('/members/0901234567')['balance'], 20)

    def test_branch_by_name(self):
        body = {'external_ref': 'b', 'amount': 1000, 'status': 'paid', 'branch': 'g7', 'branch_name': 'Vincom'}
        self.assertEqual(self._call('/transactions', body)['branch'], 'g7')
        self._call('/transactions', dict(body, branch_name='Other'))
        self.assertEqual(self.env['isd.loyalty.branch'].search([('code', '=', 'g7')]).name, 'Vincom')

    def test_validation(self):
        good = {'external_ref': 'v', 'amount': 1000, 'status': 'paid'}
        for wrong in ({'amount': '1000'}, {'amount': -1}, {'amount': True}, {'status': 'done'}, {'external_ref': ''},
                      {'date': 'today'}, {'date': '2026-12-11T10:00:00'}, {'claim_code': '123'}, {'source': []}):
            self.assertEqual(self._call('/transactions', {**good, **wrong}, 400), 'validation_error', wrong)
        self.assertEqual(self._call('/transactions', {**good, 'branch': 'zz'}, 404), 'branch_not_found')
        self.assertEqual(self._call('/transactions', {**good, 'phone': '12'}, 400), 'invalid_phone')
        self.assertEqual(self._call('/transactions/v', status=404), 'transaction_not_found')
        self.assertEqual(self._call('/transactions', [], 400), 'validation_error')
        self.assertEqual(self._call('/members/0901234567/history?page=x', status=400), 'validation_error')

    def test_other_program(self):
        spa = self.env['isd.loyalty.program'].create({'name': 'Spa', 'code': 'spa'})
        token = self.env['isd.loyalty.api.token'].generate(spa.id, 'spa', 30)
        self._sale('secret')
        self.assertEqual(self._call('/members/0901234567', status=404, token=token), 'member_not_found')
        self.assertEqual(self._call('/transactions/secret', status=404, token=token), 'transaction_not_found')
        self.assertEqual(self._call('/rewards', token=token), [])
