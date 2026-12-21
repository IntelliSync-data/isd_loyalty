from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .loyalty_program import LoyaltyError

TYPES = [('earn', 'Tích điểm'), ('redeem', 'Đổi quà'), ('adjust', 'Chỉnh tay'), ('reverse', 'Hoàn tác'),
         ('expire', 'Hết hạn')]


class IsdLoyaltyMove(models.Model):
    """The ledger. A line is never changed nor deleted: a mistake is corrected by a reverse line."""
    _name = 'isd.loyalty.move'
    _description = 'Loyalty Ledger'
    _order = 'id desc'

    member_id = fields.Many2one('isd.loyalty.member', 'Thành viên', required=True, readonly=True, ondelete='restrict',
                                index=True)
    program_id = fields.Many2one(related='member_id.program_id', store=True, index=True)
    type = fields.Selection(TYPES, 'Loại', required=True, readonly=True)
    points = fields.Integer('Điểm', required=True, readonly=True)
    transaction_id = fields.Many2one('isd.loyalty.transaction', 'Giao dịch', readonly=True, ondelete='restrict',
                                     index='btree_not_null')
    reward_id = fields.Many2one('isd.loyalty.reward', 'Quà', readonly=True, ondelete='restrict')
    branch_id = fields.Many2one('isd.loyalty.branch', 'Chi nhánh', readonly=True, ondelete='set null')
    user_id = fields.Many2one('res.users', 'Nhân viên', readonly=True, ondelete='restrict')
    token_id = fields.Many2one('isd.loyalty.api.token', 'Qua API', readonly=True, ondelete='set null')
    note = fields.Char('Ghi chú', readonly=True)
    idempotency_key = fields.Char(readonly=True, copy=False)
    reversed_move_id = fields.Many2one('isd.loyalty.move', 'Hoàn tác cho', readonly=True, ondelete='restrict')
    reverse_ids = fields.One2many('isd.loyalty.move', 'reversed_move_id')
    is_reversed = fields.Boolean('Đã hoàn tác', compute='_compute_is_reversed', store=True)
    expires_on = fields.Date('Hạn dùng', readonly=True, index='btree_not_null',
                             help='Điểm cộng ở dòng này dùng được tới hết ngày này')

    _points_not_zero = models.Constraint(
        'check(points != 0)',
        'Số điểm phải khác 0.',
    )
    _reversed_once = models.Constraint(
        'unique(reversed_move_id)',
        'Dòng này đã được hoàn tác.',
    )
    _idempotency_uniq = models.Constraint(
        'unique(program_id, idempotency_key)',
        'Yêu cầu này đã được xử lý.',
    )

    def init(self):
        # The last guard against points given twice for the same sale
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS isd_loyalty_move_earn_once
            ON isd_loyalty_move (transaction_id) WHERE type = 'earn'
        """)

    @api.depends('reverse_ids')
    def _compute_is_reversed(self):
        for move in self:
            move.is_reversed = bool(move.reverse_ids)

    @api.depends('type', 'points')
    def _compute_display_name(self):
        labels = dict(TYPES)
        for move in self:
            move.display_name = '%s %+d' % (labels.get(move.type, ''), move.points)

    @api.model_create_multi
    def create(self, vals_list):
        today = self.env['isd.loyalty.program']._today()
        for vals in vals_list:
            if vals.get('points', 0) > 0 and 'expires_on' not in vals:
                days = self.env['isd.loyalty.member'].browse(vals['member_id']).program_id.points_days
                vals['expires_on'] = today + timedelta(days=days) if days else False
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(_('Sổ điểm không sửa được. Hãy dùng Hoàn tác hoặc Chỉnh điểm.'))

    @api.ondelete(at_uninstall=False)
    def _never_delete(self):
        raise UserError(_('Sổ điểm không xoá được. Hãy dùng Hoàn tác hoặc Chỉnh điểm.'))

    @api.model
    def _record(self, vals):
        move = self.create(vals)
        self.env['isd.loyalty.webhook.event']._queue(move)
        return move

    @api.model
    def _redeem(self, member, reward, branch=None, idempotency_key=None, **move_vals):
        """Pay a gift with points. The same ``idempotency_key`` never pays twice."""
        if reward.program_id != member.program_id:
            raise LoyaltyError(_('Quà thuộc chương trình khác.'), 'reward_not_found', 404)
        member._lock()
        if idempotency_key:
            done = self.search([('program_id', '=', member.program_id.id),
                                ('idempotency_key', '=', idempotency_key)], limit=1)
            if done:
                if done.member_id != member or done.reward_id != reward:
                    raise LoyaltyError(_('idempotency_key đã dùng cho yêu cầu khác.'), 'idempotency_mismatch', 409)
                return done
        member._check_usable()
        member._expire_points()
        if member.balance < reward.points:
            raise LoyaltyError(_('Không đủ điểm: cần %(need)s, đang có %(have)s.', need=reward.points,
                                 have=member.balance), 'not_enough_points', 409)
        reward._take_one(branch)
        return self._record({
            'member_id': member.id,
            'type': 'redeem',
            'points': -reward.points,
            'reward_id': reward.id,
            'branch_id': branch.id if branch else False,
            'idempotency_key': idempotency_key or False,
            **move_vals,
        })

    def _reverse(self, note=None, **move_vals):
        """Undo one line with an opposite one; a gift goes back into the stock."""
        self.ensure_one()
        self.member_id._lock()
        if self.type == 'reverse':
            raise LoyaltyError(_('Dòng hoàn tác thì không hoàn tác được nữa.'), 'not_reversible', 409)
        if self.reverse_ids:
            raise LoyaltyError(_('Dòng này đã được hoàn tác rồi.'), 'already_reversed', 409)
        if self.type == 'redeem':
            self.reward_id._put_back()
        return self._record({
            'member_id': self.member_id.id,
            'type': 'reverse',
            'points': -self.points,
            'transaction_id': self.transaction_id.id,
            'reward_id': self.reward_id.id,
            'branch_id': self.branch_id.id,
            'reversed_move_id': self.id,
            'note': note,
            **move_vals,
        })

    def action_reverse(self):
        if not self.env.user.has_group('isd_loyalty.group_manager'):
            raise UserError(_('Chỉ quản lý mới hoàn tác được.'))
        for move in self.sudo():
            if move.type == 'earn':
                # The sale would stay marked as claimed with no points behind it
                move.transaction_id._cancel(user_id=self.env.uid)
            else:
                move._reverse(user_id=self.env.uid)

    def _api_data(self):
        self.ensure_one()
        return {
            'id': self.id,
            'type': self.type,
            'points': self.points,
            'date': self.create_date.isoformat(timespec='seconds') + 'Z',
            'external_ref': self.transaction_id.external_ref or None,
            'reward': {'id': self.reward_id.id, 'name': self.reward_id.name} if self.reward_id else None,
            'branch': self.branch_id.code or None,
            'note': self.note or None,
            'reversed': self.is_reversed,
            'expires_on': self.expires_on.isoformat() if self.expires_on else None,
        }
