"""Offline coverage of Mailpit normalization and direction."""
import unittest
from app.email_sources.mailpit_source import normalize


class MailpitSourceTests(unittest.TestCase):
    def setUp(self):
        self.summary = {"ID": "unique-id", "Created": "2026-11-25T12:00:00Z"}
        self.message = {"From": {"Address": "customer@example.test", "Name": "Customer"},
                        "To": [{"Address": "northboundbox+linda@gmail.com"}],
                        "Subject": "Invoice", "Text": "Payment tomorrow", "Attachments": []}

    def test_inbound_uses_stable_mailpit_id(self):
        row = normalize(self.message, self.summary, "northboundbox@gmail.com")
        self.assertEqual(row["message_id"], "mailpit:unique-id")
        self.assertEqual(row["body_text"], "Payment tomorrow")
        self.assertEqual(row["received_at"], self.summary["Created"])

    def test_outbound_is_not_ingested(self):
        outgoing = {**self.message, "From": {"Address": "northboundbox+linda@gmail.com"}}
        self.assertIsNone(normalize(outgoing, self.summary, "northboundbox@gmail.com"))

    def test_unrelated_recipient_is_not_ingested(self):
        unrelated = {**self.message, "To": [{"Address": "someone@example.test"}]}
        self.assertIsNone(normalize(unrelated, self.summary, "northboundbox@gmail.com"))
