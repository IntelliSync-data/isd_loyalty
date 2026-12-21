import hashlib
import secrets
from datetime import timedelta

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import mute_logger

TOKEN_PREFIX = 'isdly_'
LAST_USED_EVERY = timedelta(minutes=5)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class IsdLoyaltyApiToken(models.Model):
    """A key to the API of one program. Only its hash is stored: the key is shown once, when made."""
    _name = 'isd.loyalty.api.token'
    _description = 'Loyalty API Token'
    _order = 'id desc'

    name = fields.Char('Dùng ở đâu', required=True)
    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='cascade')
    token_hash = fields.Char(required=True, readonly=True, copy=False, index=True, groups=fields.NO_ACCESS)
    token_hint = fields.Char(readonly=True, copy=False)
    expires_at = fields.Datetime('Hết hạn', readonly=True, copy=False, help='Để trống là vô hạn')
    revoked = fields.Boolean('Đã thu hồi', readonly=True, copy=False)
    last_used_at = fields.Datetime('Dùng gần nhất', readonly=True, copy=False)

    _token_hash_uniq = models.Constraint(
        'unique(token_hash)',
        'Token đã tồn tại.',
    )

    def _is_valid(self):
        self.ensure_one()
        return not self.revoked and self.program_id.active \
            and (not self.expires_at or self.expires_at > fields.Datetime.now())

    @api.model
    def generate(self, program_id, name, days=None):
        """Make a token and return it in clear, the only time it can be read. No ``days``: for ever."""
        self.check_access('create')
        name = (name or '').strip()
        program = self.env['isd.loyalty.program'].browse(program_id).exists()
        if not program:
            raise UserError(_('Chọn chương trình.'))
        if not name:
            raise UserError(_('Đặt tên cho token để sau này biết nó dùng ở đâu.'))
        if days and (not isinstance(days, int) or not 1 <= days <= 3650):
            raise UserError(_('Số ngày phải từ 1 đến 3650.'))
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        self.sudo().create({
            'name': name,
            'program_id': program.id,
            'token_hash': _hash(token),
            'token_hint': token[:len(TOKEN_PREFIX) + 4] + '…',
            'expires_at': fields.Datetime.now() + timedelta(days=days) if days else False,
        })
        return token

    def action_revoke(self):
        self.check_access('write')
        self.sudo().revoked = True

    @api.model
    def _authenticate(self, token):
        record = self.sudo().search([('token_hash', '=', _hash(token))], limit=1) if token else self.sudo()
        if not record or not record._is_valid():
            return self.sudo()
        record._touch()
        return record

    def _touch(self):
        """Note the use, at most every few minutes; parallel calls must not wait for one another."""
        now = fields.Datetime.now()
        if self.last_used_at and now - self.last_used_at < LAST_USED_EVERY:
            return
        try:
            with mute_logger('odoo.sql_db'), self.env.cr.savepoint():
                self.env.cr.execute(
                    'SELECT id FROM isd_loyalty_api_token WHERE id = %s FOR UPDATE SKIP LOCKED', [self.id])
                if self.env.cr.fetchone():
                    self.last_used_at = now
                    self.flush_recordset(['last_used_at'])
        except psycopg2.OperationalError:
            self.invalidate_recordset(['last_used_at'])  # another call has just noted it

    @api.model
    def get_docs_data(self):
        def local(value):
            return fields.Datetime.context_timestamp(self, value).strftime('%d/%m/%Y %H:%M') if value else ''
        self.check_access('read')
        return {
            'programs': [{'id': p.id, 'name': p.name, 'code': p.code}
                         for p in self.env['isd.loyalty.program'].search([])],
            'tokens': [{
                'id': token.id,
                'name': token.name,
                'program': token.program_id.name,
                'hint': token.token_hint,
                'expires_at': local(token.expires_at),
                'last_used_at': local(token.last_used_at),
                'state': 'revoked' if token.revoked else 'active' if token._is_valid() else 'expired',
            } for token in self.search([])],
        }
