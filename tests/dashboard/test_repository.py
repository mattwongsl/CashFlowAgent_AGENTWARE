import unittest
from datetime import date
from unittest.mock import patch
from dashboard_api import repository

class RepositoryTests(unittest.TestCase):
    @patch('dashboard_api.repository.db')
    def test_analyst_case_returns_published_report_and_current_approval(self, db):
        day = date(2026, 1, 2)
        report = {'recommendation': {'plan_id': 'plan-1', 'status': 'awaiting_approval'}, 'action_ids': [5]}
        db.get_latest_cash_risk_case.return_value = report
        decision = {'decision': 'approved', 'decided_at': '2026-01-03T00:00:00Z'}
        action = {'id': 5, 'status': 'approved', 'type': 'overdraft', 'target_id': 1}
        db.get_action_plan.return_value = {'action_plan_decisions': [decision], 'actions': [action]}
        self.assertEqual(repository.analyst_case(day), {
            'as_of': day.isoformat(), 'report': report, 'plan_state': {**decision, 'actions': [action]},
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
