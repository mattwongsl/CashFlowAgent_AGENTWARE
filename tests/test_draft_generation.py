import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

from app import outbound_email
from app.draft_generation import forecast_adapter, service
from app.draft_generation.provider import DeepSeekDraftProvider
from test_outbound_email import MemoryDB


class DraftDB(MemoryDB):
    def __init__(self):
        super().__init__()
        self.snapshots = set()
        self.customer = {"name": "Customer", "ap_email": "ap@example.com"}
        self.actions[1] = {"id": 1, "type": "reminder", "target_type": "invoice", "target_id": 7,
                           "status": "proposed", "draft_text": None, "forecast_run_id": 42,
                           "details": {"priority": "urgent"}}
    def get_customer(self, customer_id): return dict(self.customer)
    def record_draft_snapshot(self, action_id, fingerprint): self.snapshots.add((action_id, fingerprint))
    def has_draft_snapshot(self, action_id, fingerprint): return (action_id, fingerprint) in self.snapshots
    def save_generated_draft(self, action, body):
        current = self.actions[action['id']]
        if current != action or current['draft_text'] is not None: return False
        current.update(draft_text=body, status='awaiting_approval')
        return True


class Provider:
    def draft(self, instructions, facts):
        self.facts = json.loads(facts)
        return 'Please arrange payment for invoice NB-7. Thank you.'


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.db = DraftDB()
        for module in (outbound_email, service, forecast_adapter):
            p = patch.object(module, 'db', self.db)
            p.start()
            self.addCleanup(p.stop)

    def test_generated_draft_is_reviewable_and_freshness_checked(self):
        provider = Provider()
        body = service.generate_for_action(1, provider, today=date(2026, 11, 2))
        self.assertEqual(provider.facts['tone'], 'firm and respectful')
        self.assertNotIn('ap_email', provider.facts)
        self.assertEqual(self.db.actions[1]['draft_text'], body)
        self.assertEqual(outbound_email.preview(1, 'office@example.com')['body'], body)
        self.db.invoice['amount_outstanding'] = 10.0
        with self.assertRaises(ValueError): outbound_email.preview(1, 'office@example.com')

    def test_recipient_change_invalidates_draft(self):
        service.generate_for_action(1, Provider(), today=date(2026, 11, 2))
        self.db.customer['ap_email'] = 'new@example.com'
        with self.assertRaises(ValueError): outbound_email.preview(1, 'office@example.com')

    def test_repeat_does_not_replace_existing_draft(self):
        service.generate_for_action(1, Provider(), today=date(2026, 11, 2))
        with self.assertRaises(ValueError): service.generate_for_action(1, Provider())

    def test_normal_tone_and_race_do_not_save(self):
        self.db.actions[1]['details'] = {}
        provider = Provider()
        with patch.object(self.db, 'save_generated_draft', return_value=False):
            with self.assertRaises(ValueError): service.generate_for_action(1, provider, today=date(2026, 11, 2))
        self.assertEqual(provider.facts['tone'], 'polite and professional')
        self.assertEqual(self.db.actions[1]['status'], 'proposed')

    def test_provider_requires_explicit_https_configuration(self):
        with patch.dict('os.environ', {'DRAFT_LLM_ENDPOINT': 'http://localhost', 'DRAFT_LLM_MODEL': 'x', 'DRAFT_LLM_API_KEY': 'x'}):
            with self.assertRaises(RuntimeError): DeepSeekDraftProvider()

    @patch('app.draft_generation.provider.requests.post')
    def test_provider_uses_configured_endpoint_and_extracts_body(self, post):
        post.return_value = Mock(json=lambda: {'choices': [{'message': {'content': ' A reminder. '}}]})
        with patch.dict('os.environ', {'DRAFT_LLM_ENDPOINT': 'https://provider.example/v1/chat/completions',
                                      'DRAFT_LLM_MODEL': 'test-model', 'DRAFT_LLM_API_KEY': 'test-key'}):
            self.assertEqual(DeepSeekDraftProvider().draft('instructions', 'facts'), 'A reminder.')
        self.assertEqual(post.call_args.args[0], 'https://provider.example/v1/chat/completions')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertEqual(post.call_args.kwargs['json']['model'], 'test-model')


if __name__ == '__main__': unittest.main()
