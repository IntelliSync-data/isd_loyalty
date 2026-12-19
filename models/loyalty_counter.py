import secrets
from urllib.parse import unquote, urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from .loyalty_member import CARD_PREFIX
from .loyalty_photoapp import PHOTOAPP_SOURCE
from .loyalty_photobooth import PHOTOBOOTH_SOURCE
from .loyalty_program import LoyaltyError, normalize_phone
from .loyalty_transaction import MANUAL_SOURCE


class IsdLoyaltyCounter(models.AbstractModel):
    """What the counter screen calls. The staff has no write access of its own to the points: every
    way to change them goes through these methods, which note who did it."""
    _name = 'isd.loyalty.counter'
    _description = 'Loyalty Counter'

    def _check_staff(self):
        if not self.env.user.has_group('isd_loyalty.group_staff'):
            raise AccessError(_('Bạn không có quyền dùng màn hình quầy.'))

    def _program(self, program_id):
        self._check_staff()
        # Searched with the rights of the user, then used with those of the counter
        program = self.env['isd.loyalty.program'].search([('id', '=', program_id)])
        if not program:
            raise LoyaltyError(_('Không tìm thấy chương trình.'), 'program_not_found', 404)
        return program.sudo()

    def _of_program(self, model, record_id, program):
        record = self.env[model].sudo().search([('id', '=', record_id), ('program_id', '=', program.id)])
        if not record:
            raise LoyaltyError(_('Không tìm thấy dữ liệu, hãy tải lại trang.'), 'not_found', 404)
        return record

    def _branch(self, branch_id, program):
        return self._of_program('isd.loyalty.branch', branch_id, program) if branch_id \
            else self.env['isd.loyalty.branch'].sudo()

    @api.model
    def get_setup(self):
        self._check_staff()
        return [{
            'id': program.id,
            'name': program.name,
            'amount_per_point': program.amount_per_point,
            'uses_email': program._uses_email(),
            'branches': [{'id': b.id, 'name': b.name}
                         for b in self.env['isd.loyalty.branch'].search([('program_id', '=', program.id)])],
        } for program in self.env['isd.loyalty.program'].search([])]

    @api.model
    def resolve(self, program_id, text):
        """What was scanned or typed: a member card, a phone number, the link of a photo or a bill."""
        program = self._program(program_id)
        text = (text or '').strip()
        if text.upper().startswith(CARD_PREFIX):
            member = self.env['isd.loyalty.member'].sudo().search(
                [('program_id', '=', program.id), ('card_code', '=', text.upper())], limit=1)
            if not member:
                raise LoyaltyError(_('Thẻ này không thuộc chương trình.'), 'member_not_found', 404)
            return {'member': self._member_data(member)}

        phone = normalize_phone(text)
        if phone:
            member = self.env['isd.loyalty.member'].sudo()._find(program, phone)
            return {'member': self._member_data(member)} if member else {'new_phone': phone}

        Transaction = self.env['isd.loyalty.transaction'].sudo()
        booth_ref = program._photobooth_ref(text)
        if booth_ref:
            return {'transaction': self._transaction_data(Transaction._from_photobooth(program, booth_ref))}
        photoapp_ref = program._photoapp_ref(text)
        if photoapp_ref:
            return {'transaction': self._transaction_data(Transaction._from_photoapp(program, photoapp_ref))}

        domain = [('program_id', '=', program.id)]
        if '://' in text:
            parts = [unquote(part) for part in urlsplit(text).path.split('/') if part]
            text = parts[-1] if parts else ''
        transactions = text and (Transaction.search(domain + [('claim_code', '=', text)])
                                 or Transaction.search(domain + [('external_ref', '=', text)], limit=2))
        if not transactions:
            raise LoyaltyError(_('Không tìm thấy thành viên hay giao dịch nào khớp.'), 'not_found', 404)
        if len(transactions) > 1:
            raise LoyaltyError(_('Có nhiều giao dịch trùng mã này, hãy quét QR của giao dịch.'), 'ambiguous', 409)
        return {'transaction': self._transaction_data(transactions)}

    @api.model
    def create_member(self, program_id, phone, name=None, email=None):
        program = self._program(program_id)
        return self._member_data(self.env['isd.loyalty.member'].sudo()._find_or_create(program, phone, name, email))

    @api.model
    def set_email(self, program_id, member_id, email):
        """The first email only: who can change it can log in as the member."""
        member = self._of_program('isd.loyalty.member', member_id, self._program(program_id))
        member._lock()
        if member.email:
            raise LoyaltyError(_('Thành viên đã có email. Chỉ quản lý đổi được, ở menu Thành viên.'), 'email_set', 409)
        member.email = email
        return self._member_data(member)

    @api.model
    def claim(self, program_id, member_id, transaction_id):
        program = self._program(program_id)
        member = self._of_program('isd.loyalty.member', member_id, program)
        transaction = self._of_program('isd.loyalty.transaction', transaction_id, program)
        if transaction.source == PHOTOAPP_SOURCE and not transaction.member_id:
            # The session may have been deleted on the portal since it was scanned
            transaction = transaction._from_photoapp(program, transaction.external_ref)
        elif transaction.source == PHOTOBOOTH_SOURCE and not transaction.member_id:
            transaction = transaction._from_photobooth(program, transaction.external_ref)
        move = transaction._claim(member, user_id=self.env.uid)
        return {'points': move.points, 'member': self._member_data(member)}

    @api.model
    def claim_amount(self, program_id, member_id, amount, bill=None, branch_id=None):
        """Points for a sale that no other system sends: the staff types the amount."""
        program = self._program(program_id)
        member = self._of_program('isd.loyalty.member', member_id, program)
        bill = (bill or '').strip()
        Transaction = self.env['isd.loyalty.transaction'].sudo()
        if bill and Transaction.search_count([('program_id', '=', program.id), ('external_ref', '=', bill)], limit=1):
            raise LoyaltyError(_('Số hoá đơn này đã có. Hãy quét hoặc gõ số đó vào ô tìm.'), 'already_claimed', 409)
        transaction = Transaction.create({
            'program_id': program.id,
            'source': MANUAL_SOURCE,
            'external_ref': bill or 'Q-' + secrets.token_hex(5).upper(),
            'amount': amount,
            'state': 'paid',
            'branch_id': self._branch(branch_id, program).id,
        })
        move = transaction._claim(member, user_id=self.env.uid)
        return {'points': move.points, 'member': self._member_data(member)}

    @api.model
    def get_rewards(self, program_id, branch_id=None):
        program = self._program(program_id)
        Reward = self.env['isd.loyalty.reward'].sudo()
        return [{
            'id': reward.id,
            'name': reward.name,
            'points': reward.points,
            'image_url': reward._image_url(),
            'quantity': reward.quantity if reward.limited else None,
        } for reward in Reward.search(Reward._available_domain(program, self._branch(branch_id, program)))]

    @api.model
    def redeem(self, program_id, member_id, reward_id, key, branch_id=None):
        program = self._program(program_id)
        member = self._of_program('isd.loyalty.member', member_id, program)
        reward = self._of_program('isd.loyalty.reward', reward_id, program)
        move = self.env['isd.loyalty.move'].sudo()._redeem(
            member, reward, self._branch(branch_id, program), 'quay:%s' % key if key else None, user_id=self.env.uid)
        return {'points': move.points, 'member': self._member_data(member)}

    def _member_data(self, member):
        def local(value):
            return fields.Datetime.context_timestamp(self, value).strftime('%d/%m/%Y %H:%M')
        member._expire_points()
        return {
            'id': member.id,
            'name': member.name or '',
            'phone': member.phone,
            'email': member.email or '',
            'balance': member.balance,
            'expiring_points': member.expiring_points,
            'expiring_on': member.expiring_on.strftime('%d/%m/%Y') if member.expiring_on else '',
            'active': member.active,
            'moves': [{
                'id': move.id,
                'type': move.type,
                'points': move.points,
                'label': move.reward_id.name or move.transaction_id.external_ref or move.note or '',
                'date': local(move.create_date),
                'user': move.user_id.name or '',
                'reversed': move.is_reversed,
            } for move in self.env['isd.loyalty.move'].sudo().search([('member_id', '=', member.id)], limit=10)],
        }

    def _transaction_data(self, transaction):
        problem = transaction._claim_problem()
        return {
            'id': transaction.id,
            'ref': transaction.external_ref,
            'amount': transaction.amount,
            'points': transaction.points,
            'date': fields.Datetime.context_timestamp(self, transaction.date).strftime('%d/%m/%Y %H:%M'),
            'problem': problem[1] if problem else '',
        }
