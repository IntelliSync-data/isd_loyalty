import base64

from werkzeug.exceptions import NotFound

from odoo import _, fields, http
from odoo.exceptions import UserError
from odoo.http import request

SESSION_KEY = 'isd_loyalty_members'
PAGE_SIZE = 20

PAGE = {'type': 'http', 'auth': 'public'}


class LoyaltyCustomer(http.Controller):
    """The pages of the customer. Plain forms: they open from any QR scanner, on any phone."""

    # ------------------------------------------------------------------ pages
    @http.route('/loyalty', methods=['GET'], **PAGE)
    def index(self, **kwargs):
        programs = request.env['isd.loyalty.program'].sudo().search([], limit=2)
        if len(programs) != 1:
            raise NotFound()
        return request.redirect('/loyalty/%s' % programs.code)

    @http.route('/loyalty/<string:code>', methods=['GET'], **PAGE)
    def home(self, code, page='1', tab='points', **kwargs):
        program = self._program(code)
        member = self._logged_in(program)
        if not member:
            return self._login_page(program)
        return self._home_page(program, member, page, tab)

    @http.route('/loyalty/<string:code>/c/<string:claim_code>', methods=['GET'], **PAGE)
    def claim_page(self, code, claim_code, **kwargs):
        program = self._program(code)
        transaction = self._transaction(program, claim_code)
        member = self._logged_in(program)
        if not member and transaction and not transaction._claim_problem():
            return self._login_page(program, claim=claim_code, points=transaction.points)
        return self._claim_page(program, member, transaction)

    # ------------------------------------------------------------------ actions
    @http.route('/loyalty/<string:code>/otp', methods=['POST'], **PAGE)
    def send_otp(self, code, phone='', claim=None, email='', **kwargs):
        program = self._program(code)
        try:
            request.env['isd.loyalty.otp'].sudo()._request(
                program, phone, request.httprequest.remote_addr, email)
        except UserError as error:
            reason = getattr(error, 'code', '')
            if reason == 'too_many_requests':
                # The code sent before still works
                return self._login_page(program, claim=claim, phone=phone, step='otp', error=str(error))
            if reason == 'email_needed' or (reason == 'invalid_email' and email):
                return self._login_page(program, claim=claim, phone=phone, step='email',
                                        error=str(error) if email else None)
            return self._login_page(program, claim=claim, phone=phone, error=str(error))
        return self._login_page(program, claim=claim, phone=phone, step='otp')

    @http.route('/loyalty/<string:code>/login', methods=['POST'], **PAGE)
    def login(self, code, phone='', otp='', claim=None, **kwargs):
        program = self._program(code)
        try:
            record = request.env['isd.loyalty.otp'].sudo()._verify(program, phone, otp)
            if not record:
                return self._login_page(program, claim=claim, phone=phone, step='otp',
                                        error=_('Mã không đúng hoặc đã hết hạn.'))
            member = record._login_member()
        except UserError as error:
            return self._login_page(program, claim=claim, phone=phone, error=str(error))
        members = dict(request.session.get(SESSION_KEY) or {})
        members[str(program.id)] = member.id
        request.session[SESSION_KEY] = members
        request.session.should_rotate = True
        return self._redirect(program, claim)

    @http.route('/loyalty/<string:code>/claim', methods=['POST'], **PAGE)
    def claim(self, code, claim='', **kwargs):
        program = self._program(code)
        member = self._logged_in(program)
        if not member:
            return self._redirect(program, claim)
        transaction = self._transaction(program, claim)
        if not transaction:
            return self._claim_page(program, member, transaction)
        try:
            move = transaction._claim(member)
        except UserError:
            return self._claim_page(program, member, transaction)
        return self._claim_page(program, member, transaction, earned=move.points)

    @http.route('/loyalty/<string:code>/profile', methods=['POST'], **PAGE)
    def save_profile(self, code, name='', email='', **kwargs):
        program = self._program(code)
        member = self._logged_in(program)
        if member:
            try:
                member.write({'name': name.strip()[:100] or member.name, 'email': email.strip() or member.email})
            except UserError as error:
                return self._home_page(program, member, '1', 'points', error=str(error))
        return self._redirect(program)

    @http.route('/loyalty/<string:code>/logout', methods=['POST'], **PAGE)
    def logout(self, code, **kwargs):
        program = self._program(code)
        members = dict(request.session.get(SESSION_KEY) or {})
        members.pop(str(program.id), None)
        request.session[SESSION_KEY] = members
        return self._redirect(program)

    # ------------------------------------------------------------------ pictures
    @http.route('/loyalty/reward/<int:reward_id>/image', methods=['GET'], readonly=True, **PAGE)
    def reward_image(self, reward_id, **kwargs):
        reward = request.env['isd.loyalty.reward'].sudo().search([('id', '=', reward_id)])
        if not reward.image_256:
            raise NotFound()
        return request.env['ir.binary']._get_image_stream_from(reward, 'image_256').get_response(max_age=86400)

    @http.route('/loyalty/<string:code>/logo', methods=['GET'], readonly=True, **PAGE)
    def logo(self, code, **kwargs):
        program = self._program(code)
        if not program.logo:
            raise NotFound()
        return request.env['ir.binary']._get_image_stream_from(program, 'logo').get_response(max_age=86400)

    # ------------------------------------------------------------------ helpers
    def _program(self, code):
        program = request.env['isd.loyalty.program'].sudo().search([('code', '=', code)], limit=1)
        if not program:
            raise NotFound()
        return program

    def _logged_in(self, program):
        member_id = (request.session.get(SESSION_KEY) or {}).get(str(program.id))
        member = request.env['isd.loyalty.member'].sudo().search(
            [('id', '=', member_id), ('program_id', '=', program.id)]) if member_id \
            else request.env['isd.loyalty.member'].sudo()
        member._expire_points()
        return member

    def _transaction(self, program, claim_code):
        return request.env['isd.loyalty.transaction'].sudo().search(
            [('program_id', '=', program.id), ('claim_code', '=', claim_code)], limit=1)

    def _redirect(self, program, claim=None):
        # Built from a record, never from what the page sent: no way to send the customer elsewhere
        transaction = self._transaction(program, claim) if claim else None
        return request.redirect('/loyalty/%s%s' % (
            program.code, '/c/' + transaction.claim_code if transaction else ''), code=303)

    def _render(self, template, program, **values):
        response = request.render('isd_loyalty.' + template, {'program': program, 'error': None, **values})
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        return response

    def _login_page(self, program, claim=None, points=0, phone='', step='phone', error=None):
        channel = None
        if step == 'otp':
            channel = request.env['isd.loyalty.otp'].sudo()._last(program, phone).channel
        return self._render('customer_login', program, claim=claim, points=points, phone=phone, step=step, error=error,
                            channel=channel)

    def _claim_page(self, program, member, transaction, earned=0):
        problem = transaction._claim_problem() if transaction else ('not_found', _('Không tìm thấy giao dịch này.'))
        return self._render('customer_claim', program, member=member, transaction=transaction, earned=earned,
                            mine=bool(member and transaction and transaction.member_id == member),
                            problem=problem[1] if problem else None)

    def _home_page(self, program, member, page, tab, error=None):
        Move, Reward = request.env['isd.loyalty.move'].sudo(), request.env['isd.loyalty.reward'].sudo()
        domain = [('member_id', '=', member.id)]
        pages = max(1, -(-Move.search_count(domain) // PAGE_SIZE))
        page = min(max(int(page), 1), pages) if page.isdecimal() else 1
        moves = Move.search(domain, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        vietnam = program.with_context(tz='Asia/Ho_Chi_Minh')
        return self._render(
            'customer_home', program, member=member, page=page, pages=pages, error=error,
            tab=tab if tab in ('points', 'rewards', 'history') else 'points',
            moves=[{
                'points': move.points,
                'title': {'earn': _('Tích điểm'), 'redeem': _('Đổi quà'), 'adjust': _('Điều chỉnh'),
                          'reverse': _('Hoàn tác'), 'expire': _('Điểm hết hạn')}[move.type],
                'detail': move.reward_id.name or move.note or move.transaction_id.external_ref or '',
                'date': fields.Datetime.context_timestamp(vietnam, move.create_date).strftime('%d/%m/%Y %H:%M'),
            } for move in moves],
            rewards=Reward.search(Reward._available_domain(program)),
            qr='data:image/svg+xml;base64,' + base64.b64encode(member._qr_svg().encode()).decode())
