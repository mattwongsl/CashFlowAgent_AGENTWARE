import unittest
from unittest.mock import patch

from app import email_forecast_worker as worker


class WorkerTests(unittest.TestCase):
    @patch('app.email_forecast_worker.control.check')
    @patch('app.email_forecast_worker.db')
    @patch('app.email_forecast_worker.run_configured_case')
    def test_runs_forecast_once_with_stable_email_id(self, run, db, check):
        db.claim_email_forecast.return_value = {'business_date': '2026-11-29', 'message_id': 'email-1'}
        db.finish_forecast_job.return_value = True
        run.return_value = {'status': 'monitor'}
        self.assertEqual(worker.process_one(), 'completed')
        self.assertEqual(run.call_args.kwargs['event_id'], 'email-1')
        self.assertEqual(run.call_args.args[1], 'email')
        self.assertTrue(db.finish_forecast_job.call_args.args[3])

    @patch('app.email_forecast_worker.control.check')
    @patch('app.email_forecast_worker.db')
    @patch('app.email_forecast_worker.run_configured_case')
    def test_incomplete_analysis_is_requeued(self, run, db, check):
        db.claim_email_forecast.return_value = {'business_date': '2026-11-29', 'message_id': 'email-1'}
        run.return_value = {'investigation_status': 'provider_error'}
        with self.assertRaises(RuntimeError): worker.process_one()
        self.assertFalse(db.finish_forecast_job.call_args.args[3])

    @patch('app.email_forecast_worker.control.check')
    @patch('app.email_forecast_worker.db')
    def test_idle_queue_does_not_run(self, db, check):
        db.claim_email_forecast.return_value = None
        db.claim_seed_forecast.return_value = None
        self.assertEqual(worker.process_one(), 'idle')

    @patch('app.email_forecast_worker.control.check')
    @patch('app.email_forecast_worker.db')
    @patch('app.email_forecast_worker.run_configured_case')
    def test_seed_change_triggers_forecast_once(self, run, db, check):
        db.claim_email_forecast.return_value = None
        db.claim_seed_forecast.return_value = {'business_date': '2026-11-29', 'event_id': 'seed-change:1', 'trigger': 'bill'}
        db.finish_forecast_job.return_value = True
        run.return_value = {'status': 'monitor'}
        self.assertEqual(worker.process_one(), 'completed')
        self.assertEqual(run.call_args.args[1], 'bill')
        self.assertEqual(run.call_args.kwargs['event_id'], 'seed-change:1')
        self.assertEqual(db.finish_forecast_job.call_args.args[0], 'seed')

    @patch('app.email_forecast_worker.control.check')
    @patch('app.email_forecast_worker.db')
    @patch('app.email_forecast_worker.run_configured_case')
    def test_bill_verification_keeps_the_approved_plan_until_its_work_finishes(self, run, db, check):
        db.claim_email_forecast.return_value = None
        db.claim_seed_forecast.return_value = {'business_date': '2026-11-29', 'event_id': 'bill-action:17', 'trigger': 'bill'}
        db.get_bill_action_plan_id.return_value = 'original-plan'
        db.finish_forecast_job.return_value = True
        run.return_value = {'status': 'act'}
        for financing_status, expected_plan in [('approved', 'original-plan'), ('done', None)]:
            with self.subTest(financing_status=financing_status):
                db.get_action_plan.return_value = {'action_plan_decisions': {'decision': 'approved'},
                    'actions': [{'status': 'done'}, {'status': financing_status}]}
                self.assertEqual(worker.process_one(), 'completed')
                self.assertEqual(run.call_args.kwargs['follow_up_plan_id'], expected_plan)


if __name__ == '__main__': unittest.main()
