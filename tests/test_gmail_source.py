import base64
import os
import unittest
from unittest.mock import Mock, patch

from app.email_sources.gmail_source import GmailEmailSource


def gmail_message(message_id, labels=None):
    html = base64.urlsafe_b64encode(b"<p>NB-101 will be paid.</p><script>ignore me</script>").decode().rstrip("=")
    return {"id": message_id, "threadId": "thread-1", "labelIds": labels or ["INBOX"],
            "internalDate": "1710000000000", "payload": {"headers": [
                {"name": "From", "value": "Buyer <ap@example.test>"},
                {"name": "Delivered-To", "value": "office+finance@example.test"},
                {"name": "In-Reply-To", "value": "<prior@office.example.test>"},
            ], "parts": [{"mimeType": "text/html", "body": {"data": html}},
                         {"mimeType": "application/pdf", "filename": "receipt.pdf"}]}}


class GmailSourceTests(unittest.TestCase):
    @patch.dict(os.environ, {"BUSINESS_EMAIL": "office@example.test", "GMAIL_IMPORT_DAYS": "3"})
    @patch("app.email_sources.gmail_source.gmail_sender.credentials")
    @patch("app.email_sources.gmail_source.AuthorizedSession")
    @patch("app.email_sources.gmail_source.db")
    def test_stale_cursor_full_import_then_incremental(self, db, session, credentials):
        db.get_sync_cursor.side_effect = ["old", "10"]
        db.upsert_emails.side_effect = [1, 1]
        client = session.return_value.__enter__.return_value
        client.get.side_effect = [
            Mock(status_code=200, json=lambda: {"emailAddress": "office@example.test", "historyId": "10"}),
            Mock(status_code=404),
            Mock(status_code=200, json=lambda: {"messages": [{"id": "first"}, {"id": "outbound"}]}),
            Mock(status_code=200, json=lambda: gmail_message("first")),
            Mock(status_code=200, json=lambda: gmail_message("outbound", ["SENT"])),
            Mock(status_code=200, json=lambda: {"emailAddress": "office@example.test", "historyId": "12"}),
            Mock(status_code=200, json=lambda: {"historyId": "12", "history": [
                {"messagesAdded": [{"message": {"id": "second"}}, {"message": {"id": "second"}}]}]}),
            Mock(status_code=200, json=lambda: gmail_message("second")),
        ]
        source = GmailEmailSource()
        self.assertEqual(source.sync(), 1)
        self.assertEqual(source.sync(), 1)
        first, second = (call.args[0][0] for call in db.upsert_emails.call_args_list)
        self.assertEqual([first["message_id"], second["message_id"]], ["gmail:first", "gmail:second"])
        self.assertEqual(first["in_reply_to"], "<prior@office.example.test>")
        self.assertEqual(first["attachment_names"], ["receipt.pdf"])
        self.assertEqual(first["body_text"].strip(), "NB-101 will be paid.")
        db.set_sync_cursor.assert_called_with("gmail:office@example.test", "12")
        credentials.assert_called()

    @patch.dict(os.environ, {"BUSINESS_EMAIL": "office@example.test"})
    @patch("app.email_sources.gmail_source.gmail_sender.credentials")
    @patch("app.email_sources.gmail_source.AuthorizedSession")
    @patch("app.email_sources.gmail_source.db")
    def test_rejects_wrong_mailbox_before_reading_messages(self, db, session, credentials):
        client = session.return_value.__enter__.return_value
        client.get.return_value = Mock(json=lambda: {"emailAddress": "personal@example.test", "historyId": "10"})
        with self.assertRaises(ValueError):
            GmailEmailSource().sync()
        client.get.assert_called_once()
        db.upsert_emails.assert_not_called()
        db.set_sync_cursor.assert_not_called()
