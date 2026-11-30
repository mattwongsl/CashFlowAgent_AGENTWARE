import unittest
from datetime import date
from unittest.mock import patch
from dashboard_api import repository

class RepositoryTests(unittest.TestCase):
    @patch('dashboard_api.repository.db')
    def test_history_includes_each_run_and_its_plan(self, db):
        day = date(2026, 1, 2)
        db.get_recent_cash_risk_cases.return_value = [
            {'id': 2, 'recorded_at': '2026-01-02T12:00:00Z', 'report': {'status': 'monitor'}},
            {'id': 1, 'recorded_at': '2026-01-02T11:00:00Z', 'report': {'recommendation': {'plan_id': 'p'}, 'action_ids': [5]}},
        ]
        db.get_action_plan.return_value = {'terms': [{'type': 'reminder'}], 'requires_client_approval': True,
                                           'action_plan_decisions': [], 'actions': [{'id': 5, 'status': 'awaiting_approval', 'type': 'reminder', 'target_id': 3}]}
        rows = repository.analyst_history(day)['items']
        self.assertEqual([row['id'] for row in rows], [2, 1])
        self.assertIsNone(rows[0]['plan_state'])
        self.assertEqual(rows[1]['plan_state']['actions'][0]['status'], 'awaiting_approval')

    @patch('dashboard_api.repository.db')
    def test_forecast_activity_combines_queues_and_extraction(self, db):
        from unittest.mock import MagicMock
        rows = {
            'email_forecast_queue': [{'status': 'pending', 'created_at': '2026-01-03T00:00:00Z'}],
            'seed_forecast_queue': [{'status': 'done', 'trigger': 'bill', 'created_at': '2026-01-02T00:00:00Z'}],
            'processed_emails': [{'status': 'failed', 'processed_at': '2026-01-04T00:00:00Z', 'error_code': 'adaption_timeout'}],
        }
        def table(name):
            query = MagicMock()
            query.select.return_value.order.return_value.limit.return_value.execute.return_value.data = rows[name]
            return query
        db.client.return_value.table.side_effect = table
        items = repository.forecast_activity()['items']
        self.assertEqual([item['source'] for item in items], ['email extraction', 'email forecast', 'business change'])
        self.assertEqual(items[0]['last_error'], 'adaption_timeout')

    @patch('dashboard_api.repository.db')
    @patch('dashboard_api.repository.records')
    def test_outbound_history_distinguishes_accepted_from_unconfirmed(self, records, db):
        records.return_value = [
            {'source': 'outbound_gmail', 'thread_id': 'action:7', 'labels': ['gmail_accepted'], 'received_at': '2026-01-01'},
            {'source': 'outbound_gmail', 'thread_id': 'action:8', 'labels': ['submission_pending'], 'received_at': '2026-01-01'},
            {'source': 'seed', 'thread_id': '', 'labels': []},
        ]
        db.get_action.side_effect = [{'type': 'reminder', 'target_type': 'invoice', 'target_id': 9, 'plan_id': 'p'}, None]
        db.get_cash_risk_case.return_value = {'recommendation': {'rationale': 'Reduce the shortfall'}}
        rows = repository.outbound_emails(date(2026, 1, 2))
        self.assertEqual([x['status'] for x in rows], ['accepted by Gmail', 'outcome unconfirmed'])
        self.assertEqual(rows[0]['reason'], 'Reduce the shortfall')

    @patch('dashboard_api.repository.db')
    def test_analyst_case_returns_published_report_and_current_approval(self, db):
        day = date(2026, 1, 2)
        report = {'recommendation': {'plan_id': 'plan-1', 'status': 'awaiting_approval'}, 'action_ids': [5]}
        db.get_latest_cash_risk_case.return_value = report
        decision = {'decision': 'approved', 'decided_at': '2026-01-03T00:00:00Z'}
        action = {'id': 5, 'status': 'approved', 'type': 'overdraft', 'target_id': 1}
        db.get_action_plan.return_value = {'action_plan_decisions': [decision], 'actions': [action],
                                           'terms': [], 'requires_client_approval': True}
        self.assertEqual(repository.analyst_case(day), {
            'as_of': day.isoformat(), 'report': report, 'plan_state': {**decision, 'actions': [action],
                                  'terms': [], 'requires_client_approval': True},
        })
        db.get_latest_cash_risk_case.assert_called_once_with(day)
        db.get_action_plan.assert_called_once_with('plan-1')

    @patch('dashboard_api.repository.db')
    def test_unresolved_analyst_case_has_no_execution_plan(self, db):
        day = date(2026, 1, 2)
        report = {'recommendation': {'plan_id': 'case-1', 'status': 'unresolved'}, 'action_ids': []}
        db.get_latest_cash_risk_case.return_value = report
        self.assertEqual(repository.analyst_case(day)['plan_state'], None)
        db.get_action_plan.assert_not_called()

    @patch('dashboard_api.repository.db')
    def test_totals_and_historical_dispute(self, db):
        db.get_unpaid_invoices_as_of.return_value=[{'status':'disputed','due_date':'2026-01-01','amount_outstanding':20}]
        db.get_unpaid_bills_as_of.return_value=[{'amount':12}]
        db.get_current_balance.return_value=None
        db.get_bank_transactions.return_value=[]; db.get_payment_signals.return_value=[]
        result=repository.snapshot(date(2026,1,2))
        self.assertEqual((result['receivables'],result['payables']),(20,12))
        self.assertEqual(result['invoices'][0]['status'],'overdue')
        db.get_bank_transactions.assert_called_once_with(as_of=date(2026,1,2))

    def test_overview_keeps_each_comparison_and_marks_the_selected_one(self):
        individual = {'test_id': 1, 'actions': [], 'p_shortfall_91d_after': .14}
        chosen = {'test_id': 2, 'actions': [], 'p_shortfall_91d_after': .09,
                  'prerequisite_tests': [individual], 'daily_shortfall': [.04, .07], 'after_gaps': []}
        report = {'trace': [{'tool': 'test_plans', 'result': {'plans': [chosen, individual]}}],
                  'recommendation': {'test': {'test_id': 2}}}
        result = repository._overview_plans(report)
        self.assertEqual([(row['test_id'], row['recommended']) for row in result], [(2, True), (1, False)])
        self.assertEqual(result[0]['daily_shortfall'], [.04, .07])
