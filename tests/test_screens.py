from odoo.tests import HttpCase, tagged

from .common import LoyaltyCommon


@tagged('post_install', '-at_install')
class TestScreens(LoyaltyCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()

    def test_counter(self):
        self._sale('1001')
        self.start_tour('/odoo/action-isd_loyalty.action_counter', 'isd_loyalty_counter', login='admin')
        self.env.invalidate_all()
        self.assertEqual(self.member.balance, 90)

    def test_api_docs(self):
        self.start_tour('/odoo/action-isd_loyalty.action_api_docs', 'isd_loyalty_api_docs', login='admin')
        self.assertTrue(self.env['isd.loyalty.api.token'].search([('name', '=', 'Portal'), ('revoked', '=', True)]))


@tagged('post_install', '-at_install')
class TestScreensPhone(TestScreens):
    browser_size = '375x667'
    touch_enabled = True
