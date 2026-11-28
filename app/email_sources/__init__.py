"""Email source factory. Pick with EMAIL_SOURCE=seed|gmail in .env (default: seed)."""
from __future__ import annotations

import os

from dotenv import load_dotenv

from app.email_sources.base import EmailSource


def get_email_source() -> EmailSource:
    """Return the configured EmailSource. The rest of the app only uses this + EmailSource.sync()."""
    load_dotenv()
    kind = (os.getenv("EMAIL_SOURCE") or "seed").strip().lower()
    if kind == "seed":
        from app.email_sources.seeded_source import SeededEmailSource
        return SeededEmailSource()
    if kind == "gmail":
        from app.email_sources.gmail_source import GmailEmailSource
        return GmailEmailSource()
    if kind == "mailpit":
        from app.email_sources.mailpit_source import MailpitEmailSource
        return MailpitEmailSource()
    raise ValueError(f"Unknown EMAIL_SOURCE={kind!r} (expected 'seed', 'gmail' or 'mailpit')")


__all__ = ["EmailSource", "get_email_source"]
