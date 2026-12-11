import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class LoyaltyError(UserError):
    """A refusal with a stable code, so that the API can answer it to programs."""

    def __init__(self, message, code, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def normalize_phone(phone):
    """'+84 989-167-221' -> '0989167221', or '' when it is not a Vietnamese number."""
    digits = re.sub(r'[\s().\-]', '', str(phone or ''))
    digits = re.sub(r'^(\+84|0084)', '0', digits)
    if re.fullmatch(r'84\d{9}', digits):
        digits = '0' + digits[2:]
    return digits if re.fullmatch(r'0\d{9,10}', digits) else ''


class IsdLoyaltyProgram(models.Model):
    """The rules of one brand. Members, gifts, transactions and API tokens belong to a program."""
    _name = 'isd.loyalty.program'
    _description = 'Loyalty Program'
    _order = 'sequence, id'

    name = fields.Char('Tên chương trình', required=True)
    code = fields.Char('Mã trên đường dẫn', required=True, copy=False,
                       help='Trang của khách nằm ở /loyalty/<mã>')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', 'Công ty', required=True, default=lambda self: self.env.company)
    logo = fields.Image('Logo', max_width=512, max_height=512)
    color = fields.Char('Màu chính', default='#5b3df5')
    customer_url = fields.Char('Trang của khách', compute='_compute_customer_url')

    amount_per_point = fields.Integer('Số tiền cho 1 điểm', default=1000, required=True,
                                      help='1000: cứ 1.000đ được 1 điểm, phần lẻ bỏ đi')
    claim_days = fields.Integer('Hạn tích điểm (ngày)', default=3,
                                help='Tính từ lúc giao dịch. 0 là không giới hạn')

    otp_channel = fields.Selection([
        ('test', 'Chạy thử: chỉ quản lý thấy mã OTP'),
        ('http', 'Gửi qua dịch vụ SMS / Zalo (gọi URL)'),
    ], 'Gửi mã OTP', default='test', required=True)
    otp_url = fields.Char('URL dịch vụ gửi tin', groups='isd_loyalty.group_manager')
    otp_authorization = fields.Char('Header Authorization', groups='isd_loyalty.group_manager')

    webhook_url = fields.Char('URL nhận webhook', groups='isd_loyalty.group_manager',
                              help='Odoo gọi địa chỉ này mỗi khi điểm của khách thay đổi')
    webhook_secret = fields.Char('Khoá ký webhook', groups='isd_loyalty.group_manager', copy=False)

    _sql_constraints = [
        ('code_uniq', 'unique(code)', 'Mã chương trình đã được dùng.'),
        ('amount_positive', 'check(amount_per_point > 0)', 'Số tiền cho 1 điểm phải lớn hơn 0.'),
        ('claim_days_positive', 'check(claim_days >= 0)', 'Hạn tích điểm không được âm.'),
    ]

    @api.depends('code')
    def _compute_customer_url(self):
        base = self.get_base_url() if self else ''
        for program in self:
            program.customer_url = '%s/loyalty/%s' % (base, program.code) if program.code else False

    @api.constrains('code')
    def _check_code(self):
        for program in self:
            if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}', program.code or ''):
                raise ValidationError(_('Mã chương trình chỉ gồm chữ thường không dấu, số và dấu gạch ngang.'))

    @api.constrains('color')
    def _check_color(self):
        for program in self:
            if program.color and not re.fullmatch(r'#[0-9a-fA-F]{6}', program.color):
                raise ValidationError(_('Màu phải có dạng #5b3df5.'))

    def _points_for(self, amount):
        self.ensure_one()
        return int(max(amount or 0, 0) // self.amount_per_point)
