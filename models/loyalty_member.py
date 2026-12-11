import secrets

from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import email_normalize

from .loyalty_program import LoyaltyError, normalize_phone

CARD_PREFIX = 'LYM-'


class IsdLoyaltyMember(models.Model):
    _name = 'isd.loyalty.member'
    _description = 'Loyalty Member'
    _order = 'id desc'
    _rec_names_search = ['phone', 'name']

    name = fields.Char('Họ tên')
    phone = fields.Char('Số điện thoại', required=True, index=True, copy=False)
    email = fields.Char('Email', copy=False, help='Mã đăng nhập gửi tới email này, nên ai đổi được email là vào được tài khoản')
    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='restrict', index=True,
                                 default=lambda self: self.env['isd.loyalty.program'].search([], limit=1))
    partner_id = fields.Many2one('res.partner', 'Liên hệ', ondelete='set null')
    active = fields.Boolean(default=True)
    card_code = fields.Char('Mã thẻ', required=True, readonly=True, copy=False, index=True,
                            default=lambda self: CARD_PREFIX + secrets.token_hex(10).upper())
    move_ids = fields.One2many('isd.loyalty.move', 'member_id', 'Sổ điểm')
    transaction_ids = fields.One2many('isd.loyalty.transaction', 'member_id', 'Giao dịch')
    balance = fields.Integer('Điểm hiện có', compute='_compute_points', store=True)
    total_earned = fields.Integer('Tổng điểm đã tích', compute='_compute_points', store=True)

    _sql_constraints = [
        ('phone_uniq', 'unique(program_id, phone)', 'Số điện thoại này đã là thành viên.'),
        ('card_uniq', 'unique(card_code)', 'Mã thẻ bị trùng.'),
    ]

    @api.depends('name', 'phone')
    def _compute_display_name(self):
        for member in self:
            member.display_name = '%s (%s)' % (member.name, member.phone) if member.name else member.phone

    @api.depends('move_ids.points', 'move_ids.is_reversed')
    def _compute_points(self):
        for member in self:
            moves = member.move_ids
            member.balance = sum(moves.mapped('points'))
            member.total_earned = sum(moves.filtered(lambda m: m.type == 'earn' and not m.is_reversed).mapped('points'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals['phone'] = self._clean_phone(vals.get('phone'))
            vals['email'] = self._clean_email(vals.get('email'))
        return super().create(vals_list)

    def write(self, vals):
        if 'phone' in vals:
            vals = dict(vals, phone=self._clean_phone(vals['phone']))
        if 'email' in vals:
            vals = dict(vals, email=self._clean_email(vals['email']))
        if 'program_id' in vals and self.filtered(lambda m: m.program_id.id != vals['program_id']).move_ids:
            raise ValidationError(_('Thành viên đã có điểm thì không chuyển chương trình được.'))
        return super().write(vals)

    @api.model
    def _clean_phone(self, phone):
        clean = normalize_phone(phone)
        if not clean:
            raise LoyaltyError(_('Số điện thoại không hợp lệ.'), 'invalid_phone')
        return clean

    @api.model
    def _clean_email(self, email):
        if not (email or '').strip():
            return False
        clean = email_normalize(email)
        if not clean:
            raise LoyaltyError(_('Email không hợp lệ.'), 'invalid_email')
        return clean

    @api.model
    def _find(self, program, phone):
        return self.with_context(active_test=False).search(
            [('program_id', '=', program.id), ('phone', '=', self._clean_phone(phone))], limit=1)

    @api.model
    def _find_or_create(self, program, phone, name=None, email=None):
        """What is already known of a member is never replaced: the email opens the account."""
        member = self._find(program, phone)
        if not member:
            member = self.create({'program_id': program.id, 'phone': phone, 'name': (name or '').strip() or False,
                                  'email': email})
        if name and not member.name:
            member.name = name.strip()
        if email and not member.email:
            member.email = email
        return member

    def _check_usable(self):
        self.ensure_one()
        if not self.active:
            raise LoyaltyError(_('Thành viên này đang bị khoá.'), 'member_locked', 409)

    def _lock(self):
        """Serialize everything that changes the points of a member: two gifts asked for at the
        same moment must not both be paid with the same points."""
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute('SELECT id FROM isd_loyalty_member WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()

    def _qr_svg(self):
        """The member card. Drawn as SVG: a PNG needs a graphics library that many servers miss."""
        self.ensure_one()
        code = QRCode(None, QRErrorCorrectLevel.M)  # None: the smallest size that fits
        code.addData(self.card_code)
        code.make()
        side = code.getModuleCount()
        path = ''.join('M%d %dh1v1h-1z' % (x + 4, y + 4)
                       for y in range(side) for x in range(side) if code.isDark(y, x))
        return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" shape-rendering="crispEdges">'
                '<path fill="#fff" d="M0 0h100v100H0z"/><path d="%s"/></svg>') % (side + 8, side + 8, path)

    def _api_data(self):
        self.ensure_one()
        return {
            'phone': self.phone,
            'name': self.name or None,
            'email': self.email or None,
            'balance': self.balance,
            'total_earned': self.total_earned,
            'card_code': self.card_code,
            'active': self.active,
        }

    def action_adjust(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Chỉnh điểm'),
            'res_model': 'isd.loyalty.adjust',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_member_id': self.id},
        }
