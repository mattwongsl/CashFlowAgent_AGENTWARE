"""Guardrails enforced in code (not in a prompt).

1. Action policy (config/guardrails.json):
   * automatic: free, reversible things (pay a bill on its due date instead of early, i.e. a
     `reschedule_bill` that doesn't go past the due date; forecasts; drafts);
   * automatic within limits: payment reminders (template only, to the customer's known address, at most
     `max_per_invoice` per invoice per `window_days`) and early-payment discounts (at most
     `auto_max_pct` and `auto_max_amount` per invoice, `weekly_budget` in total, known address only);
   * owner approval: borrowing (overdraft, invoice finance), paying or deferring bills, deleting, sending
     to an unknown address, anything over a limit, and anything not listed.
   `authorize()` decides; `enforce()` raises PermissionError unless the action is automatic or the owner
   approved that exact action (an `actions` row with status 'approved'). Every decision is audited.
2. Egress allowlist: `install_egress_allowlist()` blocks outbound connections except to the hosts the
   agent needs (Supabase, Adaption Labs for the email reader and agent, local Mailpit).
"""
from __future__ import annotations

import json
import os
import socket
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from app.audit import audit

POLICY_PATH = Path(__file__).resolve().parent.parent / "config" / "guardrails.json"
# Kept for compatibility with earlier callers: action types that are never automatic.
IRREVERSIBLE = {"send", "send_email", "pay", "payment", "delete", "overwrite", "deploy", "overdraft",
                "invoice_finance", "borrow", "defer_bill"}
SENT_STATUSES = {"sent", "captured_mailpit", "done", "approved", "executed"}
LEVER_ACTION = {"MoveBillToDueDate": "move_bill_to_due_date", "SendReminder": "reminder",
                "EarlyPaymentDiscount": "discount_offer", "Overdraft": "overdraft",
                "InvoiceFinance": "invoice_finance", "DeferBill": "defer_bill", "CustomChange": "custom_change"}


@dataclass
class Decision:
    action: str
    allowed: bool                     # may run without the owner
    needs_approval: bool
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


def load_policy(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or os.getenv("GUARDRAILS_POLICY") or POLICY_PATH).read_text())


def _known(recipient: str | None, customer: dict | None) -> bool:
    if not recipient or not customer:
        return False
    known = {(customer.get(k) or "").strip().lower() for k in ("email", "ap_email")}
    return recipient.strip().lower() in known - {""}


def _recent(history: list[dict] | None, action: str, days: int, now: datetime) -> list[dict]:
    since = now - timedelta(days=days)
    out = []
    for a in history or []:
        if a.get("type") != action or a.get("status") not in SENT_STATUSES:
            continue
        ts = a.get("created_at")
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if ts is None or ts >= since:
            out.append(a)
    return out


def authorize(action: str, *, target_id: int | str | None = None, amount: float | None = None,
              pct: float | None = None, recipient: str | None = None, customer: dict | None = None,
              history: list[dict] | None = None, policy: dict | None = None, now: datetime | None = None,
              new_date=None, due_date=None, audit_it: bool = True) -> Decision:
    """Decide whether `action` may run on its own under the policy. No side effects except the audit row."""
    p = policy or load_policy()
    now = now or datetime.now(timezone.utc)

    def done(allowed: bool, reason: str) -> Decision:
        d = Decision(action, allowed, not allowed, reason)
        if audit_it:
            audit("guardrail.decision", action=action, target_id=target_id, amount=amount, pct=pct,
                  allowed=allowed, reason=reason)
        return d

    if action in p.get("auto", {}):
        return done(True, p["auto"][action])
    if action == "reschedule_bill":                       # the schema's name for moving a bill's pay date
        if new_date is None or due_date is None:
            return done(False, "reschedule without dates: needs approval")
        if str(new_date)[:10] <= str(due_date)[:10]:
            return done(True, "pay on or before the due date: free and reversible")
        return done(False, "paying after the due date (late) needs the supplier's agreement and approval")
    if action == "reminder":
        r = p.get("reminder", {})
        if not r.get("auto"):
            return done(False, "reminders need approval (policy)")
        if r.get("known_address_only", True) and not _known(recipient, customer):
            return done(False, "recipient is not the customer's known address")
        sent = [a for a in _recent(history, "reminder", r.get("window_days", 7), now)
                if str(a.get("target_id")) == str(target_id)]
        if len(sent) >= r.get("max_per_invoice", 1):
            return done(False, f"already reminded about this invoice in the last {r.get('window_days', 7)} days")
        return done(True, "reminder within limits")
    if action == "discount_offer":
        d = p.get("discount_offer", {})
        if pct is None or amount is None:
            return done(False, "discount size unknown")
        if pct > d.get("auto_max_pct", 0) + 1e-9:
            return done(False, f"{pct:.1%} is above the {d.get('auto_max_pct', 0):.1%} automatic limit")
        if amount > d.get("auto_max_amount", 0) + 1e-9:
            return done(False, f"${amount:,.0f} is above the ${d.get('auto_max_amount', 0):,.0f} automatic limit")
        if d.get("known_address_only", True) and recipient is not None and not _known(recipient, customer):
            return done(False, "recipient is not the customer's known address")
        spent = sum(float(a.get("cost") or 0) for a in _recent(history, "discount_offer", 7, now))
        if spent + amount > d.get("weekly_budget", 0) + 1e-9:
            return done(False, f"weekly discount budget ${d.get('weekly_budget', 0):,.0f} would be exceeded "
                               f"(${spent:,.0f} already used)")
        return done(True, "discount within limits")
    return done(False, "needs owner approval (borrowing, paying, deleting or not on the automatic list)")


def enforce(action: str, target_type: str, target_id: int | str, *, approved_actions: list[dict] | None = None,
            **kwargs) -> Decision:
    """Allow if automatic under the policy or the owner approved this exact action; else PermissionError."""
    d = authorize(action, target_id=target_id, **kwargs)
    if d.allowed:
        return d
    if approved_actions is None:
        from app import db
        approved_actions = (db.client().table("actions").select("id, type, target_type, target_id, status")
                            .eq("type", action).eq("target_type", target_type).eq("target_id", target_id)
                            .eq("status", "approved").execute().data or [])
    ok = any(a.get("status") == "approved" and a.get("type") == action and a.get("target_type") == target_type
             and str(a.get("target_id")) == str(target_id) for a in approved_actions)
    audit("guardrail.allowed" if ok else "guardrail.blocked", action=action, target_type=target_type,
          target_id=target_id, reason="approved by owner" if ok else d.reason)
    if not ok:
        raise PermissionError(f"{action} on {target_type} {target_id} needs owner approval: {d.reason}")
    return Decision(action, True, True, "approved by owner")


def require_approval(action_type: str, target_type: str, target_id: int | str, *, approved_actions=None, **kwargs) -> None:
    """Backward-compatible wrapper around enforce()."""
    enforce(action_type, target_type, target_id, approved_actions=approved_actions, **kwargs)


def lever_needs_approval(lever: dict, invoice_amount: float | None = None, policy: dict | None = None) -> bool:
    """Static check for a forecast lever (no history): would it need the owner?"""
    action = LEVER_ACTION.get(lever.get("lever"), "unknown")
    if action == "discount_offer":
        pct = float(lever.get("pct") or 0)
        d = authorize(action, pct=pct, amount=pct * float(invoice_amount or 0), policy=policy, audit_it=False)
    elif action == "reminder":
        return not (policy or load_policy()).get("reminder", {}).get("auto", False)
    else:
        d = authorize(action, policy=policy, audit_it=False)
    return d.needs_approval


# ----------------------------------------------------------------------------- egress allowlist

_installed = False
_allowed: set[str] = set()
_real_getaddrinfo = socket.getaddrinfo


def default_allowlist() -> set[str]:
    hosts = {"generativelanguage.googleapis.com", "127.0.0.1", "localhost", "::1"}
    for var in ("SUPABASE_URL", "SUPABASE_DB_URL", "ADAPTION_BASE_URL", "DRAFT_LLM_ENDPOINT", "EMAIL_EXTRACTION_BASE_URL"):
        h = urlparse(os.getenv(var) or "").hostname
        if h:
            hosts.add(h)
    hosts.add(urlparse(os.getenv("ADAPTION_BASE_URL") or "https://api.prod.adaptionlabs.ai").hostname)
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

    def guarded(host, *args, **kwargs):
        h = host.decode() if isinstance(host, bytes) else str(host)
        if h not in _allowed:
            audit("guardrail.egress_blocked", host=h)
            raise PermissionError(f"egress to {h} is not on the allowlist")
        return _real_getaddrinfo(host, *args, **kwargs)

    socket.getaddrinfo = guarded
    _installed = True
    audit("guardrail.egress_allowlist", hosts=sorted(_allowed))
    return set(_allowed)


def uninstall_egress_allowlist() -> None:
    """Restore normal networking (tests)."""
    global _installed
    socket.getaddrinfo = _real_getaddrinfo
    _installed = False
