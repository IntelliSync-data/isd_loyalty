from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import requests

from odoo.tests import TransactionCase, tagged

from .common import LoyaltyCommon

REF = '7537376218730684401'
URL = 'https://kclick.example.com/photo-download/%s' % REF
# A session of an hour ago, as the portal writes its dates: within the days to claim points
SOLD_AT = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=213296)


class FakeResponse:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data or {}
        self.text = str(data)

    def json(self):
        return self._data


def portal(http_status=200, **data):
    body = {'id': REF, 'amount': 70000.0, 'status': 'active', 'deleted': False,
            'date': SOLD_AT.isoformat().replace('+00:00', 'Z'), 'group_name': 'Huế', **data}
    return patch('odoo.addons.isd_loyalty.models.loyalty_photoapp.requests.get',
                 return_value=FakeResponse(http_status, body))


@tagged('post_install', '-at_install', 'isd_loyalty')
class TestPhotoApp(LoyaltyCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()
        cls.program.write({'photoapp_url': 'https://api.example.com/api/v1/', 'photoapp_token': 'tok'})
        cls.counter = cls.env['isd.loyalty.counter']

    def _scan(self, text=URL):
        return self.counter.resolve(self.program.id, text)['transaction']

    def _claim(self, found, member=None):
        return self.counter.claim(self.program.id, (member or self.member).id, found['id'])

    def test_scan_and_claim(self):
        with portal() as get:
            found = self._scan()
        url, = get.call_args.args
        self.assertEqual(url, 'https://api.example.com/api/v1/loyalty/transactions/%s' % REF)
        self.assertEqual(get.call_args.kwargs['headers'], {'X-Loyalty-Token': 'tok'})
        self.assertEqual((found['ref'], found['amount'], found['points'], found['problem']), (REF, 70000, 70, ''))
        transaction = self.env['isd.loyalty.transaction'].browse(found['id'])
        self.assertEqual(transaction.branch_id.name, 'Huế')
        self.assertEqual(transaction.date, SOLD_AT.replace(tzinfo=None, microsecond=0))

        with portal():
            self.assertEqual(self._claim(found)['points'], 70)
        self.assertEqual(self.member.balance, 70)

        # Claimed: the portal is not asked again, and nobody gets the points twice
        other = self.env['isd.loyalty.member'].create({'phone': '0909999999', 'program_id': self.program.id})
        with portal() as get:
            found = self._scan(REF)
            self._refused('already_claimed', self._claim, found, other)
        get.assert_not_called()
        self.assertTrue(found['problem'])

    def test_paid_after_the_first_scan(self):
        with portal(status='draft', amount=0.0):
            found = self._scan()
        self.assertTrue(found['problem'])
        with portal():
            found = self._scan()
        self.assertEqual(found['problem'], '')
        with portal():
            self.assertEqual(self._claim(found)['points'], 70)

    def test_deleted_between_scan_and_claim(self):
        with portal():
            found = self._scan()
        with portal(deleted=True, amount=0.0):
            self._refused('transaction_cancelled', self._claim, found)
        self.assertEqual(self.member.balance, 0)

    def test_free_session(self):
        with portal(amount=0.0):
            found = self._scan()
            self._refused('no_points', self._claim, found)

    def test_expired(self):
        with portal(date='2020-01-01T00:00:00Z'):
            found = self._scan()
            self._refused('claim_expired', self._claim, found)

    def test_portal_refuses(self):
        with portal(http_status=401):
            self._refused('photoapp_refused', self._scan)
        with portal(http_status=404):
            self._refused('not_found', self._scan)
        with patch('odoo.addons.isd_loyalty.models.loyalty_photoapp.requests.get',
                   side_effect=requests.ConnectionError('down')):
            self._refused('photoapp_unreachable', self._scan)

    def test_other_scans_untouched(self):
        with portal() as get:
            self.assertEqual(self.counter.resolve(self.program.id, self.member.card_code)['member']['id'], self.member.id)
            self.assertIn('new_phone', self.counter.resolve(self.program.id, '0912345678'))
            self._refused('not_found', self.counter.resolve, self.program.id, 'https://shop.example.com/bill/123')
        get.assert_not_called()

    def test_without_portal(self):
        self.program.photoapp_url = False
        with portal() as get:
            self._refused('not_found', self._scan)
        get.assert_not_called()
