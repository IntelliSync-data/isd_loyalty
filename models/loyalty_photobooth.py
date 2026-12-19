"""Points for the prints of ISD PhotoBooth, when it runs on this same Odoo.

isd_loyalty does not depend on isd_photobooth: everything here checks first
that the photo booth model exists, and the photo app of the portal
(loyalty_photoapp.py) keeps working on its own.
"""
import re
from urllib.parse import urlsplit

from odoo import _, api, fields, models

from .loyalty_program import LoyaltyError

PHOTOBOOTH_SOURCE = 'photobooth'
BOOTH_MODEL = 'isd.photobooth.transaction'
# The QR code of a print opens <odoo>/photo-download/<transaction id>
BOOTH_PATH = re.compile(r'/photo-download/([0-9A-Fa-f]{16})/?$')
BOOTH_ID = re.compile(r'[0-9A-F]{16}')


class IsdLoyaltyProgram(models.Model):
    _inherit = 'isd.loyalty.program'

    photobooth_enabled = fields.Boolean(
        'Tích điểm cho ảnh của ISD PhotoBooth', default=True,
        help='Khi nhân viên quét QR trên ảnh in của các máy chụp ảnh chạy trên Odoo này, '
             'số tiền của giao dịch được quy ra điểm.')
    photobooth_installed = fields.Boolean(compute='_compute_photobooth_installed')

    def _compute_photobooth_installed(self):
        self.photobooth_installed = BOOTH_MODEL in self.env

    def _photobooth_ref(self, text):
        """The transaction id in what was scanned, when it is a print of a booth of this Odoo."""
        self.ensure_one()
        if not self.photobooth_enabled or BOOTH_MODEL not in self.env:
            return None
        if '://' in text:
            match = BOOTH_PATH.search(urlsplit(text).path)
            ref = match.group(1).upper() if match else None
        else:
            ref = text.upper() if BOOTH_ID.fullmatch(text.upper()) else None
        # A ref of the portal could look the same: only take it when the booth has it
        return ref if ref and self._photobooth_session(ref) else None

    def _photobooth_session(self, ref):
        return self.env[BOOTH_MODEL].sudo().with_context(active_test=False).search(
            [('transaction_id', '=', ref)], limit=1)

    def _photobooth_fetch(self, ref):
        """The sale of a print, brought up to date from the photo booth."""
        self.ensure_one()
        program = self.sudo()
        session = self._photobooth_session(ref)
        if not session:
            raise LoyaltyError(_('Máy chụp ảnh không có giao dịch này.'), 'not_found', 404)
        cancelled = bool(session.deleted_on) or not session.active
        if cancelled:
            state = 'cancelled'
        elif session.status == 'active':
            state = 'paid'
        else:
            state = 'pending'
        branch = self.env['isd.loyalty.branch'].sudo()
        place = (session.group_id.name or '').strip()
        if place:
            branch = branch.with_context(active_test=False).search(
                [('program_id', '=', program.id), ('code', '=', place)], limit=1) \
                or branch.create({'program_id': program.id, 'code': place, 'name': place})
        return self.env['isd.loyalty.transaction'].sudo()._upsert(
            program, PHOTOBOOTH_SOURCE, ref, self._photobooth_amount(session), state,
            date=session.date, branch=branch or None)

    @staticmethod
    def _photobooth_amount(session):
        """Same rule as the portal: what was really paid, up to the price; nothing for free,
        unpaid or deleted sessions."""
        if (session.status != 'active' or session.deleted_on or not session.active
                or session.payment_provider == 'free'):
            return 0.0
        return max(min(session.price or 0.0, session.real_price or 0.0), 0.0)


class IsdLoyaltyTransaction(models.Model):
    _inherit = 'isd.loyalty.transaction'

    @api.model
    def _from_photobooth(self, program, ref):
        """Read again unless the points were given or the sale is over."""
        transaction = self.search([('program_id', '=', program.id), ('source', '=', PHOTOBOOTH_SOURCE),
                                   ('external_ref', '=', ref)], limit=1)
        if transaction and (transaction.member_id or transaction.state == 'cancelled'):
            return transaction
        return program._photobooth_fetch(ref)
