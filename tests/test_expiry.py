from datetime import timedelta

from odoo.tests import TransactionCase, tagged

from .common import LoyaltyCommon


@tagged('post_install', '-at_install')
class TestExpiry(LoyaltyCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()
        cls.today = cls.env['isd.loyalty.program']._today()

    def _gain(self, points, days):
        """Points whose last day is ``days`` from today (negative: already gone)."""
        return self.env['isd.loyalty.move']._record({
            'member_id': self.member.id, 'type': 'adjust', 'points': points, 'note': 'test',
            'expires_on': self.today + timedelta(days=days)})

    def test_last_day_from_the_program(self):
        self.assertFalse(self._give(10).expires_on, 'points_days 0: points never expire')
        self.program.points_days = 30
        self.assertEqual(self._give(10).expires_on, self.today + timedelta(days=30))
        self.assertFalse(self._give(-5).expires_on)

    def test_soonest_first(self):
        self._gain(100, 2)
        self._gain(100, 10)
        self._give(-50)
        self.assertEqual((self.member.expiring_points, self.member.expiring_on), (50, self.today + timedelta(days=2)))
        self._give(-60)
        self.assertEqual((self.member.expiring_points, self.member.expiring_on), (90, self.today + timedelta(days=10)))

    def test_same_day_adds_up(self):
        self._gain(100, 3)
        self._gain(50, 3)
        self._give(20)
        self.assertEqual((self.member.expiring_points, self.member.balance), (150, 170))

    def test_undo_takes_back_that_gain(self):
        soon = self._gain(100, 2)
        late = self._gain(100, 10)
        late._reverse()
        self.assertEqual((self.member.expiring_points, self.member.expiring_on), (100, self.today + timedelta(days=2)))
        soon._reverse()
        self.assertEqual((self.member.expiring_points, self.member.balance), (0, 0))

    def test_expired_points_go_before_a_gift(self):
        self._gain(100, -1)
        self._gain(200, 5)
        self.assertEqual(self.member.balance, 300)
        move = self.env['isd.loyalty.move']._redeem(self.member, self.reward)
        self.assertEqual(self.member.balance, 100)
        expired = self.member.move_ids.filtered(lambda m: m.type == 'expire')
        self.assertEqual(expired.points, -100)
        self.assertLess(expired.id, move.id, 'written off before the gift is paid')
        self.assertEqual((self.member.expiring_points, self.member.expiring_on), (100, self.today + timedelta(days=5)))

    def test_not_enough_once_expired(self):
        self._gain(100, -1)
        self._gain(50, 5)
        self._refused('not_enough_points', self.env['isd.loyalty.move']._redeem, self.member, self.reward)

    def test_last_day_still_counts(self):
        self._gain(100, 0)
        self.member._expire_points()
        self.assertEqual(self.member.balance, 100)
        self.assertEqual(self.member.expiring_on, self.today)

    def test_debt_is_paid_first(self):
        self._give(-50)
        self._gain(100, -1)
        self.member._expire_points()
        self.assertEqual(self.member.balance, 0, 'only the 50 that paid nothing expire')

    def test_cron_once(self):
        self._gain(100, -3)
        self._gain(40, 3)
        self.env['isd.loyalty.member']._cron_expire_points()
        self.env['isd.loyalty.member']._cron_expire_points()
        expired = self.member.move_ids.filtered(lambda m: m.type == 'expire')
        self.assertEqual((len(expired), expired.points, self.member.balance), (1, -100, 40))
        self.assertEqual(self.member._api_data()['expiring'],
                         {'points': 40, 'date': (self.today + timedelta(days=3)).isoformat()})

    def test_undo_an_expiry_gives_points_back(self):
        self._gain(100, -1)
        self.member._expire_points()
        expired = self.member.move_ids.filtered(lambda m: m.type == 'expire')
        expired._reverse()
        self.assertEqual(self.member.balance, 100)
        self.member._expire_points()
        self.assertEqual(self.member.balance, 100, 'given back points get a new life')
