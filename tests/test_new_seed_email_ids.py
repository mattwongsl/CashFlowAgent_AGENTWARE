import unittest
from unittest.mock import patch

from app import db


class NewSeedEmailTests(unittest.TestCase):
    @patch('app.db._all')
    @patch('app.db.client')
    def test_excludes_seed_backlog_but_includes_new_and_released(self, client, all_rows):
        client.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
            {'updated_at': '2026-01-01T12:00:00+00:00'}]
        all_rows.return_value = [
            {'message_id': 'old', 'created_at': '2026-01-01T12:00:00+00:00', 'held_back': False},
            {'message_id': 'new', 'created_at': '2026-01-01T12:00:01+00:00', 'held_back': False},
            {'message_id': 'released', 'created_at': '2026-01-01T12:00:00+00:00', 'held_back': True},
        ]
        self.assertEqual(db.get_new_seed_email_ids(), {'new', 'released'})

    @patch('app.db.client')
    def test_missing_seed_marker_fails_closed(self, client):
        client.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        with self.assertRaises(RuntimeError):
            db.get_new_seed_email_ids()
