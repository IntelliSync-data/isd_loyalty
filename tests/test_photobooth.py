from unittest import SkipTest

from odoo import fields
from odoo.tests import TransactionCase, tagged

from .common import LoyaltyCommon


@tagged('post_install', '-at_install', 'isd_loyalty')
class TestPhotoBooth(LoyaltyCommon, TransactionCase):
    """Prints of ISD PhotoBooth on the same Odoo; skipped where it is not installed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'isd.photobooth.transaction' not in cls.env:
            raise SkipTest('isd_photobooth is not installed')
        cls._setup_loyalty()
        cls.counter = cls.env['isd.loyalty.counter']
        group = cls.env['isd.photobooth.group'].create({'name': 'Huế'})
        cls.booth = cls.env['isd.photobooth'].create({'name': 'Máy 1', 'group_id': group.id})

    def _session(self, **vals):
        return self.env['isd.photobooth.transaction'].create({
            'photo_app_id': self.booth.id, 'price': 70000, 'real_price': 70000,
            'status': 'active', 'payment_provider': 'cash', **vals})

    def _scan(self, text):
        return self.counter.resolve(self.program.id, text)['transaction']

    def test_scan_and_claim(self):
        when = fields.Datetime.now().replace(microsecond=0)
        session = self._session(date=when)
        url = 'https://ehub.example.com/photo-download/%s' % session.transaction_id
        found = self._scan(url)
        self.assertEqual((found['ref'], found['amount'], found['points'], found['problem']),
                         (session.transaction_id, 70000, 70, ''))
        transaction = self.env['isd.loyalty.transaction'].browse(found['id'])
        self.assertEqual(transaction.source, 'photobooth')
        self.assertEqual(transaction.branch_id.name, 'Huế')
        self.assertEqual(transaction.date, when)
        # Typed in lower case, it is the same sale
        self.assertEqual(self._scan(session.transaction_id.lower())['id'], found['id'])

        self.assertEqual(self.counter.claim(self.program.id, self.member.id, found['id'])['points'], 70)
        self.assertEqual(self.member.balance, 70)
        self._refused('already_claimed', self.counter.claim, self.program.id, self.member.id, found['id'])

    def test_no_points(self):
        cases = [
            self._session(payment_provider='free'),
            self._session(status='draft', real_price=0),
            self._session(real_price=20000),
        ]
        amounts = [self._scan(session.transaction_id)['amount'] for session in cases]
        self.assertEqual(amounts, [0, 0, 20000])
        # Paid more than the price: only the price counts
        self.assertEqual(self._scan(self._session(real_price=100000).transaction_id)['amount'], 70000)

    def test_deleted_after_scan(self):
        session = self._session()
        found = self._scan(session.transaction_id)
        session.action_soft_delete()
        self._refused('transaction_cancelled', self.counter.claim, self.program.id, self.member.id, found['id'])

    def test_turned_off(self):
        session = self._session()
        self.program.photobooth_enabled = False
        self._refused('not_found', self.counter.resolve, self.program.id, session.transaction_id)
        # Unknown ids are not taken for a booth sale either
        self.program.photobooth_enabled = True
        self._refused('not_found', self.counter.resolve, self.program.id, 'ABCDEF0123456789')
