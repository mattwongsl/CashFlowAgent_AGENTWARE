import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from seed import incidents


class IncidentQueueTests(unittest.TestCase):
    def run_injection(self, dry_run):
        conn = MagicMock()
        conn.execute.side_effect = [MagicMock(fetchone=lambda: (0,)), MagicMock(fetchall=lambda: []), MagicMock()]
        world = SimpleNamespace(today=date(2026, 1, 1), open_invoices=[], used_invoices=set(), used_customers=set())
        incident = SimpleNamespace(bills=[{'amount': 100}], invoices=[])
        with patch('db.connection.get_connection') as connect, patch.object(incidents, 'load_world', return_value=world), \
             patch.object(incidents, 'BUILDERS', {'example': lambda *args: incident}), patch.object(incidents, '_write') as write:
            connect.return_value.__enter__.return_value = conn
            incidents.inject([('example', {}), ('example', {})], dry_run=dry_run)
            return conn, write

    def test_injection_queues_one_job_per_transaction(self):
        conn, write = self.run_injection(False)
        self.assertEqual(write.call_count, 2)
        queue_calls = [c for c in conn.execute.call_args_list if 'insert into seed_forecast_queue' in c.args[0]]
        self.assertEqual(len(queue_calls), 1)
        self.assertEqual(queue_calls[0].args[1][1], 'bill')

    def test_dry_run_never_enqueues(self):
        conn, write = self.run_injection(True)
        write.assert_not_called()
        self.assertFalse(any('insert into seed_forecast_queue' in c.args[0] for c in conn.execute.call_args_list))
        conn.rollback.assert_called_once()


if __name__ == '__main__': unittest.main()
