import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


SHOP_TZ = 'Asia/Ho_Chi_Minh'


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
    claim_days = fields.Integer('Hạn quét giao dịch (ngày)', default=3,
                                help='Khách phải quét mã của giao dịch trong bấy nhiêu ngày kể từ lúc mua thì mới được '
                                     'tích điểm. 0 là không giới hạn. Không liên quan tới hạn dùng điểm')
    points_days = fields.Integer('Hạn dùng điểm (ngày)', default=0,
                                 help='Điểm tích được dùng tới hết ngày thứ bấy nhiêu kể từ lúc tích, quá hạn thì mất. '
                                      'Đổi quà sẽ trừ điểm sắp hết hạn trước. 0 là điểm không bao giờ hết hạn. '
                                      'Đổi số này chỉ áp dụng cho điểm tích từ lúc đổi về sau')

    otp_channel = fields.Selection([
        ('test', 'Chạy thử: chỉ quản lý thấy mã OTP'),
        ('email', 'Email'),
        ('zalo', 'Zalo OA (tin nhắn ZNS)'),
        ('http', 'Dịch vụ khác (gọi URL)'),
    ], 'Gửi mã OTP', default='test', required=True)
    otp_email_fallback = fields.Boolean('Gửi không được thì gửi qua email', default=True,
                                        help='Chỉ với khách đã gắn email')
    otp_email_signup = fields.Boolean(
        'Khách mới tự đăng ký bằng email',
        help='Email không chứng minh được khách giữ số điện thoại: ai cũng có thể đăng ký số chưa là thành viên. '
             'Số đã là thành viên thì mã chỉ gửi tới email đã gắn.')
    otp_email_from = fields.Char('Gửi từ địa chỉ', help='Để trống là dùng địa chỉ mặc định của Odoo')

    zalo_app_id = fields.Char('App ID', groups='isd_loyalty.group_manager')
    zalo_secret_key = fields.Char('Secret key', groups='isd_loyalty.group_manager', copy=False)
    zalo_refresh_token = fields.Char('Refresh token', groups='isd_loyalty.group_manager', copy=False,
                                     help='Odoo tự đổi token này mỗi lần dùng, chỉ cần điền một lần')
    zalo_access_token = fields.Char(groups='isd_loyalty.group_manager', copy=False)
    zalo_token_expires_at = fields.Datetime(groups='isd_loyalty.group_manager', copy=False)
    zalo_template_id = fields.Char('ID mẫu tin OTP', groups='isd_loyalty.group_manager')
    zalo_otp_param = fields.Char('Tên tham số chứa mã', default='otp', groups='isd_loyalty.group_manager')

    otp_url = fields.Char('URL dịch vụ gửi tin', groups='isd_loyalty.group_manager')
    otp_authorization = fields.Char('Header Authorization', groups='isd_loyalty.group_manager')

    webhook_url = fields.Char('URL nhận webhook', groups='isd_loyalty.group_manager',
                              help='Odoo gọi địa chỉ này mỗi khi điểm của khách thay đổi')
    webhook_secret = fields.Char('Khoá ký webhook', groups='isd_loyalty.group_manager', copy=False)

    _code_uniq = models.Constraint(
        'unique(code)',
        'Mã chương trình đã được dùng.',
    )
    _amount_positive = models.Constraint(
        'check(amount_per_point > 0)',
        'Số tiền cho 1 điểm phải lớn hơn 0.',
    )
    _claim_days_positive = models.Constraint(
        'check(claim_days >= 0)',
        'Hạn quét giao dịch không được âm.',
    )
    _points_days_positive = models.Constraint(
        'check(points_days >= 0)',
        'Hạn dùng điểm không được âm.',
    )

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

    def write(self, vals):
        if {'zalo_app_id', 'zalo_secret_key', 'zalo_refresh_token'} & set(vals) and 'zalo_access_token' not in vals:
            # The token in hand belongs to the former application
            vals = dict(vals, zalo_access_token=False, zalo_token_expires_at=False)
        return super().write(vals)

    def _uses_email(self):
        self.ensure_one()
        return self.otp_channel == 'email' or (self.otp_channel in ('zalo', 'http') and self.otp_email_fallback)

    def action_test_otp(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Gửi thử mã OTP'),
            'res_model': 'isd.loyalty.otp.test',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_program_id': self.id},
        }

    def _points_for(self, amount):
        self.ensure_one()
        return int(max(amount or 0, 0) // self.amount_per_point)

    @api.model
    def _today(self):
        """Points last until the end of a day as the shops count it."""
        return fields.Date.context_today(self.with_context(tz=SHOP_TZ))
