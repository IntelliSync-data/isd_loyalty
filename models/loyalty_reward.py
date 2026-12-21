from odoo import _, fields, models

from .loyalty_program import LoyaltyError


class IsdLoyaltyReward(models.Model):
    _name = 'isd.loyalty.reward'
    _description = 'Loyalty Reward'
    _order = 'points, id'

    name = fields.Char('Tên quà', required=True)
    description = fields.Text('Mô tả')
    image = fields.Image('Hình', max_width=1024, max_height=1024)
    image_256 = fields.Image('Hình nhỏ', related='image', max_width=256, max_height=256, store=True)
    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='restrict', index=True,
                                 default=lambda self: self.env['isd.loyalty.program'].search([], limit=1))
    points = fields.Integer('Điểm cần đổi', required=True)
    branch_ids = fields.Many2many('isd.loyalty.branch', string='Chỉ ở chi nhánh',
                                  domain="[('program_id', '=', program_id)]", help='Để trống là đổi được ở mọi nơi')
    limited = fields.Boolean('Giới hạn số lượng')
    quantity = fields.Integer('Còn lại')
    active = fields.Boolean(default=True)

    _points_positive = models.Constraint(
        'check(points > 0)',
        'Điểm cần đổi phải lớn hơn 0.',
    )
    _quantity_positive = models.Constraint(
        'check(quantity >= 0)',
        'Số lượng quà không được âm.',
    )

    def _available_domain(self, program, branch=None):
        domain = [('program_id', '=', program.id), '|', ('limited', '=', False), ('quantity', '>', 0)]
        if branch:
            domain += ['|', ('branch_ids', '=', False), ('branch_ids', 'in', branch.ids)]
        return domain

    def _take_one(self, branch=None):
        """Check the gift can be given and take it out of the stock."""
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute('SELECT id FROM isd_loyalty_reward WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()
        if not self.active:
            raise LoyaltyError(_('Quà này không còn áp dụng.'), 'reward_unavailable', 409)
        if branch and self.branch_ids and branch not in self.branch_ids:
            raise LoyaltyError(_('Quà này không áp dụng ở chi nhánh %s.', branch.name), 'reward_unavailable', 409)
        if self.limited:
            if self.quantity <= 0:
                raise LoyaltyError(_('Quà này đã hết.'), 'out_of_stock', 409)
            self.quantity -= 1

    def _put_back(self):
        for reward in self.filtered('limited'):
            reward.quantity += 1

    def _image_url(self):
        self.ensure_one()
        return '/loyalty/reward/%d/image?v=%d' % (self.id, self.write_date.timestamp()) if self.image_256 else None

    def _api_data(self):
        self.ensure_one()
        path = self._image_url()
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description or None,
            'points': self.points,
            'image_url': self.get_base_url() + path if path else None,
            'quantity': self.quantity if self.limited else None,
            'branches': self.branch_ids.mapped('code'),
        }
