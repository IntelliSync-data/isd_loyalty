from odoo import _, fields, models
from odoo.exceptions import UserError


class IsdLoyaltyAdjust(models.TransientModel):
    _name = 'isd.loyalty.adjust'
    _description = 'Adjust Loyalty Points'

    member_id = fields.Many2one('isd.loyalty.member', 'Thành viên', required=True, readonly=True)
    balance = fields.Integer(related='member_id.balance', string='Điểm hiện có')
    points = fields.Integer('Cộng / trừ', required=True, help='Số âm để trừ điểm')
    note = fields.Char('Lý do', required=True)

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('isd_loyalty.group_manager'):
            raise UserError(_('Chỉ quản lý mới chỉnh điểm được.'))
        if not self.points:
            raise UserError(_('Nhập số điểm khác 0.'))
        member = self.member_id.sudo()
        member._lock()
        member._expire_points()
        if member.balance + self.points < 0:
            raise UserError(_('Không trừ quá số điểm đang có (%s).', member.balance))
        self.env['isd.loyalty.move'].sudo()._record({
            'member_id': member.id, 'type': 'adjust', 'points': self.points, 'note': self.note,
            'user_id': self.env.uid,
        })
        return {'type': 'ir.actions.act_window_close'}
