from odoo.addons.isd_loyalty.models.loyalty_program import LoyaltyError


class LoyaltyCommon:

    @classmethod
    def _setup_loyalty(cls):
        cls.program = cls.env.ref('isd_loyalty.program_default')
        cls.branch = cls.env['isd.loyalty.branch'].create({'name': 'Quận 1', 'code': 'Q1', 'program_id': cls.program.id})
        cls.member = cls.env['isd.loyalty.member'].create({
            'name': 'Lan', 'phone': '+84 901-234-567', 'program_id': cls.program.id})
        cls.reward = cls.env['isd.loyalty.reward'].create({
            'name': 'Móc khoá', 'points': 100, 'program_id': cls.program.id, 'limited': True, 'quantity': 2})

    @classmethod
    def _sale(cls, ref='1001', amount=150999, state='paid', **kwargs):
        return cls.env['isd.loyalty.transaction']._upsert(cls.program, 'api', ref, amount, state, **kwargs)

    @classmethod
    def _give(cls, points, member=None):
        return cls.env['isd.loyalty.move']._record({
            'member_id': (member or cls.member).id, 'type': 'adjust', 'points': points, 'note': 'test'})

    def _refused(self, code, func, *args, **kwargs):
        with self.assertRaises(LoyaltyError) as caught:
            func(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
