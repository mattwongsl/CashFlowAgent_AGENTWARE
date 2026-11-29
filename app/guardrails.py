"""Guardrails enforced in code (not in a prompt).

1. Action policy: irreversible actions (send, pay, delete, overwrite, deploy, borrow) are blocked unless a
   human approved that exact action: an `actions` row with status 'approved' for the same type and
   target. `require_approval()` raises PermissionError otherwise and the attempt is audited. Free,
   reversible fixes (move a bill back to its due date, an internal reminder draft) don't need it.
2. Egress allowlist: `install_egress_allowlist()` blocks every outbound network connection except to
   the hosts the agent needs (Supabase, the Gemini API, local Mailpit). Blocked attempts are audited
   and raise PermissionError, so a planted "fetch this URL" or "send to this address" can't get out.
"""
from __future__ import annotations

import os
import socket
from urllib.parse import urlparse

from app.audit import audit

IRREVERSIBLE = {"send", "send_email", "pay", "payment", "delete", "overwrite", "deploy", "overdraft",
                "invoice_finance", "borrow", "discount_offer"}

_installed = False
_allowed: set[str] = set()
_real_getaddrinfo = socket.getaddrinfo


def require_approval(action_type: str, target_type: str, target_id: int | str, *, approved_actions=None) -> None:
    """Raise PermissionError unless an approved `actions` row matches (type, target). Audited either way."""
    if action_type not in IRREVERSIBLE:
        audit("guardrail.allowed", action=action_type, target_type=target_type, target_id=target_id, reason="reversible")
        return
    if approved_actions is None:
        from app import db
        approved_actions = (db.client().table("actions").select("id, type, target_type, target_id, status")
                            .eq("type", action_type).eq("target_type", target_type).eq("target_id", target_id)
                            .eq("status", "approved").execute().data or [])
    ok = any(a.get("status") == "approved" and a.get("type") == action_type and a.get("target_type") == target_type
             and str(a.get("target_id")) == str(target_id) for a in approved_actions)
    audit("guardrail.allowed" if ok else "guardrail.blocked", action=action_type, target_type=target_type,
          target_id=target_id, reason="approved by owner" if ok else "irreversible action without owner approval")
    if not ok:
        raise PermissionError(f"{action_type} on {target_type} {target_id} needs owner approval")


def default_allowlist() -> set[str]:
    hosts = {"generativelanguage.googleapis.com", "127.0.0.1", "localhost", "::1"}
    for var in ("SUPABASE_URL", "SUPABASE_DB_URL"):
        v = os.getenv(var) or ""
        h = urlparse(v).hostname
        if h:
            hosts.add(h)
    hosts |= {h.strip() for h in (os.getenv("EGRESS_ALLOWLIST") or "").split(",") if h.strip()}
    return hosts


def install_egress_allowlist(extra: set[str] | None = None) -> set[str]:
    """Block outbound connections to hosts not on the allowlist (process-wide)."""
    global _installed
    from dotenv import load_dotenv
    load_dotenv()
    _allowed.clear()
    _allowed.update(default_allowlist() | set(extra or ()))
    if _installed:
        return set(_allowed)
    real = _real_getaddrinfo

    def guarded(host, *args, **kwargs):
        h = host.decode() if isinstance(host, bytes) else str(host)
        if h not in _allowed:
            audit("guardrail.egress_blocked", host=h)
            raise PermissionError(f"egress to {h} is not on the allowlist")
        return real(host, *args, **kwargs)

    socket.getaddrinfo = guarded
    _installed = True
    audit("guardrail.egress_allowlist", hosts=sorted(_allowed))
    return set(_allowed)


def uninstall_egress_allowlist() -> None:
    """Restore normal networking (tests)."""
    global _installed
    socket.getaddrinfo = _real_getaddrinfo
    _installed = False
