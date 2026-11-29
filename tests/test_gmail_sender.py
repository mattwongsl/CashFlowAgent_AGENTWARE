import base64
import unittest
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import gmail_sender


class GmailSenderTests(unittest.TestCase):
    @patch('app.gmail_sender.requests.get')
    @patch('app.gmail_sender.credentials')
    def test_sender_must_match_verified_google_account(self, credentials, get):
        credentials.return_value = SimpleNamespace(token='oauth-token')
        get.return_value = Mock(json=lambda: {'email': 'office@example.com', 'verified_email': True})
        self.assertIs(gmail_sender.authorized_sender('OFFICE@example.com'), credentials.return_value)
        with self.assertRaises(ValueError): gmail_sender.authorized_sender('other@example.com')
        get.return_value = Mock(json=lambda: {'email': 'office@example.com', 'verified_email': False})
        with self.assertRaises(ValueError): gmail_sender.authorized_sender('office@example.com')

    @patch('app.gmail_sender.requests.post')
    def test_sends_encoded_message_once(self, post):
        post.return_value = Mock(json=lambda: {'id': 'gmail-id'})
        message = EmailMessage()
        message['To'] = 'ap@example.com'
        message.set_content('Reminder')
        self.assertEqual(gmail_sender.send(SimpleNamespace(token='oauth-token'), message), 'gmail-id')
        self.assertEqual(base64.urlsafe_b64decode(post.call_args.kwargs['json']['raw']), message.as_bytes())
        post.assert_called_once()


if __name__ == '__main__': unittest.main()
