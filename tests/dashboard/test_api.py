import os
import unittest
from datetime import date
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from dashboard_api.main import app

class DashboardApiTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'DASHBOARD_API_TOKEN':'secret', 'DEMO_AUTO_ACCEPT_OVERDRAFT':'0'})
        self.env.start(); self.client = TestClient(app); self.headers={'Authorization':'Bearer secret'}
    def tearDown(self): self.env.stop()

    @patch('dashboard_api.main.repo.forecast_activity', return_value={'items': [{'source': 'email', 'status': 'pending'}]})
    def test_forecast_activity_requires_token(self, activity):
        self.assertEqual(self.client.get('/api/forecast-activity').status_code, 401)
        self.assertEqual(self.client.get('/api/forecast-activity', headers=self.headers).json()['items'][0]['status'], 'pending')

    def test_dashboard_connection_checks_the_access_key(self):
        self.assertEqual(self.client.get('/api/session').status_code, 401)
        self.assertEqual(self.client.get('/api/session', headers=self.headers).json(), {'connected': True})

    def test_same_origin_demo_request_reaches_input_validation(self):
        body = {'as_of': '2026-01-01', 'invoice_number': 'NB-1', 'scenario': 'dispute'}
        response = self.client.post('/api/mailpit-demo', json=body,
                                    headers={**self.headers, 'Origin': 'http://testserver'})
        self.assertEqual(response.status_code, 422)
        blocked = self.client.post('/api/mailpit-demo', json=body,
                                   headers={**self.headers, 'Origin': 'https://unrelated.example'})
        self.assertEqual(blocked.status_code, 403)

    @patch('dashboard_api.main.repo.cash_overview', return_value={'forecast': None})
    def test_cash_overview_selects_business_date(self, overview):
        response = self.client.get('/api/cash-overview?as_of=2026-01-01', headers=self.headers)
        self.assertEqual(response.json(), {'forecast': None})
        overview.assert_called_once_with(date(2026, 1, 1))

    @patch('dashboard_api.main.repo.db.decide_action_plan')
    def test_plan_decision_requires_auth_and_preserves_reviewed_terms(self, decide):
        decide.return_value = {'decision': 'approved'}
        body = {'decision': 'approved', 'terms': [{'type': 'reminder', 'target_id': 7}]}
        self.assertEqual(self.client.post('/api/action-plans/plan-1/decision', json=body).status_code, 401)
        self.assertEqual(self.client.post('/api/action-plans/plan-1/decision', json=body, headers={**self.headers, 'Origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.post('/api/action-plans/plan-1/decision', json=body, headers=self.headers).status_code, 200)
        decide.assert_called_once_with('plan-1', 'approved', 'dashboard-token-holder', body['terms'])

    @patch('dashboard_api.main.repo.db.approve_demo_overdraft_plan', return_value={'decision': 'approved'})
    def test_demo_approval_uses_atomic_overdraft_activation(self, approve):
        with patch.dict(os.environ, {'DEMO_AUTO_ACCEPT_OVERDRAFT': '1'}):
            body = {'decision': 'approved', 'terms': [{'type': 'overdraft', 'limit': 2273.18}]}
            response = self.client.post('/api/action-plans/plan-1/decision', json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        approve.assert_called_once_with('plan-1', 'dashboard-token-holder', body['terms'])
    def test_authentication_and_invalid_date(self):
        self.assertEqual(self.client.get('/api/dashboard').status_code,401)
        self.assertEqual(self.client.get('/api/dashboard?as_of=bad',headers=self.headers).status_code,422)

    @patch('dashboard_api.main.supplier_actions.apply', return_value={'status': 'done', 'forecast_queued': True})
    def test_approved_bill_apply_preserves_exact_review_and_confirmation(self, apply):
        body = {'review_digest': 'reviewed', 'confirmation': 'supplier email'}
        url = '/api/bill-actions/5/apply'
        self.assertEqual(self.client.post(url, json=body).status_code, 401)
        self.assertEqual(self.client.post(url, json=body,
                         headers={**self.headers, 'Origin': 'https://other.example'}).status_code, 403)
        response = self.client.post(url, json=body, headers=self.headers)
        self.assertTrue(response.json()['forecast_queued'])
        self.assertEqual(apply.call_args.args[0], 5)
        self.assertEqual(apply.call_args.args[2:], ('supplier email', 'reviewed'))

    @patch('dashboard_api.main.repo.db.get_cash_followups', return_value=[{'invoice_number': 'NB-1', 'outcome': 'partially_paid'}])
    def test_payment_follow_up_requires_dashboard_access(self, followups):
        url = '/api/follow-ups?as_of=2026-01-01'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, headers=self.headers).json()['items'][0]['outcome'], 'partially_paid')
        followups.assert_called_once_with(date(2026, 1, 1))

    @patch('dashboard_api.main.repo.mailpit_demo', return_value={'items': [{'subject': 'Invoice NB-1 update'}]})
    def test_email_demo_uses_the_selected_business_date(self, events):
        url = '/api/mailpit-demo?as_of=2026-01-01'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, headers=self.headers).json()['items'][0]['subject'],
                         'Invoice NB-1 update')
        events.assert_called_once_with(date(2026, 1, 1))

    @patch('dashboard_api.main.repo.mailpit_case', return_value={'report': {'event_id': 'mailpit:specific'}})
    def test_email_review_loads_the_exact_run(self, case):
        url = '/api/mailpit-demo/mailpit:specific/case?as_of=2026-01-01'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, headers=self.headers).json()['report']['event_id'], 'mailpit:specific')
        case.assert_called_once_with('mailpit:specific', date(2026, 1, 1))

    @patch('dashboard_api.main.repo.mailpit_demo', return_value={'items': []})
    def test_workflow_includes_ledger_changes(self, events):
        response = self.client.get('/api/workflow?as_of=2026-01-01', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        events.assert_called_once_with(date(2026, 1, 1), True)

    @patch('dashboard_api.main.repo.retry_workflow', return_value=False)
    def test_workflow_retry_protects_running_or_successful_jobs(self, retry):
        url = '/api/workflow/mailpit:case/retry'
        self.assertEqual(self.client.post(url).status_code, 401)
        self.assertEqual(self.client.post(url, headers=self.headers).status_code, 409)
        retry.assert_called_once_with('mailpit:case')

    @patch('dashboard_api.main.repo.db.upsert_emails')
    @patch('dashboard_api.main.httpx.post')
    @patch('dashboard_api.main.repo.db.get_customer', return_value={'ap_email': 'customer@example.test'})
    @patch('dashboard_api.main.repo.db.get_invoice_by_number', return_value={
        'invoice_number': 'NB-1', 'status': 'sent', 'issued_date': '2026-01-01',
        'due_date': '2026-12-15', 'customer_id': 1, 'amount_outstanding': 100,
    })
    @patch('dashboard_api.main.day', return_value=date(2026, 11, 30))
    def test_demo_returns_the_mailpit_id_used_by_the_worker(self, day, lookup, customer, send, upsert):
        body = {'as_of': '2026-11-30', 'invoice_number': 'NB-1', 'scenario': 'dispute'}
        url = 'http://127.0.0.1:8025/api/v1/send'
        send.return_value = httpx.Response(200, json={'ID': 'mailpit-id'}, request=httpx.Request('POST', url))
        for import_error in (None, RuntimeError('temporary database issue')):
            with self.subTest(import_error=import_error):
                upsert.side_effect = import_error
                response = self.client.post('/api/mailpit-demo', json=body, headers=self.headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['message_id'], 'mailpit:mailpit-id')
                self.assertEqual(response.json()['subject'], 'Invoice NB-1 update (dispute)')
                self.assertEqual(upsert.call_args.args[0][0]['message_id'], 'mailpit:mailpit-id')
                self.assertEqual(send.call_args.args, (url,))
                self.assertIn('We dispute invoice NB-1', send.call_args.kwargs['json']['Text'])
        upsert.side_effect = None
        for scenario, expected in {'extension': 'to 2026-12-29', 'remittance': 'on 2026-11-30',
                                   'partial_dispute': 'CAD $50.00 of invoice NB-1'}.items():
            with self.subTest(scenario=scenario):
                response = self.client.post('/api/mailpit-demo', json={**body, 'scenario': scenario}, headers=self.headers)
                self.assertEqual(response.status_code, 200)
                self.assertIn(expected, response.json()['body_text'])
                self.assertIn(expected, send.call_args.kwargs['json']['Text'])

    @patch('app.bank_statement.db.import_bank_statement', return_value={'imported': 1, 'forecast_queued': True})
    def test_bank_upload_parses_statement_before_posting(self, post):
        url = '/api/bank-statements'
        body = {'source': 'operating-cad', 'as_of': '2026-01-01', 'closing_balance': '1040.00',
                'csv': 'external_id,booked_on,amount,description,invoice_number\n1,2026-01-01,40.00,Receipt,NB-1\n'}
        self.assertEqual(self.client.post(url, json=body).status_code, 401)
        self.assertEqual(self.client.post(url, json={**body, 'closing_balance': 'NaN'},
                                         headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post(url, json=body, headers=self.headers).json()['imported'], 1)
        post.assert_called_once_with('operating-cad', date(2026, 1, 1), '1040.00',
                                     [{'external_id': '1', 'booked_on': '2026-01-01', 'amount': '40.00',
                                       'description': 'Receipt', 'invoice_number': 'NB-1'}])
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
