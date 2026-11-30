"""A demo mission must remove its injected problems from the shared books, whatever the outcome."""
import unittest
from contextlib import contextmanager
from unittest import mock

from app import mission


@contextmanager
def _fake_conn():
    yield object()


class CleanUpTest(unittest.TestCase):
    def setUp(self):
        self.audit = mock.patch.object(mission.audit, "audit").start()
        mock.patch("db.connection.get_connection", _fake_conn).start()
        self.addCleanup(mock.patch.stopall)

    def test_removes_injected_rows_and_logs_it(self):
        with mock.patch("db.reset.remove_incidents", return_value=3) as remove:
            m = {"id": "m-test"}
            mission._clean_up(m)
        remove.assert_called_once()
        self.assertEqual(m["cleaned_up"], 3)
        step, = self.audit.call_args.args
        self.assertEqual(step, "mission.cleanup")
        self.assertEqual(self.audit.call_args.kwargs["removed"], 3)

    def test_a_failed_cleanup_is_reported_not_raised(self):
        with mock.patch("db.reset.remove_incidents", side_effect=RuntimeError("db down")):
            m = {"id": "m-test"}
            mission._clean_up(m)                       # must not raise: the run's own outcome stays visible
        self.assertIn("db down", m["cleanup_error"])
        self.assertEqual(self.audit.call_args.args[0], "mission.warning")


if __name__ == "__main__":
    unittest.main()
