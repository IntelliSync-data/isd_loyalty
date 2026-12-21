from odoo import fields, models


class IsdLoyaltyBranch(models.Model):
    _name = 'isd.loyalty.branch'
    _description = 'Loyalty Branch'
    _order = 'name'

    name = fields.Char('Chi nhánh / khu vực', required=True)
    code = fields.Char('Mã', required=True, help='Hệ thống khác gửi mã này qua API')
    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='cascade',
                                 default=lambda self: self.env['isd.loyalty.program'].search([], limit=1))
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint(
        'unique(program_id, code)',
        'Mã chi nhánh đã được dùng.',
    )
