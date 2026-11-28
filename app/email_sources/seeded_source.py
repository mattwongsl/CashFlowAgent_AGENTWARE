"""Seeded inbox: emails already live in the `emails` table (written by `python -m seed.seed`)."""
from __future__ import annotations

from typing import Any

from app import db
from app.email_sources.base import EmailSource


class SeededEmailSource(EmailSource):
    """Option 1 (now): the seed script already inserted the inbox, so sync is a no-op."""

    name = "seed"

    def sync(self) -> int:
        """Nothing to fetch — seeded emails are already in the table."""
        return 0

    def release_next(self) -> dict[str, Any] | None:
        """Live-demo drip: make the next held-back story email visible (returns it, or None)."""
        return db.release_next_held_email()
