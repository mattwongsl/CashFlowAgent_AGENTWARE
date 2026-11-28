"""EmailSource interface: the rest of the app never cares where emails come from."""
from __future__ import annotations

from abc import ABC, abstractmethod


class EmailSource(ABC):
    """A source of inbound emails (seeded table, Gmail, ...)."""

    name: str = "base"

    @abstractmethod
    def sync(self) -> int:
        """Fetch new emails from the source and upsert them into `emails` via db.upsert_emails().
        Return number of new emails. Must be idempotent (safe to call repeatedly)."""
