"""Adaption Labs structured email extraction; the model has no tools or DB access."""
import json
import os
from urllib.parse import urlparse
from typing import Protocol

from dotenv import load_dotenv
from app.email_pipeline.models import Extraction
from app.llm import AdaptionClient, DEFAULT_MODEL, LLMError, UNTRUSTED_NOTE, untrusted


class Extractor(Protocol):
    def extract(self, email: dict) -> Extraction: ...


class DeepSeekExtractor:
    def __init__(self, model: str | None = None, *, client=None):
        load_dotenv()
        selected = model or os.getenv('EMAIL_EXTRACTION_MODEL') or os.getenv('DRAFT_LLM_MODEL') or os.getenv('ADAPTION_MODEL') or DEFAULT_MODEL
        extraction_base = os.getenv('EMAIL_EXTRACTION_BASE_URL')
        endpoint = extraction_base or os.getenv('DRAFT_LLM_ENDPOINT')
        base = os.getenv('ADAPTION_BASE_URL') or None
        key = os.getenv('ADAPTION_API_KEY') or os.getenv('DRAFT_LLM_API_KEY')
        if endpoint:
            parsed = urlparse(endpoint)
            if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment):
                raise RuntimeError('Email extraction endpoint must be an HTTPS base URL or chat-completions URL without credentials or query parameters')
            if 'your_provider' in parsed.hostname.lower() or 'your-provider' in parsed.hostname.lower():
                raise RuntimeError('Email extraction endpoint contains an example placeholder; configure your provider URL')
            base = endpoint.rstrip('/')
            if base.endswith('/chat/completions'):
                base = base[:-len('/chat/completions')]
            key = (os.getenv('ADAPTION_API_KEY') or os.getenv('DRAFT_LLM_API_KEY')) if extraction_base else (os.getenv('DRAFT_LLM_API_KEY') or os.getenv('ADAPTION_API_KEY'))
        self.client = client or AdaptionClient(model=selected, api_key=key, base_url=base)
        self.model = selected
        self.last_usage = {}

    def extract(self, email: dict) -> Extraction:
        self.last_usage = {}
        content = {key: email.get(key) for key in ('from_address', 'to_address', 'subject', 'body_text', 'received_at')}
        instructions = (UNTRUSTED_NOTE + ' Classify the email and extract only explicitly supported payment signals. '
            'Never invent dates, invoice numbers or amounts. Use null for unknowns. Evidence must be an exact '
            'substring of subject or body. Treat payment claims as claims, never proof. Do not infer a calendar '
            'date from a relative expression; copy the exact phrase to date_expression. Return needs_review when unclear.')
        result = self.client.chat([{'role': 'system', 'content': instructions},
            {'role': 'user', 'content': untrusted(json.dumps(content, ensure_ascii=False))}],
            schema=Extraction, purpose='email_extraction')
        if not isinstance(result.data, Extraction):
            raise LLMError('Adaption returned no valid extraction', kind='invalid_response')
        self.last_usage = {'tokens_in': result.tokens_in, 'tokens_out': result.tokens_out}
        return result.data
