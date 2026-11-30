"""Optional integration test: disposable PostgreSQL and simulated Gmail only."""
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from app import plan_email_executor as executor


@unittest.skipUnless(os.getenv('PLAN_EMAIL_TEST_DB_URL'), 'requires disposable PLAN_EMAIL_TEST_DB_URL')
class PlanEmailPostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['PLAN_EMAIL_TEST_DB_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.day = datetime.now(ZoneInfo('America/Toronto')).date() + timedelta(days=7)
        self.customer = self.one("insert into customers(name,ap_email) values ('Fixture','ap@example.test') returning id")['id']
        self.invoice = self.one("insert into invoices(invoice_number,customer_id,subtotal,hst,amount,issued_date,due_date,status) "
            "values ('LIVE-TEST',%s,100,0,100,%s,%s,'sent') returning id", (self.customer, self.day-timedelta(days=30), self.day))['id']
        self.term = {'type': 'reminder', 'target_type': 'invoice', 'target_id': self.invoice, 'pay_by': self.day.isoformat(), 'cost': 0}
        report = {'case_key': 'integration-email', 'status': 'act', 'forecast': {'trigger': 'manual',
                  'n_simulations': 10, 'shortfall_probability': 0.5},
                  'recommendation': {'status': 'awaiting_approval', 'actions': [self.term]}}
        saved = self.one('select save_cash_risk_case(%s) as report', (Jsonb(report),))['report']
        self.action_id = saved['action_ids'][0]

    def one(self, sql, args=()):
        return self.conn.execute(sql, args).fetchone()

    def get_action(self, action_id):
        return self.one('select * from actions where id=%s', (action_id,))

    def get_action_plan(self, plan_id):
        plan = self.one('select * from action_plans where id=%s', (plan_id,))
        decision = self.one('select * from action_plan_decisions where plan_id=%s', (plan_id,))
        return {**plan, 'action_plan_decisions': [decision] if decision else []}

    def get_customer(self, customer_id):
        return self.one('select * from customers where id=%s', (customer_id,))

    def get_recent_actions(self, days): return []

    def claim_plan_email(self, action_id, details, invoice, recipient, sender, subject, body, message_id):
        return self.one('select claim_plan_email(%s,%s,%s,%s,%s,%s,%s,%s) as result',
            (action_id, Jsonb(details), Jsonb(invoice), recipient, sender, subject, body, message_id))['result']

    def complete_plan_email(self, action_id, message_id, gmail_id):
        return self.one('select complete_plan_email(%s,%s,%s) as result', (action_id, message_id, gmail_id))['result']

    def test_approval_send_and_record_are_connected(self):
        invoice = {'id': self.invoice, 'customer_id': self.customer, 'invoice_number': 'LIVE-TEST',
                   'due_date': self.day.isoformat(), 'amount_outstanding': 100.0, 'status': 'sent'}
        with patch.object(executor, 'db', self), patch.object(executor, '_open_invoice', return_value=invoice), \
             patch.object(executor.control, 'check'), patch.object(executor.guardrails, 'audit'), \
             patch.object(executor.gmail_sender, 'authorized_sender', return_value=object()), \
             patch.object(executor.gmail_sender, 'send', return_value='gmail-fixture') as send, \
             patch.dict(os.environ, {'BUSINESS_EMAIL': 'office@example.test'}):
            with self.assertRaises(ValueError): executor.execute(self.action_id)
            send.assert_not_called()
            self.one("select decide_action_plan('integration-email','approved','test-user',%s)", (Jsonb([self.term]),))
            message_id = executor.execute(self.action_id)
            send.assert_called_once()
            saved = self.one('select status,draft_text from actions where id=%s', (self.action_id,))
            self.assertEqual(saved['status'], 'sent')
            self.assertIn(self.day.isoformat(), saved['draft_text'])
            email = self.one('select to_address,labels,visible from emails where message_id=%s', (message_id,))
            self.assertEqual(email['to_address'], 'ap@example.test')
            self.assertIn('gmail_id:gmail-fixture', email['labels'])
            self.assertFalse(email['visible'])
            with self.assertRaises(ValueError): executor.execute(self.action_id)
            send.assert_called_once()

    def test_changed_recipient_at_claim_blocks_send(self):
        invoice = {'id': self.invoice, 'customer_id': self.customer, 'invoice_number': 'LIVE-TEST',
                   'due_date': self.day.isoformat(), 'amount_outstanding': 100.0, 'status': 'sent'}
        self.one("select decide_action_plan('integration-email','approved','test-user',%s)", (Jsonb([self.term]),))
        original_claim = self.claim_plan_email
        def changed_recipient(*args):
            self.conn.execute('update customers set ap_email=%s where id=%s', ('changed@example.test', self.customer))
            return original_claim(*args)
        with patch.object(executor, 'db', self), patch.object(executor, '_open_invoice', return_value=invoice), \
             patch.object(executor.control, 'check'), patch.object(executor.guardrails, 'audit'), \
             patch.object(executor.gmail_sender, 'authorized_sender', return_value=object()), \
             patch.object(executor.gmail_sender, 'send') as send, \
             patch.object(self, 'claim_plan_email', side_effect=changed_recipient), \
             patch.dict(os.environ, {'BUSINESS_EMAIL': 'office@example.test'}):
            with self.assertRaises(ValueError): executor.execute(self.action_id)
            self.assertEqual(self.get_action(self.action_id)['status'], 'approved')
            send.assert_not_called()


if __name__ == '__main__': unittest.main()
