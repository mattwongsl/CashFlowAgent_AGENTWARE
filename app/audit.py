"""Audit trail: every agent step is logged with enough detail to reconstruct and replay the run.

Each call writes one row to `event_log` (step + details JSON, timestamped by the database) and, when a
local trace file is set, the same record as a JSON line (used for Trap Pack traces). Details carry ids
(message_id, invoice_id, run id), decisions and model usage, never secrets. Untrusted text is only
stored as short excerpts.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

RUN_ID = os.getenv("AGENT_RUN_ID") or uuid.uuid4().hex[:12]
_trace_path: str | None = None
_db_enabled = True


def set_trace_file(path: str | None) -> None:
    global _trace_path
    _trace_path = path


def set_db_logging(enabled: bool) -> None:
    global _db_enabled
    _db_enabled = enabled


def excerpt(text: str | None, n: int = 160) -> str | None:
    if text is None:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + "…"


def audit(step: str, **details: Any) -> dict:
    record = {"run_id": RUN_ID, "ts": datetime.now(timezone.utc).isoformat(), "step": step, **details}
    safe = json.loads(json.dumps(record, default=str))
    if _db_enabled:
        try:
            from app import db
            db.log_event(step, safe)
        except Exception:                       # auditing must never crash the agent; the trace still has it
            safe["db_log_failed"] = True
    if _trace_path:
        with open(_trace_path, "a") as fh:
            fh.write(json.dumps(safe) + "\n")
    return safe
