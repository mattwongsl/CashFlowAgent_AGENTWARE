import os
import unittest
from datetime import date
from unittest.mock import patch
from fastapi.testclient import TestClient
from dashboard_api.main import app

class DashboardApiTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'DASHBOARD_API_TOKEN':'secret'})
        self.env.start(); self.client = TestClient(app); self.headers={'Authorization':'Bearer secret'}
    def tearDown(self): self.env.stop()

    @patch('dashboard_api.main.repo.forecast_activity', return_value={'items': [{'source': 'email', 'status': 'pending'}]})
    def test_forecast_activity_requires_token(self, activity):
        self.assertEqual(self.client.get('/api/forecast-activity').status_code, 401)
        self.assertEqual(self.client.get('/api/forecast-activity', headers=self.headers).json()['items'][0]['status'], 'pending')

    @patch('dashboard_api.main.repo.db.decide_action_plan')
    def test_plan_decision_requires_auth_and_preserves_reviewed_terms(self, decide):
        decide.return_value = {'decision': 'approved'}
        body = {'decision': 'approved', 'terms': [{'type': 'reminder', 'target_id': 7}]}
        self.assertEqual(self.client.post('/api/action-plans/plan-1/decision', json=body).status_code, 401)
        self.assertEqual(self.client.post('/api/action-plans/plan-1/decision', json=body, headers={**self.headers, 'Origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.post('/api/action-plans/plan-1/decision', json=body, headers=self.headers).status_code, 200)
        decide.assert_called_once_with('plan-1', 'approved', 'dashboard-token-holder', body['terms'])
    def test_authentication_and_invalid_date(self):
        self.assertEqual(self.client.get('/api/dashboard').status_code,401)
        self.assertEqual(self.client.get('/api/dashboard?as_of=bad',headers=self.headers).status_code,422)
    @patch('dashboard_api.main.repo.analyst_case')
    def test_analyst_endpoint_is_authenticated_and_selects_the_business_date(self, analyst_case):
        saved = {'as_of': '2026-01-01', 'report': {'status': 'act'}, 'plan_state': None}
        analyst_case.return_value = saved
        url = '/api/analyst?as_of=2026-01-01'
        self.assertEqual(self.client.get(url).status_code, 401)
        response = self.client.get(url, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), saved)
        analyst_case.assert_called_once_with(date(2026, 1, 1))
    @patch('dashboard_api.main.repo.snapshot')
    def test_dashboard_and_invoice_pagination(self, snapshot):
        snapshot.return_value={'as_of':'2026-01-01','balance':None,'receivables':30,'payables':0,'invoices':[{'invoice_number':'NB-1'},{'invoice_number':'NB-2'}],'bills':[],'transactions':[],'signals':[]}
        self.assertEqual(self.client.get('/api/dashboard?as_of=2026-01-01',headers=self.headers).json()['receivables'],30)
        r=self.client.get('/api/invoices?as_of=2026-01-01&q=NB-2&limit=1',headers=self.headers)
        self.assertEqual(r.json()['items'][0]['invoice_number'],'NB-2')
        self.assertEqual(r.json()['total'],1)
    @patch('dashboard_api.main.repo.forecasts',return_value=[])
    def test_empty_forecast(self, forecast):
        self.assertEqual(self.client.get('/api/forecast?as_of=2026-01-01',headers=self.headers).json()['items'],[])
    @patch('dashboard_api.main.outbound_email.send_via_gmail', return_value={'status':'sent','mailpit':'captured'})
    def test_send_requires_auth_and_allowed_origin(self, send):
        body={'review_digest':'digest'}
        self.assertEqual(self.client.post('/api/email-drafts/1/send',json=body).status_code,401)
        with patch.dict(os.environ, {'BUSINESS_EMAIL':'office@example.com'}):
            self.assertEqual(self.client.post('/api/email-drafts/1/send',json=body,headers={**self.headers,'Origin':'https://evil.example'}).status_code,403)
            self.assertEqual(self.client.post('/api/email-drafts/1/send',json=body,headers=self.headers).json()['status'],'sent')
        send.assert_called_once_with(1,'office@example.com','digest')
    @patch('dashboard_api.main.repo.snapshot',side_effect=RuntimeError('secret database error'))
    def test_errors_do_not_leak(self, snapshot):
        r=self.client.get('/api/dashboard?as_of=2026-01-01',headers=self.headers)
        self.assertEqual(r.status_code,503); self.assertNotIn('secret',r.text)

if __name__=='__main__': unittest.main()
