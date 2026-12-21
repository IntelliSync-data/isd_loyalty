import secrets
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools import float_compare

from .loyalty_program import LoyaltyError

MANUAL_SOURCE = 'quay'


class IsdLoyaltyTransaction(models.Model):
    """A sale that can earn points, sent by another system or typed at the counter.

    ``claim_code`` cannot be guessed: it is what the QR code handed to the customer must hold. The
    reference is often a running number, so it is good enough for the staff only.
    """
    _name = 'isd.loyalty.transaction'
    _description = 'Loyalty Transaction'
    _order = 'date desc, id desc'
    _rec_name = 'external_ref'

    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='restrict', index=True,
                                 default=lambda self: self.env['isd.loyalty.program'].search([], limit=1))
    source = fields.Char('Nguồn', required=True, default=MANUAL_SOURCE)
    external_ref = fields.Char('Mã giao dịch', required=True, index=True)
    claim_code = fields.Char('Mã nhận điểm', required=True, readonly=True, copy=False, index=True,
                             default=lambda self: secrets.token_urlsafe(16))
    branch_id = fields.Many2one('isd.loyalty.branch', 'Chi nhánh', ondelete='set null')
    amount = fields.Float('Số tiền', digits=(16, 2), required=True)
    date = fields.Datetime('Ngày', required=True, default=fields.Datetime.now)
    state = fields.Selection([
        ('pending', 'Chờ thanh toán'),
        ('paid', 'Đã thanh toán'),
        ('cancelled', 'Đã huỷ'),
    ], 'Trạng thái', required=True, default='pending', index=True)
    move_ids = fields.One2many('isd.loyalty.move', 'transaction_id', 'Sổ điểm')
    member_id = fields.Many2one('isd.loyalty.member', 'Khách đã nhận điểm', readonly=True, copy=False,
                                ondelete='restrict', index=True)
    claimed_at = fields.Datetime('Nhận điểm lúc', readonly=True, copy=False)
    points = fields.Integer('Điểm', compute='_compute_points')

    _ref_uniq = models.Constraint(
        'unique(program_id, source, external_ref)',
        'Giao dịch này đã có.',
    )
    _claim_uniq = models.Constraint(
        'unique(claim_code)',
        'Mã nhận điểm bị trùng.',
    )
    _amount_positive = models.Constraint(
        'check(amount >= 0)',
        'Số tiền không được âm.',
    )

    @api.depends('amount', 'program_id.amount_per_point', 'move_ids.points')
    def _compute_points(self):
        for transaction in self:
            earned = transaction.move_ids.filtered(lambda m: m.type == 'earn')
            transaction.points = earned.points if earned else transaction.program_id._points_for(transaction.amount)

    def _lock(self):
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute('SELECT id FROM isd_loyalty_transaction WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()

    def _claim_deadline(self):
        self.ensure_one()
        days = self.program_id.claim_days
        return self.date + timedelta(days=days) if days else False

    def _claim_problem(self):
        """Why the points cannot be had: (code, message), or None."""
        self.ensure_one()
        if self.member_id:
            return 'already_claimed', _('Giao dịch này đã được tích điểm rồi.')
        if self.state == 'cancelled':
            return 'transaction_cancelled', _('Giao dịch này đã bị huỷ.')
        if self.state != 'paid':
            return 'not_paid', _('Giao dịch này chưa thanh toán xong.')
        deadline = self._claim_deadline()
        if deadline and fields.Datetime.now() > deadline:
            return 'claim_expired', _('Giao dịch đã quá %s ngày, không tích điểm được nữa.', self.program_id.claim_days)
        if not self.program_id._points_for(self.amount):
            return 'no_points', _('Số tiền chưa đủ để được 1 điểm.')
        return None

    def _claim(self, member, **move_vals):
        """Give the points of this sale to a member, once."""
        self.ensure_one()
        if member.program_id != self.program_id:
            raise LoyaltyError(_('Giao dịch thuộc chương trình khác.'), 'wrong_program')
        self._lock()
        member._lock()
        member._check_usable()
        problem = self._claim_problem()
        if problem:
            raise LoyaltyError(problem[1], problem[0], 409)
        self.write({'member_id': member.id, 'claimed_at': fields.Datetime.now()})
        return self.env['isd.loyalty.move']._record({
            'member_id': member.id,
            'type': 'earn',
            'points': self.program_id._points_for(self.amount),
            'transaction_id': self.id,
            'branch_id': self.branch_id.id,
            **move_vals,
        })

    @api.model
    def _upsert(self, program, source, external_ref, amount, state, date=None, branch=None, claim_code=None):
        """Create a sale or bring it up to date. Messages may come twice or out of order: a paid sale
        does not go back to pending, and a cancelled one stays cancelled."""
        transaction = self.search([('program_id', '=', program.id), ('source', '=', source),
                                   ('external_ref', '=', external_ref)], limit=1)
        if not transaction:
            vals = {
                'program_id': program.id, 'source': source, 'external_ref': external_ref, 'amount': amount,
                'state': state, 'branch_id': branch.id if branch else False,
                'date': date or fields.Datetime.now(),
            }
            if claim_code:
                vals['claim_code'] = claim_code
            return self.create(vals)

        transaction._lock()
        if claim_code and claim_code != transaction.claim_code:
            raise LoyaltyError(_('Giao dịch đã có mã nhận điểm khác.'), 'claim_code_mismatch', 409)
        # The amount of a cancelled sale no longer matters, and must not stop the points from going back
        if state != 'cancelled' and float_compare(amount, transaction.amount, precision_digits=2):
            if transaction.member_id:
                raise LoyaltyError(_('Giao dịch đã tích điểm, không đổi số tiền được.'), 'already_claimed', 409)
            transaction.amount = amount
        vals = {}
        if date and not transaction.member_id:
            vals['date'] = date
        if branch:
            vals['branch_id'] = branch.id
        if vals:
            transaction.write(vals)
        if state == 'cancelled':
            transaction._cancel()
        elif state == 'paid' and transaction.state == 'pending':
            transaction.state = 'paid'
        return transaction

    def _cancel(self, **move_vals):
        """A refunded sale takes its points back, even when that leaves the member below zero."""
        for transaction in self.filtered(lambda t: t.state != 'cancelled'):
            transaction.state = 'cancelled'
            earned = transaction.move_ids.filtered(lambda m: m.type == 'earn' and not m.is_reversed)
            if earned:
                earned._reverse(_('Huỷ giao dịch %s', transaction.external_ref), **move_vals)

    def action_cancel(self):
        self.check_access('write')
        self.sudo()._cancel(user_id=self.env.uid)

    def _claim_url(self):
        self.ensure_one()
        return '%s/loyalty/%s/c/%s' % (self.get_base_url(), self.program_id.code, self.claim_code)

    def _api_data(self):
        self.ensure_one()
        deadline = self._claim_deadline()
        return {
            'external_ref': self.external_ref,
            'source': self.source,
            'amount': self.amount,
            'status': self.state,
            'date': self.date.isoformat() + 'Z',
            'branch': self.branch_id.code or None,
            'points': self.points,
            'claimed': bool(self.member_id),
            'claimed_by': self.member_id.phone or None,
            'claim_until': deadline.isoformat() + 'Z' if deadline else None,
            'claim_code': self.claim_code,
            'claim_url': self._claim_url(),
        }
