import unittest
from unittest.mock import patch

from app import outbound_email as out


class MemoryDB:
    def __init__(self):
        self.invoice = {"id": 7, "invoice_number": "NB-7", "customer_id": 2,
                        "status": "overdue", "due_date": "2026-11-01", "amount_outstanding": 120.0}
        self.actions = {}
        self.emails = []

    def get_unpaid_invoices(self): return [dict(self.invoice)]
    def get_customer(self, customer_id): return {"ap_email": "ap@example.com"}
    def get_recent_actions(self, days): return []
    def save_action(self, run, kind, target_type, target_id, status, **kw):
        action_id = len(self.actions) + 1
        self.actions[action_id] = {"id": action_id, "forecast_run_id": run, "type": kind,
                                   "target_type": target_type, "target_id": target_id, "status": status, **kw}
        return action_id
    def get_action(self, action_id): return dict(self.actions[action_id])
    def has_draft_snapshot(self, action_id, fingerprint): return False
    def claim_reminder(self, action):
        current = self.actions[action["id"]]
        if current != action or current["status"] != "awaiting_approval": return False
        current["status"] = "sending"
        return True
    def upsert_emails(self, rows): self.emails.extend(rows); return len(rows)
    def set_outbound_email_labels(self, message_id, labels): self.emails[0]["labels"] = labels
    def update_action_status(self, action_id, status): self.actions[action_id]["status"] = status


class FakeSMTP:
    sent = []
    def __init__(self, host, port, timeout):
        assert (host, port) == ("127.0.0.1", 1025)
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def send_message(self, message): self.sent.append(message)


class OutboundTests(unittest.TestCase):
    def setUp(self):
        self.db = MemoryDB()
        self.db_patch = patch.object(out, "db", self.db)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        FakeSMTP.sent = []
        self.smtp = patch.object(out.smtplib, "SMTP", FakeSMTP)
        self.smtp.start()
        self.addCleanup(self.smtp.stop)

    def stage(self):
        return out.stage_reminders({"changes": [{"lever": "SendReminder", "invoice_id": 7},
                                                {"lever": "SendReminder", "invoice_id": 7},
                                                {"lever": "Overdraft"}]}, 42)[0]

    def test_forecast_to_review_capture_and_database(self):
        action_id = self.stage()
        self.assertEqual(len(self.db.actions), 1)
        self.assertEqual(self.db.actions[action_id]["forecast_run_id"], 42)
        preview = out.preview(action_id, "office@example.com")
        message_id = out.send_to_mailpit(action_id, "office@example.com", preview["review_digest"])
        self.assertEqual(FakeSMTP.sent[0]["To"], "ap@example.com")
        self.assertEqual(self.db.emails[0]["message_id"], message_id)
        self.assertEqual(self.db.emails[0]["thread_id"], f"action:{action_id}")
        self.assertFalse(self.db.emails[0]["visible"])
        self.assertEqual(self.db.emails[0]["labels"], ["outbound", "captured_mailpit"])
        self.assertEqual(self.db.actions[action_id]["status"], "captured_mailpit")
        with self.assertRaises(ValueError):
            out.send_to_mailpit(action_id, "office@example.com", preview["review_digest"])
        self.assertEqual(len(FakeSMTP.sent), 1)

    def test_changed_invoice_or_approval_does_not_send(self):
        action_id = self.stage()
        preview = out.preview(action_id, "office@example.com")
        self.db.invoice["amount_outstanding"] = 10.0
        with self.assertRaises(ValueError): out.send_to_mailpit(action_id, "office@example.com", preview["review_digest"])
        self.assertFalse(FakeSMTP.sent)
        self.assertEqual(self.db.actions[action_id]["status"], "awaiting_approval")

    def test_failure_after_claim_does_not_retry(self):
        action_id = self.stage()
        preview = out.preview(action_id, "office@example.com")
        with patch.object(out.smtplib, "SMTP", side_effect=OSError("unavailable")):
            with self.assertRaises(OSError): out.send_to_mailpit(action_id, "office@example.com", preview["review_digest"])
        self.assertEqual(self.db.actions[action_id]["status"], "sending")
        self.assertEqual(self.db.emails[0]["labels"], ["outbound", "submission_pending"])
        with self.assertRaises(ValueError): out.send_to_mailpit(action_id, "office@example.com", preview["review_digest"])

    def test_database_failure_prevents_smtp(self):
        action_id = self.stage()
        preview = out.preview(action_id, "office@example.com")
        with patch.object(self.db, "upsert_emails", side_effect=RuntimeError("db unavailable")):
            with self.assertRaises(RuntimeError): out.send_to_mailpit(action_id, "office@example.com", preview["review_digest"])
        self.assertFalse(FakeSMTP.sent)
        self.assertEqual(self.db.actions[action_id]["status"], "sending")

    @patch('app.gmail_sender.send', return_value='gmail-123')
    @patch('app.gmail_sender.authorized_sender', return_value=object())
    def test_gmail_success_then_mailpit_copy(self, authorize, send):
        action_id = self.stage()
        reviewed = out.preview(action_id, 'office@example.com')
        result = out.send_via_gmail(action_id, 'office@example.com', reviewed['review_digest'])
        self.assertEqual(result['mailpit'], 'captured')
        self.assertEqual(self.db.actions[action_id]['status'], 'sent')
        self.assertIn('gmail_id:gmail-123', self.db.emails[0]['labels'])
        self.assertEqual(FakeSMTP.sent[0]['Message-ID'], send.call_args.args[1]['Message-ID'])
        with self.assertRaises(ValueError): out.send_via_gmail(action_id, 'office@example.com', reviewed['review_digest'])
        send.assert_called_once()

    @patch('app.gmail_sender.send', return_value='gmail-123')
    @patch('app.gmail_sender.authorized_sender', return_value=object())
    def test_mailpit_failure_does_not_retry_gmail(self, authorize, send):
        action_id = self.stage()
        reviewed = out.preview(action_id, 'office@example.com')
        with patch.object(out.smtplib, 'SMTP', side_effect=OSError('offline')):
            result = out.send_via_gmail(action_id, 'office@example.com', reviewed['review_digest'])
        self.assertEqual(result['mailpit'], 'failed')
        self.assertEqual(self.db.actions[action_id]['status'], 'sent')
        send.assert_called_once()

    @patch('app.gmail_sender.send', side_effect=TimeoutError('unknown'))
    @patch('app.gmail_sender.authorized_sender', return_value=object())
    def test_uncertain_gmail_send_remains_claimed(self, authorize, send):
        action_id = self.stage()
        reviewed = out.preview(action_id, 'office@example.com')
        with self.assertRaises(TimeoutError): out.send_via_gmail(action_id, 'office@example.com', reviewed['review_digest'])
        self.assertEqual(self.db.actions[action_id]['status'], 'sending')
        self.assertEqual(self.db.emails[0]['labels'], ['outbound', 'submission_pending'])
        self.assertFalse(FakeSMTP.sent)

    @patch('app.gmail_sender.authorized_sender', side_effect=ValueError('wrong account'))
    def test_wrong_account_does_not_claim(self, authorize):
        action_id = self.stage()
        reviewed = out.preview(action_id, 'office@example.com')
        with self.assertRaises(ValueError): out.send_via_gmail(action_id, 'office@example.com', reviewed['review_digest'])
        self.assertEqual(self.db.actions[action_id]['status'], 'awaiting_approval')
        self.assertFalse(self.db.emails)

    def test_plan_action_cannot_bypass_bundle_approval(self):
        action_id = self.stage()
        self.db.actions[action_id]['plan_id'] = 'pending-plan'
        with self.assertRaises(ValueError):
            out.preview(action_id, 'office@example.com')
        self.assertEqual(self.db.actions[action_id]['status'], 'awaiting_approval')
        self.assertFalse(FakeSMTP.sent)


if __name__ == "__main__": unittest.main()
