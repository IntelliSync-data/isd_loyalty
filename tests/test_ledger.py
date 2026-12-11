import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.loyalty_program import normalize_phone
from .common import LoyaltyCommon


@tagged('post_install', '-at_install')
class TestLedger(LoyaltyCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_loyalty()
        cls.staff = new_test_user(cls.env, 'ly_staff', 'isd_loyalty.group_staff')
        cls.manager = new_test_user(cls.env, 'ly_manager', 'isd_loyalty.group_manager')
        cls.other = new_test_user(cls.env, 'ly_other', 'base.group_user')

    def test_phone(self):
        for text in ('0901234567', '+84901234567', '84 901 234 567', '0901.234.567', '0084901234567'):
            self.assertEqual(normalize_phone(text), '0901234567', text)
        for text in ('', None, '123', 'abc', '12345678901234', '1901234567'):
            self.assertEqual(normalize_phone(text), '', text)

    # ---------------------------------------------------------------- earning
    def test_claim_once(self):
        sale = self._sale()
        self.assertEqual(sale.points, 150)
        sale._claim(self.member)
        self.assertEqual(self.member.balance, 150)
        other = self.env['isd.loyalty.member'].create({'phone': '0909999999', 'program_id': self.program.id})
        self._refused('already_claimed', sale._claim, other)
        self._refused('already_claimed', sale._claim, self.member)
        self.assertEqual((self.member.balance, other.balance), (150, 0))

    def test_claim_refusals(self):
        self._refused('not_paid', self._sale('1', state='pending')._claim, self.member)
        self._refused('transaction_cancelled', self._sale('2', state='cancelled')._claim, self.member)
        self._refused('no_points', self._sale('3', amount=999)._claim, self.member)
        old = self._sale('4', date=fields.Datetime.now() - timedelta(days=3, minutes=1))
        self._refused('claim_expired', old._claim, self.member)
        self.program.claim_days = 0
        old._claim(self.member)
        self.member.active = False
        self._refused('member_locked', self._sale('5')._claim, self.member)

    def test_rate_change_keeps_history(self):
        sale = self._sale()
        sale._claim(self.member)
        self.program.amount_per_point = 10000
        self.env.invalidate_all()
        self.assertEqual((sale.points, self.member.balance), (150, 150))

    def test_upsert(self):
        sale = self._sale(state='pending')
        self.assertEqual(self._sale(amount=200000, state='paid'), sale)
        self.assertEqual((sale.state, sale.points), ('paid', 200))
        self._sale(amount=200000, state='pending')
        self.assertEqual(sale.state, 'paid', 'a late message does not undo the payment')
        sale._claim(self.member)
        self._sale(amount=200000, state='paid')
        self._refused('already_claimed', self._sale, amount=300000)
        self._sale(amount=200000, state='cancelled')
        self.assertEqual((sale.state, self.member.balance), ('cancelled', 0))
        self._sale(amount=200000, state='cancelled')
        self._sale(amount=200000, state='paid')
        self.assertEqual((sale.state, self.member.balance, len(self.member.move_ids)), ('cancelled', 0, 2))

    def test_refund_after_spending(self):
        sale = self._sale()
        sale._claim(self.member)
        self.env['isd.loyalty.move']._redeem(self.member, self.reward)
        sale._cancel()
        self.assertEqual(self.member.balance, -100)
        self._refused('not_enough_points', self.env['isd.loyalty.move']._redeem, self.member, self.reward)

    # ---------------------------------------------------------------- gifts
    def test_redeem(self):
        Move = self.env['isd.loyalty.move']
        self._give(350)
        first = Move._redeem(self.member, self.reward, idempotency_key='a')
        self.assertEqual(Move._redeem(self.member, self.reward, idempotency_key='a'), first)
        self.assertEqual((self.member.balance, self.reward.quantity), (250, 1))
        Move._redeem(self.member, self.reward, idempotency_key='b')
        self._refused('out_of_stock', Move._redeem, self.member, self.reward)
        first._reverse()
        self.assertEqual((self.member.balance, self.reward.quantity), (250, 1))
        self._refused('already_reversed', first._reverse)
        self._refused('not_reversible', first.reverse_ids._reverse)
        self.assertEqual(self.member.total_earned, 0)

    def test_redeem_branch(self):
        self._give(500)
        other = self.env['isd.loyalty.branch'].create({'name': 'Q3', 'code': 'Q3', 'program_id': self.program.id})
        self.reward.branch_ids = self.branch
        self._refused('reward_unavailable', self.env['isd.loyalty.move']._redeem, self.member, self.reward, other)
        self.env['isd.loyalty.move']._redeem(self.member, self.reward, self.branch)

    def test_programs_are_apart(self):
        second = self.env['isd.loyalty.program'].create({'name': 'Spa', 'code': 'spa'})
        twin = self.env['isd.loyalty.member'].create({'phone': '0901234567', 'program_id': second.id})
        self._refused('wrong_program', self._sale()._claim, twin)
        self._refused('reward_not_found', self.env['isd.loyalty.move']._redeem, twin, self.reward)
        with self.assertRaises(ValidationError):
            self.env['isd.loyalty.program'].create({'name': 'x', 'code': 'Có dấu'})

    # ---------------------------------------------------------------- rights
    def test_ledger_is_fixed(self):
        move = self._give(10)
        with self.assertRaises(UserError):
            move.points = 1000
        with self.assertRaises(UserError):
            move.unlink()

    def test_rights(self):
        move = self._give(500)
        for user in (self.staff, self.manager):
            with self.assertRaises(AccessError):
                self.env['isd.loyalty.move'].with_user(user).create(
                    {'member_id': self.member.id, 'type': 'adjust', 'points': 5})
        with self.assertRaises(AccessError):
            self.member.with_user(self.staff).write({'name': 'x'})
        with self.assertRaises(UserError):
            move.with_user(self.staff).action_reverse()
        with self.assertRaises(AccessError):
            self.env['isd.loyalty.adjust'].with_user(self.staff).create(
                {'member_id': self.member.id, 'points': 5, 'note': 'x'})
        with self.assertRaises(AccessError):
            self.env['isd.loyalty.api.token'].with_user(self.staff).generate(self.program.id, 'x')
        with self.assertRaises(AccessError):
            self.program.with_user(self.staff).read(['webhook_secret'])
        with self.assertRaises(AccessError):
            self.env['isd.loyalty.counter'].with_user(self.other).get_setup()
        wizard = self.env['isd.loyalty.adjust'].with_user(self.manager).create(
            {'member_id': self.member.id, 'points': -100, 'note': 'bù'})
        wizard.action_apply()
        self.assertEqual(self.member.balance, 400)
        self.assertEqual(self.member.move_ids[0].user_id, self.manager)
        wizard.points = -401
        with self.assertRaises(UserError):
            wizard.action_apply()
        move.with_user(self.manager).action_reverse()
        self.assertEqual(self.member.balance, -100)

    # ---------------------------------------------------------------- counter
    def test_counter(self):
        counter = self.env['isd.loyalty.counter'].with_user(self.staff)
        pid = self.program.id
        self.assertEqual(counter.get_setup()[0]['branches'], [{'id': self.branch.id, 'name': 'Quận 1'}])
        self.assertEqual(counter.resolve(pid, self.member.card_code.lower())['member']['id'], self.member.id)
        self.assertEqual(counter.resolve(pid, '84901234567')['member']['id'], self.member.id)
        self.assertEqual(counter.resolve(pid, '0988 888 888'), {'new_phone': '0988888888'})
        sale = self._sale('77')
        for text in ('77', sale.claim_code, sale._claim_url(), 'https://old.example/photo-download/77?x=1'):
            self.assertEqual(counter.resolve(pid, text)['transaction']['id'], sale.id, text)
        self._refused('not_found', counter.resolve, pid, 'nothing')
        self._refused('not_found', counter.resolve, pid, '')

        self.assertEqual(counter.claim(pid, self.member.id, sale.id)['points'], 150)
        result = counter.claim_amount(pid, self.member.id, 50000, 'HD1', self.branch.id)
        self.assertEqual((result['points'], result['member']['balance']), (50, 200))
        self.assertEqual(result['member']['moves'][0]['user'], self.staff.name)
        self._refused('already_claimed', counter.claim_amount, pid, self.member.id, 50000, 'HD1')
        self._refused('already_claimed', counter.claim_amount, pid, self.member.id, 50000, '77')
        self.assertEqual(counter.redeem(pid, self.member.id, self.reward.id, 'k')['member']['balance'], 100)
        self.assertEqual(counter.redeem(pid, self.member.id, self.reward.id, 'k')['member']['balance'], 100)
        self.assertEqual(counter.get_rewards(pid)[0]['quantity'], 1)
        self.assertEqual(counter.create_member(pid, '0977777777', 'Minh')['name'], 'Minh')
        self._refused('invalid_email', counter.set_email, pid, self.member.id, 'x')
        self.assertEqual(counter.set_email(pid, self.member.id, 'lan@example.com')['email'], 'lan@example.com')
        self._refused('email_set', counter.set_email, pid, self.member.id, 'me@example.com')
        counter.create_member(pid, '0901234567', 'Khác', 'me@example.com')
        self.assertEqual((self.member.name, self.member.email), ('Lan', 'lan@example.com'))

    # ---------------------------------------------------------------- webhook
    def test_webhook(self):
        self._give(1)
        Event = self.env['isd.loyalty.webhook.event']
        self.assertFalse(Event.search([]), 'no address, no message')
        self.program.write({'webhook_url': 'https://portal.example/hook', 'webhook_secret': 's3cret'})
        self._give(5)
        event = Event.search([])
        self.assertEqual(json.loads(event.payload)['member']['balance'], 6)

        answer = requests.Response()
        answer.status_code = 500
        with patch('odoo.addons.isd_loyalty.models.loyalty_webhook.requests.post', return_value=answer) as post:
            Event._cron_send()
            self.assertEqual((event.state, event.attempts, event.last_error), ('pending', 1, 'HTTP 500'))
            Event._cron_send()
            self.assertEqual(event.attempts, 1, 'it waits before the next try')
            answer.status_code = 200
            event.action_retry()
            Event._cron_send()
        self.assertEqual(event.state, 'sent')
        body = post.call_args.kwargs['data']
        self.assertEqual(post.call_args.kwargs['headers']['X-Loyalty-Signature'],
                         'sha256=' + hmac.new(b's3cret', body, hashlib.sha256).hexdigest())
        self.assertEqual(json.loads(body)['event_id'], event.id)
