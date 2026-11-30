"""Check orchestration with fake DB and LLM, without contacting external services."""
import unittest
from datetime import date
from unittest.mock import patch
from types import SimpleNamespace
from app.email_pipeline.models import Extraction
from app.email_pipeline.service import AccountingLookupError, error_category, process_batch


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.email = {"message_id": "one", "from_address": "unknown@example.com", "subject": "invoice",
                      "body_text": "please pay invoice", "received_at": "2026-01-01T12:00:00+00:00"}

    @patch('app.email_pipeline.service._killed', return_value=False)
    @patch('app.email_pipeline.service.audit')
    @patch('app.email_pipeline.service.filter_email', return_value=SimpleNamespace(passed_filter=False, reason='noise'))
    @patch('app.email_pipeline.service.db')
    def test_newest_first_prioritises_recent_seed_email_and_respects_selection(self, db, filter_email, audit, killed):
        old = {**self.email, 'id': 1, 'message_id': 'old', 'source': 'seed', 'received_at': '2026-01-01T12:00:00+00:00'}
        recent = {**self.email, 'id': 2, 'message_id': 'recent', 'source': 'seed', 'received_at': '2026-01-02T08:00:00-05:00'}
        later_other = {**self.email, 'id': 3, 'message_id': 'other', 'source': 'mailpit', 'received_at': '2026-01-02T19:00:00+00:00'}
        db.get_customers.return_value = []; db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [old, recent, later_other]
        db.claim_email.return_value = True; db.finish_email.return_value = True
        counts = process_batch(object(), date(2026, 1, 2), limit=1, source='seed', only_ids=['old', 'recent'], newest_first=True)
        self.assertEqual(counts['claimed'], 1)
        self.assertEqual(db.claim_email.call_args.args[0], 'recent')
        db.claim_email.reset_mock()
        process_batch(object(), date(2026, 1, 2), limit=1, source='seed')
        self.assertEqual(db.claim_email.call_args.args[0], 'old')

    @patch('app.email_pipeline.service._killed', return_value=False)
    @patch('app.email_pipeline.service.audit')
    @patch('app.email_pipeline.service.filter_email', return_value=SimpleNamespace(passed_filter=False, reason='noise'))
    @patch('app.email_pipeline.service.db')
    def test_new_seed_insert_wins_over_simulated_receipt_time(self, db, filter_email, audit, killed):
        backlog = {**self.email, 'id': 600, 'message_id': 'backlog', 'source': 'seed', 'received_at': '2026-01-02T16:00:00+00:00'}
        injected = {**self.email, 'id': 601, 'message_id': 'injected', 'source': 'seed', 'received_at': '2026-01-02T08:00:00+00:00'}
        db.get_customers.return_value = []; db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [backlog, injected]
        db.claim_email.return_value = True; db.finish_email.return_value = True
        process_batch(object(), date(2026, 1, 2), limit=1, source='seed', newest_first=True)
        self.assertEqual(db.claim_email.call_args.args[0], 'injected')

    @patch("app.email_pipeline.service.db")
    def test_extraction_failure_is_retryable(self, db):
        db.get_customers.return_value = []
        db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [self.email]
        db.claim_email.return_value = True
        db.fail_email.return_value = True
        class Broken:
            def extract(self, email):
                raise TimeoutError("secret data")
        counts = process_batch(Broken(), date(2026, 1, 1))
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(db.fail_email.call_args.args[2], "adaption_timeout")
        self.assertEqual(counts["error_categories"], {"adaption_timeout": 1})
        db.finish_email.assert_not_called()

    @patch("app.email_pipeline.service.db")
    def test_unresolved_signal_is_saved_as_unverified(self, db):
        db.get_customers.return_value = []
        db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [self.email]
        db.claim_email.return_value = True
        db.finish_email.return_value = True
        class Fake:
            model = "fake"
            def extract(self, email):
                return Extraction(classification="needs_review", signals=[])
        counts = process_batch(Fake(), date(2026, 1, 1))
        self.assertEqual(counts["processed"], 1)
        signal = db.finish_email.call_args.args[6][0]
        self.assertEqual(signal["type"], "needs_review")
        self.assertEqual(signal["validation_status"], "unverified")
        self.assertIsNone(signal["invoice_id"])

    @patch("app.email_pipeline.service.db")
    def test_adaption_http_error_is_sanitized(self, db):
        db.get_customers.return_value = []
        db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [self.email]
        db.claim_email.return_value = True
        db.fail_email.return_value = True
        class ApiError(Exception):
            code = 429
        class Broken:
            def extract(self, email):
                raise ApiError("private email and secret key")
        counts = process_batch(Broken(), date(2026, 1, 1))
        self.assertEqual(counts["error_categories"], {"adaption_rate_limited": 1})
        self.assertEqual(db.fail_email.call_args.args[2], "adaption_rate_limited")
        self.assertNotIn("secret", str(counts))

    @patch("app.email_pipeline.service.db")
    def test_failure_to_record_error_is_visible(self, db):
        db.get_customers.return_value = []
        db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [self.email]
        db.claim_email.return_value = True
        db.fail_email.side_effect = RuntimeError("credential")
        class Broken:
            def extract(self, email):
                raise TimeoutError("secret")
        counts = process_batch(Broken(), date(2026, 1, 1))
        self.assertEqual(counts["failure_recording_errors"], 1)
        self.assertNotIn("credential", str(counts))

    def test_categories_do_not_expose_error_text(self):
        secret = "sensitive customer content"
        for stage, exc, expected in [
            ("extraction", TimeoutError(secret), "adaption_timeout"),
            ("validation", AccountingLookupError(secret), "accounting_lookup_error"),
            ("validation", ValueError(secret), "validation_error"),
            ("persistence", RuntimeError(secret), "database_save_error"),
            ("filter", ValueError(secret), "filter_error"),
        ]:
            with self.subTest(stage=stage):
                self.assertEqual(error_category(stage, exc), expected)

    @patch("app.email_pipeline.service.db")
    def test_source_restriction_leaves_seeded_backlog_alone(self, db):
        db.get_customers.return_value = []
        db.get_all_purchase_order_numbers.return_value = []
        db.get_unprocessed_emails.return_value = [{**self.email, "source": "seed"}]
        self.assertEqual(process_batch(object(), date(2026, 1, 1), source="mailpit"), {})
        db.claim_email.assert_not_called()


if __name__ == "__main__":
    unittest.main()
