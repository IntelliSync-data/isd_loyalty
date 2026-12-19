import functools
import json
import logging
import re
from datetime import datetime, timezone

import psycopg2

from odoo import http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request

from ..models.loyalty_program import LoyaltyError

_logger = logging.getLogger(__name__)

BASE = '/api/loyalty/v1'
STATES = ('pending', 'paid', 'cancelled')
MAX_PAGE = 100


def _json(data, status=200):
    return request.make_json_response(data, status=status)


def _error(message, code, status):
    return _json({'success': False, 'error': message, 'error_code': code}, status)


def _invalid(message):
    return LoyaltyError(message, 'validation_error', 400)


def api_route(path, methods):
    """A route of the API: token, JSON in, JSON out, and refusals as JSON too.

    The whole call is undone when it is refused. A clash between two calls at the same moment is left to
    Odoo, which runs the call again.
    """
    def decorate(func):
        @http.route(BASE + path, type='http', auth='public', methods=methods, csrf=False, save_session=False)
        @functools.wraps(func)
        def wrapper(self, **kwargs):
            scheme, _sep, token = request.httprequest.headers.get('Authorization', '').partition(' ')
            if scheme.lower() != 'bearer' or not token.strip():
                return _error('Send the token in the header "Authorization: Bearer <token>"', 'missing_token', 401)
            record = request.env['isd.loyalty.api.token']._authenticate(token.strip())
            if not record:
                return _error('Invalid, expired or revoked token', 'unauthorized', 401)
            try:
                with request.env.cr.savepoint():
                    return _json({'success': True, 'data': func(self, record, record.program_id, **kwargs)})
            except LoyaltyError as error:
                return _error(str(error), error.code, error.status)
            except psycopg2.OperationalError:
                raise
            except psycopg2.IntegrityError:
                return _error('The same data was sent twice at once, send it again', 'conflict', 409)
            except (UserError, ValidationError) as error:
                return _error(str(error), 'validation_error', 400)
            except Exception:  # noqa: BLE001 - the caller is a program: always answer in JSON
                _logger.exception('Loyalty API: %s failed', path)
                return _error('Server error', 'server_error', 500)
        return wrapper
    return decorate


def _body(*required):
    try:
        body = json.loads(request.httprequest.get_data() or b'{}')
    except ValueError:
        raise _invalid('The body is not valid JSON') from None
    if not isinstance(body, dict):
        raise _invalid('The JSON body must be an object')
    missing = [key for key in required if body.get(key) in (None, '')]
    if missing:
        raise _invalid('Missing: %s' % ', '.join(missing))
    return body


def _text(body, key, limit=128):
    """A reference may be sent as a number: "123" and 123 are the same one."""
    value = body.get(key)
    if value in (None, ''):
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)) or len(str(value).strip()) > limit:
        raise _invalid('%s must be a text of at most %d characters' % (key, limit))
    return str(value).strip() or None


def _int_arg(kwargs, key, default, low, high):
    try:
        value = int(kwargs.get(key) or default)
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        raise _invalid('%s must be a whole number from %d to %d' % (key, low, high))
    return value


def _date(body, key):
    value = _text(body, key)
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise _invalid('%s must be an ISO 8601 date, like 2026-12-31T10:30:00+07:00' % key) from None
    if moment.tzinfo is None:
        raise _invalid('%s must tell its time zone, like 2026-12-31T10:30:00+07:00' % key)
    return moment.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)


class LoyaltyApi(http.Controller):

    # ------------------------------------------------------------------ sales
    @api_route('/transactions', ['POST'])
    def save_transaction(self, token, program, **kwargs):
        """Create or update a sale. With ``phone``, a paid sale gives its points at once."""
        body = _body('external_ref', 'amount', 'status')
        amount = body['amount']
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 0 <= amount < 1e13:
            raise _invalid('amount must be a number, 0 or more')
        if body['status'] not in STATES:
            raise _invalid('status must be one of: %s' % ', '.join(STATES))
        claim_code = _text(body, 'claim_code')
        if claim_code and not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', claim_code):
            raise _invalid('claim_code must be 16 to 64 letters, digits, - or _')
        transaction = request.env['isd.loyalty.transaction'].sudo()._upsert(
            program, _text(body, 'source') or 'api', _text(body, 'external_ref'), amount, body['status'],
            date=_date(body, 'date'), claim_code=claim_code,
            branch=self._branch(program, _text(body, 'branch'), _text(body, 'branch_name')))
        phone = _text(body, 'phone')
        if phone and transaction.state == 'paid' and not transaction.member_id and not transaction._claim_problem():
            member = request.env['isd.loyalty.member'].sudo()._find_or_create(program, phone, _text(body, 'name'))
            transaction._claim(member, token_id=token.id)
        return transaction._api_data()

    @api_route('/transactions/<string:external_ref>', ['GET'])
    def get_transaction(self, token, program, external_ref, source='api', **kwargs):
        return self._transaction(program, external_ref, source)._api_data()

    # ------------------------------------------------------------------ members
    @api_route('/members', ['POST'])
    def save_member(self, token, program, **kwargs):
        body = _body('phone')
        member = request.env['isd.loyalty.member'].sudo()._find_or_create(
            program, _text(body, 'phone'), _text(body, 'name'), _text(body, 'email', 254))
        member._expire_points()
        return member._api_data()

    @api_route('/members/<string:phone>', ['GET'])
    def get_member(self, token, program, phone, **kwargs):
        return self._member(program, phone)._api_data()

    @api_route('/members/<string:phone>/history', ['GET'])
    def get_history(self, token, program, phone, **kwargs):
        page = _int_arg(kwargs, 'page', 1, 1, 100000)
        size = _int_arg(kwargs, 'page_size', 20, 1, MAX_PAGE)
        domain = [('member_id', '=', self._member(program, phone).id)]
        if kwargs.get('type'):
            if kwargs['type'] not in ('earn', 'redeem', 'adjust', 'reverse', 'expire'):
                raise _invalid('type must be one of: earn, redeem, adjust, reverse, expire')
            domain.append(('type', '=', kwargs['type']))
        Move = request.env['isd.loyalty.move'].sudo()
        return {
            'items': [move._api_data() for move in Move.search(domain, limit=size, offset=(page - 1) * size)],
            'total': Move.search_count(domain),
            'page': page,
            'page_size': size,
        }

    @api_route('/claim', ['POST'])
    def claim(self, token, program, **kwargs):
        """Points of a sale to a member, by the secret code of the QR or by the reference."""
        body = _body('phone')
        code = _text(body, 'claim_code')
        if code:
            transaction = request.env['isd.loyalty.transaction'].sudo().search(
                [('program_id', '=', program.id), ('claim_code', '=', code)], limit=1)
            if not transaction:
                raise LoyaltyError('Transaction not found', 'transaction_not_found', 404)
        elif _text(body, 'external_ref'):
            transaction = self._transaction(program, _text(body, 'external_ref'), _text(body, 'source') or 'api')
        else:
            raise _invalid('Missing: claim_code or external_ref')
        member = request.env['isd.loyalty.member'].sudo()._find_or_create(
            program, _text(body, 'phone'), _text(body, 'name'))
        move = transaction._claim(member, token_id=token.id)
        member._expire_points()
        return {'move': move._api_data(), 'member': member._api_data()}

    # ------------------------------------------------------------------ gifts
    @api_route('/rewards', ['GET'])
    def get_rewards(self, token, program, **kwargs):
        Reward = request.env['isd.loyalty.reward'].sudo()
        return [reward._api_data() for reward in
                Reward.search(Reward._available_domain(program, self._branch(program, kwargs.get('branch'))))]

    @api_route('/redemptions', ['POST'])
    def redeem(self, token, program, **kwargs):
        body = _body('phone', 'reward_id', 'idempotency_key')
        if isinstance(body['reward_id'], bool) or not isinstance(body['reward_id'], int):
            raise _invalid('reward_id must be a whole number')
        reward = request.env['isd.loyalty.reward'].sudo().search(
            [('id', '=', body['reward_id']), ('program_id', '=', program.id)])
        if not reward:
            raise LoyaltyError('Reward not found', 'reward_not_found', 404)
        member = self._member(program, _text(body, 'phone'))
        move = request.env['isd.loyalty.move'].sudo()._redeem(
            member, reward, self._branch(program, _text(body, 'branch')),
            'api:' + _text(body, 'idempotency_key'), token_id=token.id)
        return {'move': move._api_data(), 'member': member._api_data()}

    @api_route('/redemptions/<int:move_id>/cancel', ['POST'])
    def cancel_redemption(self, token, program, move_id, **kwargs):
        move = request.env['isd.loyalty.move'].sudo().search(
            [('id', '=', move_id), ('program_id', '=', program.id), ('type', '=', 'redeem')])
        if not move:
            raise LoyaltyError('Redemption not found', 'redemption_not_found', 404)
        back = move._reverse(_text(_body(), 'note', 255), token_id=token.id)
        return {'move': back._api_data(), 'member': move.member_id._api_data()}

    # ------------------------------------------------------------------ helpers
    def _member(self, program, phone):
        member = request.env['isd.loyalty.member'].sudo()._find(program, phone)
        if not member:
            raise LoyaltyError('Member not found', 'member_not_found', 404)
        member._expire_points()
        return member

    def _transaction(self, program, external_ref, source):
        transaction = request.env['isd.loyalty.transaction'].sudo().search([
            ('program_id', '=', program.id), ('source', '=', source), ('external_ref', '=', external_ref)], limit=1)
        if not transaction:
            raise LoyaltyError('Transaction not found', 'transaction_not_found', 404)
        return transaction

    def _branch(self, program, code, name=None):
        """The branch of this code. With ``name``, an unknown one is created."""
        Branch = request.env['isd.loyalty.branch'].sudo()
        if not code:
            return Branch
        branch = Branch.with_context(active_test=False).search(
            [('program_id', '=', program.id), ('code', '=', code)], limit=1)
        if not branch and name:
            branch = Branch.create({'program_id': program.id, 'code': code, 'name': name})
        if not branch:
            raise LoyaltyError('Branch not found: %s' % code, 'branch_not_found', 404)
        return branch
