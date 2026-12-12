import logging
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

from odoo import _, api, fields, models

from .loyalty_program import LoyaltyError

_logger = logging.getLogger(__name__)

PHOTOAPP_SOURCE = 'photoapp'
# The QR code of a print opens <portal>/photo-download/<transaction id>
DOWNLOAD_PATH = re.compile(r'/photo-download/(\d{1,19})/?$')
PHOTOAPP_ID = re.compile(r'\d{15,19}')


class IsdLoyaltyProgram(models.Model):
    _inherit = 'isd.loyalty.program'

    photoapp_url = fields.Char(
        'Địa chỉ API của portal', groups='isd_loyalty.group_manager',
        help='Ví dụ https://api.kclickphoto.com/api/v1. Khi nhân viên quét QR trên ảnh in, '
             'Odoo hỏi portal số tiền của giao dịch đó rồi quy ra điểm.')
    photoapp_token = fields.Char(
        'Token của portal', groups='isd_loyalty.group_manager', copy=False,
        help='Bằng LOYALTY_API_TOKEN trong file cấu hình của portal')

    def _photoapp_ref(self, text):
        """The transaction id in what was scanned, when this program reads the photo app."""
        self.ensure_one()
        if not self.sudo().photoapp_url:
            return None
        if '://' in text:
            match = DOWNLOAD_PATH.search(urlsplit(text).path)
            return match.group(1) if match else None
        return text if PHOTOAPP_ID.fullmatch(text) else None

    def _photoapp_fetch(self, ref):
        """The transaction of the photo app, brought up to date from the portal."""
        self.ensure_one()
        program = self.sudo()
        try:
            response = requests.get(
                '%s/loyalty/transactions/%s' % (program.photoapp_url.rstrip('/'), ref),
                headers={'X-Loyalty-Token': program.photoapp_token or ''}, timeout=10)
        except requests.RequestException as error:
            _logger.warning('Loyalty: photo app unreachable for %s: %s', ref, error)
            raise LoyaltyError(_('Không kết nối được portal. Thử lại sau.'), 'photoapp_unreachable', 502) from None
        if response.status_code == 404:
            raise LoyaltyError(_('Portal không có giao dịch này.'), 'not_found', 404)
        if response.status_code != 200:
            _logger.warning('Loyalty: photo app answered %s for %s: %s',
                            response.status_code, ref, response.text[:200])
            raise LoyaltyError(_('Portal từ chối (mã %s). Kiểm tra token trong cấu hình chương trình.',
                                 response.status_code), 'photoapp_refused', 502)
        data = response.json()
        if data.get('deleted'):
            state = 'cancelled'
        elif data.get('status') == 'active':
            state = 'paid'
        else:
            state = 'pending'
        date = None
        if data.get('date'):
            moment = datetime.fromisoformat(data['date'].replace('Z', '+00:00'))
            if moment.tzinfo:
                moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
            date = moment.replace(microsecond=0)
        branch = self.env['isd.loyalty.branch'].sudo()
        place = (data.get('group_name') or '').strip()
        if place:
            branch = branch.with_context(active_test=False).search(
                [('program_id', '=', program.id), ('code', '=', place)], limit=1) \
                or branch.create({'program_id': program.id, 'code': place, 'name': place})
        return self.env['isd.loyalty.transaction'].sudo()._upsert(
            program, PHOTOAPP_SOURCE, ref, max(float(data.get('amount') or 0), 0.0), state,
            date=date, branch=branch or None)


class IsdLoyaltyTransaction(models.Model):
    _inherit = 'isd.loyalty.transaction'

    @api.model
    def _from_photoapp(self, program, ref):
        """Read again unless the points were given or the sale is over: the portal may have taken
        the money, or deleted the session, since the last scan."""
        transaction = self.search([('program_id', '=', program.id), ('source', '=', PHOTOAPP_SOURCE),
                                   ('external_ref', '=', ref)], limit=1)
        if transaction and (transaction.member_id or transaction.state == 'cancelled'):
            return transaction
        return program._photoapp_fetch(ref)
