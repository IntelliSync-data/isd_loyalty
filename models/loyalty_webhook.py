import hashlib
import hmac
import json
import logging
from datetime import timedelta

import requests

from odoo import api, fields, models, modules

_logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 10


class IsdLoyaltyWebhookEvent(models.Model):
    """Messages to the other system, kept until they are received.

    They are written in the same database transaction as the points, so none is lost and none is sent
    for a change that was rolled back. One may arrive twice: the receiver tells by ``event_id``.
    """
    _name = 'isd.loyalty.webhook.event'
    _description = 'Loyalty Webhook Event'
    _order = 'id desc'

    program_id = fields.Many2one('isd.loyalty.program', 'Chương trình', required=True, ondelete='cascade')
    move_id = fields.Many2one('isd.loyalty.move', 'Sổ điểm', ondelete='cascade')
    payload = fields.Text('Nội dung', required=True)
    state = fields.Selection([('pending', 'Chờ gửi'), ('sent', 'Đã gửi'), ('failed', 'Thất bại')], 'Trạng thái',
                             default='pending', required=True, index=True)
    attempts = fields.Integer('Số lần gửi')
    next_try_at = fields.Datetime('Gửi lại lúc', default=fields.Datetime.now)
    last_error = fields.Char('Lỗi gần nhất')

    @api.model
    def _queue(self, move):
        program = move.program_id.sudo()
        if not program.webhook_url:
            return self
        event = self.sudo().create({
            'program_id': program.id,
            'move_id': move.id,
            'payload': json.dumps({
                'event': 'points.changed',
                'program': program.code,
                'member': move.member_id._api_data(),
                'move': move._api_data(),
            }, ensure_ascii=False),
        })
        self.env.ref('isd_loyalty.cron_send_webhooks').sudo()._trigger()
        return event

    @api.model
    def _cron_send(self, limit=200):
        events = self.search([('state', '=', 'pending'), ('next_try_at', '<=', fields.Datetime.now())],
                             order='id', limit=limit)
        for event in events:
            self.env.cr.execute('SELECT id FROM isd_loyalty_webhook_event WHERE id = %s FOR UPDATE SKIP LOCKED',
                                [event.id])
            if self.env.cr.fetchone():
                event._send()
            if not modules.module.current_test:
                self.env.cr.commit()  # what was received must not be sent again if a later one fails

    def _send(self):
        self.ensure_one()
        program = self.program_id.sudo()
        body = json.dumps(dict(json.loads(self.payload), event_id=self.id), ensure_ascii=False).encode()
        signature = hmac.new((program.webhook_secret or '').encode(), body, hashlib.sha256).hexdigest()
        try:
            response = requests.post(program.webhook_url, data=body, timeout=10, allow_redirects=False, headers={
                'Content-Type': 'application/json',
                'X-Loyalty-Signature': 'sha256=' + signature,
            })
            error = '' if 200 <= response.status_code < 300 else 'HTTP %d' % response.status_code
        except requests.RequestException as problem:
            error = type(problem).__name__
        attempts = self.attempts + 1
        vals = {'attempts': attempts, 'last_error': error or False}
        if not error:
            vals['state'] = 'sent'
        elif attempts >= MAX_ATTEMPTS:
            vals['state'] = 'failed'
        else:
            # 1, 2, 4... minutes, up to 4 hours
            vals['next_try_at'] = fields.Datetime.now() + timedelta(minutes=min(2 ** (attempts - 1), 240))
        self.write(vals)

    def action_retry(self):
        self.check_access('write')
        self.write({'state': 'pending', 'attempts': 0, 'next_try_at': fields.Datetime.now()})
        self.env.ref('isd_loyalty.cron_send_webhooks').sudo()._trigger()

    @api.autovacuum
    def _gc_events(self):
        self.search([('state', '=', 'sent'), ('create_date', '<', fields.Datetime.now() - timedelta(days=30))]).unlink()
