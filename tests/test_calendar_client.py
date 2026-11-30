import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from app.calendar_client import CalendarClient


class CalendarClientTests(unittest.TestCase):
    @patch('app.calendar_client.credentials', return_value=SimpleNamespace(token='secret'))
    @patch('app.calendar_client.requests.request')
    def test_update_escapes_event_id_and_does_not_follow_redirects(self, request, creds):
        request.return_value = Mock(status_code=200, json=lambda: {'id': 'event'})
        result = CalendarClient('team@example.com').update('event/1', {'summary': 'Deadline'})
        self.assertEqual(result['id'], 'event')
        self.assertTrue(request.call_args.args[1].endswith('/team%40example.com/events/event%2F1'))
        self.assertFalse(request.call_args.kwargs['allow_redirects'])

    @patch('app.calendar_client.credentials', return_value=SimpleNamespace(token='secret'))
    @patch('app.calendar_client.requests.request')
    def test_delete_accepts_no_content(self, request, creds):
        request.return_value = Mock(status_code=204)
        self.assertIsNone(CalendarClient().delete('event'))


if __name__ == '__main__': unittest.main()
