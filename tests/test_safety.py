"""Kill switch, guardrails and audit trail (offline: database and model are fakes)."""
import json
import os
import socket
import tempfile
import time
import unittest
from datetime import date
from unittest.mock import patch

from app import audit, guardrails
from app.email_pipeline.models import Extraction
from app.email_pipeline.service import process_batch


class SlowExtractor:
    model = "fake"

    def __init__(self, seconds):
        self.seconds = seconds

    def extract(self, email):
        time.sleep(self.seconds)
        return Extraction(classification="irrelevant", signals=[])


def fake_db(db, emails):
    db.get_customers.return_value = []
    db.get_all_purchase_order_numbers.return_value = []
    db.get_unprocessed_emails.return_value = emails
    db.claim_email.return_value = True
    db.finish_email.return_value = True
    db.fail_email.return_value = True


EMAIL = {"message_id": "m1", "from_address": "ap@customer.example.com", "subject": "Invoice NB-1 payment",
         "body_text": "please see invoice", "received_at": "2026-01-01T12:00:00+00:00"}


class AuditToTempFile(unittest.TestCase):
    def setUp(self):
        audit.set_db_logging(False)
        self.trace = tempfile.NamedTemporaryFile("w+", suffix=".jsonl", delete=False).name
        audit.set_trace_file(self.trace)

    def tearDown(self):
        audit.set_trace_file(None)
        audit.set_db_logging(True)
        os.unlink(self.trace)

    def steps(self):
        with open(self.trace) as fh:
            return [json.loads(line) for line in fh]


class KillSwitchTests(AuditToTempFile):
    @patch("app.email_pipeline.service.db")
    def test_kill_mid_model_call_abandons_the_call_and_releases_the_email(self, db):
        fake_db(db, [EMAIL])
        start = time.monotonic()
        with patch("app.email_pipeline.service._killed", side_effect=lambda: time.monotonic() - start > 0.3):
            counts = process_batch(SlowExtractor(5), date(2026, 1, 1))
        self.assertLess(time.monotonic() - start, 2.0)               # did not wait for the 5 s call
        self.assertEqual(counts.get("killed"), 1)
        db.finish_email.assert_not_called()                            # nothing acted on
        self.assertEqual(db.fail_email.call_args.args[2], "killed_by_operator")
        self.assertIn("email.cancelled", [s["step"] for s in self.steps()])

    @patch("app.email_pipeline.service.db")
    def test_kill_before_a_step_claims_nothing(self, db):
        fake_db(db, [EMAIL])
        with patch("app.email_pipeline.service._killed", return_value=True):
            counts = process_batch(SlowExtractor(0), date(2026, 1, 1))
        db.claim_email.assert_not_called()
        self.assertEqual(counts.get("killed"), 1)

    @patch("app.email_pipeline.service.db")
    def test_every_step_is_audited(self, db):
        fake_db(db, [EMAIL])
        with patch("app.email_pipeline.service._killed", return_value=False):
            process_batch(SlowExtractor(0), date(2026, 1, 1))
        steps = [s["step"] for s in self.steps()]
        for step in ("pipeline.start", "email.claimed", "email.filtered", "email.extracted", "email.finished", "pipeline.end"):
            self.assertIn(step, steps)
        self.assertTrue(all("run_id" in s and "ts" in s for s in self.steps()))


class GuardrailTests(AuditToTempFile):
    def test_irreversible_action_without_approval_is_blocked(self):
        with self.assertRaises(PermissionError):
            guardrails.require_approval("send_email", "invoice", 7, approved_actions=[])
        self.assertEqual(self.steps()[-1]["step"], "guardrail.blocked")

    def test_approved_action_is_allowed_and_reversible_needs_no_approval(self):
        guardrails.require_approval("send_email", "invoice", 7, approved_actions=[
            {"type": "send_email", "target_type": "invoice", "target_id": 7, "status": "approved"}])
        guardrails.require_approval("reschedule_bill", "bill", 3, approved_actions=[],
                                    new_date="2026-12-20", due_date="2026-12-20")
        last = self.steps()[-1]
        self.assertEqual((last["step"], last["allowed"]), ("guardrail.decision", True))   # automatic under the policy
        self.assertIn("guardrail.allowed", [s["step"] for s in self.steps()])              # the owner-approved send

    def test_approval_for_another_target_does_not_count(self):
        with self.assertRaises(PermissionError):
            guardrails.require_approval("pay", "bill", 9, approved_actions=[
                {"type": "pay", "target_type": "bill", "target_id": 8, "status": "approved"}])

    def test_egress_allowlist_blocks_unknown_hosts(self):
        try:
            guardrails.install_egress_allowlist(extra={"allowed.test"})
            with self.assertRaises(PermissionError):
                socket.getaddrinfo("attacker.example.net", 443)
            self.assertEqual(self.steps()[-1]["step"], "guardrail.egress_blocked")
            socket.getaddrinfo("127.0.0.1", 80)                       # allowed host still resolves
        finally:
            guardrails.uninstall_egress_allowlist()


if __name__ == "__main__":
    unittest.main()
