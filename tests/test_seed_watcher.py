import unittest
from datetime import date
from unittest.mock import patch

from scripts import watch_seed_emails as watcher


class SeedWatcherTests(unittest.TestCase):
    @patch('scripts.watch_seed_emails.process_approved', return_value={'sent': 0, 'blocked': 0})
    @patch('scripts.watch_seed_emails.process_one', side_effect=RuntimeError('provider failure'))
    @patch('scripts.watch_seed_emails.process_batch', return_value={'claimed': 1})
    @patch('scripts.watch_seed_emails.db')
    def test_forecast_failure_does_not_skip_approved_emails(self, db, batch, forecast, approved):
        db.get_new_seed_email_ids.return_value = {'new'}
        db.get_unprocessed_emails.return_value = [
            {'source': 'seed', 'message_id': 'old', 'received_at': '2026-11-30T12:00:00-05:00'},
            {'source': 'seed', 'message_id': 'new', 'received_at': '2026-11-30T08:00:00-05:00'},
        ]
        watcher.poll_once(object(), date(2026, 11, 30), 5, today=date(2026, 11, 30))
        self.assertEqual(batch.call_args.kwargs['only_ids'], ['new'])
        approved.assert_called_once_with()

    @patch('scripts.watch_seed_emails.process_approved', return_value={'sent': 0, 'blocked': 0})
    @patch('scripts.watch_seed_emails.process_one', return_value='idle')
    @patch('scripts.watch_seed_emails.db')
    def test_inbox_failure_does_not_skip_other_queues(self, db, forecast, approved):
        db.get_new_seed_email_ids.side_effect = RuntimeError('database error')
        watcher.poll_once(object(), date(2026, 11, 30), 5, today=date(2026, 11, 30))
        forecast.assert_called_once_with()
        approved.assert_called_once_with()
