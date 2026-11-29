"""Configurable OpenAI-compatible draft provider; no provider URL is assumed."""
import os
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv


class DeepSeekDraftProvider:
    def __init__(self):
        load_dotenv()
        self.url = os.getenv("DRAFT_LLM_ENDPOINT", "")
        self.model = os.getenv("DRAFT_LLM_MODEL", "")
        self.key = os.getenv("DRAFT_LLM_API_KEY", "")
        parsed = urlparse(self.url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise RuntimeError("Set DRAFT_LLM_ENDPOINT to your provider's HTTPS chat completions endpoint")
        if not self.model or not self.key:
            raise RuntimeError("Set DRAFT_LLM_MODEL and DRAFT_LLM_API_KEY")

    def draft(self, instructions: str, facts: str) -> str:
        response = requests.post(self.url, headers={"Authorization": f"Bearer {self.key}"},
                                 json={"model": self.model, "messages": [
                                     {"role": "system", "content": instructions},
                                     {"role": "user", "content": facts}], "temperature": 0.3,
                                     "max_tokens": 500}, timeout=30, allow_redirects=False)
        response.raise_for_status()
        try:
            body = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError("Draft provider returned an invalid response") from None
        if not isinstance(body, str) or not body.strip() or len(body) > 5000:
            raise RuntimeError("Draft provider returned an empty or oversized draft")
        return body.strip()
