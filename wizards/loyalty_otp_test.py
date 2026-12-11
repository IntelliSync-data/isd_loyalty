from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.loyalty_otp import OtpNotSent


class IsdLoyaltyOtpTest(models.TransientModel):
    _name = 'isd.loyalty.otp.test'
    _description = 'Test Loyalty Login Code'

    program_id = fields.Many2one('isd.loyalty.program', required=True, readonly=True)
    channel = fields.Selection([('email', 'Email'), ('zalo', 'Zalo OA'), ('http', 'Dịch vụ khác')], 'Gửi qua',
                               compute='_compute_channel', store=True, readonly=False)
    email = fields.Char('Email nhận', default=lambda self: self.env.user.email)
    phone = fields.Char('Số điện thoại nhận')

    @api.depends('program_id')
    def _compute_channel(self):
        for wizard in self:
            channel = wizard.program_id.otp_channel
            wizard.channel = channel if channel != 'test' else 'email'

    def action_send(self):
        self.ensure_one()
        Member = self.env['isd.loyalty.member']
        email, phone = False, False
        if self.channel == 'email':
            email = Member._clean_email(self.email)
            if not email:
                raise UserError(_('Nhập email nhận.'))
        else:
            phone = Member._clean_phone(self.phone)
        try:
            self.env['isd.loyalty.otp'].sudo()._deliver(self.program_id, self.channel, phone, email, '123456')
        except OtpNotSent as error:
            raise UserError(_('Gửi không được.\n%s', error)) from None
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': _('Đã gửi mã thử 123456 tới %s.', email or phone),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
