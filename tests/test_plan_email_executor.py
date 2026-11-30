import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo
from app import plan_email_executor as executor


class PlanEmailExecutorTests(unittest.TestCase):
    def setUp(self):
        self.deadline = (datetime.now(ZoneInfo('America/Toronto')).date() + timedelta(days=5)).isoformat()
        self.term = {'type': 'reminder', 'target_type': 'invoice', 'target_id': 3, 'pay_by': self.deadline, 'cost': 0}
        self.action = {'id': 4, 'type': 'reminder', 'target_type': 'invoice', 'target_id': 3,
                       'status': 'approved', 'plan_id': 'plan', 'details': {**self.term, 'plan_id': 'plan'}}
        self.invoice = {'id': 3, 'customer_id': 2, 'invoice_number': 'NB-3', 'due_date': self.deadline,
                        'amount_outstanding': 100.0, 'status': 'sent'}
        self.plan = {'terms': [self.term], 'action_plan_decisions': [{'decision': 'approved', 'terms': [self.term]}]}
        self.env = patch.dict('os.environ', {'BUSINESS_EMAIL': 'office@example.com'})
        self.env.start(); self.addCleanup(self.env.stop)

    @patch('app.plan_email_executor.guardrails.authorize')
    @patch('app.plan_email_executor.gmail_sender')
    @patch('app.plan_email_executor.control.check')
    @patch('app.plan_email_executor._open_invoice')
    @patch('app.plan_email_executor.db')
    def test_approved_plan_claims_before_send_and_records(self, db, invoice, check, gmail, policy):
        db.get_action.return_value = self.action; db.get_action_plan.return_value = self.plan
        db.get_customer.return_value = {'ap_email': 'ap@example.com'}
        db.get_recent_actions.return_value = []; invoice.return_value = self.invoice
        db.claim_plan_email.return_value = True; db.complete_plan_email.return_value = True
        gmail.send.return_value = 'gmail-id'; policy.return_value.allowed = True
        def send(creds, message):
            self.assertTrue(db.claim_plan_email.called)
            self.assertIn(self.deadline, message.get_content())
            return 'gmail-id'
        gmail.send.side_effect = send
        executor.execute(4)
        db.complete_plan_email.assert_called_once()

    @patch('app.plan_email_executor.smtplib.SMTP')
    @patch('app.plan_email_executor.guardrails.authorize')
    @patch('app.plan_email_executor.gmail_sender')
    @patch('app.plan_email_executor.control.check')
    @patch('app.plan_email_executor._open_invoice')
    @patch('app.plan_email_executor.db')
    def test_mailpit_captures_approved_plan_without_google_oauth(self, db, invoice, check, gmail, policy, smtp):
        db.get_action.return_value = self.action
        db.get_action_plan.return_value = self.plan
        db.get_customer.return_value = {'ap_email': 'ap@example.com'}
        db.get_recent_actions.return_value = []
        invoice.return_value = self.invoice
        db.claim_plan_email.return_value = True
        db.complete_plan_email.return_value = True
        policy.return_value.allowed = True

        def submit(message):
            self.assertEqual(db.claim_plan_email.call_args.kwargs['transport'], 'mailpit')
            self.assertEqual(message['To'], 'ap@example.com')
            self.assertIn(self.deadline, message.get_content())
            return {}

        captured = smtp.return_value.__enter__.return_value
        captured.send_message.side_effect = submit
        message_id = executor.execute(4, transport='mailpit')
        smtp.assert_called_once_with('127.0.0.1', 1025, timeout=10)
        captured.send_message.assert_called_once()
        gmail.authorized_sender.assert_not_called()
        gmail.send.assert_not_called()
        db.complete_plan_email.assert_called_once_with(4, message_id, None)

    @patch('app.plan_email_executor.smtplib.SMTP')
    @patch('app.plan_email_executor.guardrails.authorize')
    @patch('app.plan_email_executor.control.check')
    @patch('app.plan_email_executor._open_invoice')
    @patch('app.plan_email_executor.db')
    def test_automatic_demo_reminder_needs_no_client_decision_and_is_mailpit_only(self, db, invoice, check, policy, smtp):
        plan_id = 'plan:mailpit-reminders'
        db.get_action.return_value = {**self.action, 'plan_id': plan_id, 'cost': 0,
                                      'details': {**self.term, 'plan_id': plan_id}}
        db.get_action_plan.return_value = {'terms': [self.term], 'requires_client_approval': False,
                                           'action_plan_decisions': []}
        db.get_customer.return_value = {'ap_email': 'ap@example.com'}
        db.get_recent_actions.return_value = []
        db.claim_plan_email.return_value = True
        db.complete_plan_email.return_value = True
        invoice.return_value = self.invoice
        policy.return_value.allowed = True
        smtp.return_value.__enter__.return_value.send_message.return_value = {}
        with self.assertRaises(ValueError):
            executor.execute(4, transport='gmail')
        db.claim_plan_email.assert_not_called()
        executor.execute(4, transport='mailpit')
        db.complete_plan_email.assert_called_once()

    @patch('app.plan_email_executor.control.check')
    @patch('app.plan_email_executor.db')
    def test_rejected_or_changed_terms_never_send(self, db, check):
        db.get_action.return_value = self.action
        db.get_action_plan.return_value = {**self.plan, 'action_plan_decisions': [{'decision': 'rejected', 'terms': [self.term]}]}
        with self.assertRaises(ValueError): executor.execute(4)
        db.claim_plan_email.assert_not_called()

    @patch('app.plan_email_executor.guardrails.authorize')
    @patch('app.plan_email_executor.gmail_sender')
    @patch('app.plan_email_executor.control.check')
    @patch('app.plan_email_executor._open_invoice')
    @patch('app.plan_email_executor.db')
    def test_uncertain_gmail_outcome_is_not_completed_or_retried(self, db, invoice, check, gmail, policy):
        db.get_action.return_value = self.action; db.get_action_plan.return_value = self.plan
        db.get_customer.return_value = {'ap_email': 'ap@example.com'}
        db.get_recent_actions.return_value = []; invoice.return_value = self.invoice
        db.claim_plan_email.return_value = True; policy.return_value.allowed = True
        gmail.send.side_effect = TimeoutError('unknown')
        with self.assertRaises(TimeoutError): executor.execute(4)
        gmail.send.assert_called_once(); db.complete_plan_email.assert_not_called()

    @patch('app.plan_email_executor.gmail_sender')
    @patch('app.plan_email_executor.control.check')
    @patch('app.plan_email_executor._open_invoice')
    @patch('app.plan_email_executor.db')
    def test_discount_requires_exact_current_amount(self, db, invoice, check, gmail):
        term = {**self.term, 'type': 'discount_offer', 'discount_pct': 0.02, 'discounted_amount': 98.0}
        action = {**self.action, 'type': 'discount_offer', 'details': {**term, 'plan_id': 'plan'}}
        db.get_action.return_value = action
        db.get_action_plan.return_value = {'terms': [term], 'action_plan_decisions': [{'decision': 'approved', 'terms': [term]}]}
        db.get_customer.return_value = {'ap_email': 'ap@example.com'}
        invoice.return_value = {**self.invoice, 'amount_outstanding': 90}
        with self.assertRaises(ValueError): executor.execute(4)
        db.claim_plan_email.assert_not_called(); gmail.send.assert_not_called()

    @patch('app.plan_email_executor.execute')
    @patch('app.plan_email_executor.db')
    def test_blocked_action_does_not_starve_later_actions(self, db, execute):
        db.approved_plan_email_actions.side_effect = [[{'id': 1}], [{'id': 2}], []]
        execute.side_effect = [ValueError('blocked'), 'sent']
        self.assertEqual(executor.process_approved(limit=1), {'sent': 1, 'blocked': 1})
        self.assertEqual(db.approved_plan_email_actions.call_args.kwargs['after_id'], 2)


if __name__ == '__main__': unittest.main()
