import unittest
from datetime import date
from unittest.mock import patch
from dashboard_api import repository

class RepositoryTests(unittest.TestCase):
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
