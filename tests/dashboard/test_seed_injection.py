import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from dashboard_api.main import app
from seed.incidents import BUILDERS


class SeedInjectionTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'DASHBOARD_API_TOKEN': 'secret', 'DEMO_CONTROLS': '1'})
        self.env.start()
        self.client = TestClient(app)
        self.headers = {'Authorization': 'Bearer secret'}

    def tearDown(self):
        self.env.stop()

    def test_options_match_seed_and_require_auth(self):
        self.assertEqual(self.client.get('/api/mission/injection-types').status_code, 401)
        result = self.client.get('/api/mission/injection-types', headers=self.headers)
        self.assertEqual(set(result.json()['kinds']), set(BUILDERS))

    @patch('seed.incidents.inject')
    def test_inject_validates_and_uses_seed_injector(self, inject):
        body = {'kinds': ['late_payment', 'breakdown']}
        self.assertEqual(self.client.post('/api/mission/inject', json=body).status_code, 401)
        self.assertEqual(self.client.post('/api/mission/inject', json=body, headers={**self.headers, 'Origin': 'https://invalid.example'}).status_code, 403)
        for kinds in ([], ['unknown'], ['late_payment', 'late_payment']):
            self.assertEqual(self.client.post('/api/mission/inject', json={'kinds': kinds}, headers=self.headers).status_code, 422)
        inject.return_value = [SimpleNamespace(id='one', kind='late_payment', title='Late payment', summary='email')]
        response = self.client.post('/api/mission/inject', json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['items'][0]['id'], 'one')
        inject.assert_called_once_with([('late_payment', {}), ('breakdown', {})])

    @patch('seed.incidents.inject')
    def test_disabled_during_demo_or_active_mission(self, inject):
        body = {'kinds': ['dispute']}
        with patch.dict(os.environ, {'DEMO_CONTROLS': '0'}):
            self.assertEqual(self.client.post('/api/mission/inject', json=body, headers=self.headers).status_code, 403)
        with patch('dashboard_api.mission_api.mission.MISSIONS', {'run': {'status': 'running'}}):
            self.assertEqual(self.client.post('/api/mission/inject', json=body, headers=self.headers).status_code, 409)
        inject.assert_not_called()

    @patch('seed.incidents.inject', side_effect=SystemExit('secret connection string'))
    def test_database_failure_is_sanitized(self, inject):
        response = self.client.post('/api/mission/inject', json={'kinds': ['dispute']}, headers=self.headers)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('secret', response.text)
