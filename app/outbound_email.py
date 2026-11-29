"""Stage forecast reminders and submit reviewed messages to local Mailpit only.

The database record is written before SMTP. A failed or interrupted submission is
ambiguous and must be reconciled manually, never automatically retried.
"""
from __future__ import annotations

import hashlib
import json
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr

from app import db
from app import gmail_sender
from app import guardrails


def stage_reminders(evaluation, forecast_run_id: int) -> list[int]:
    """Turn SendReminder levers into reviewable actions; never send here.

    Pass one evaluation (typically rank_fixes(...)[0], the recommended plan),
    not both the plan and its individual alternatives.
    """
    if not isinstance(forecast_run_id, int) or isinstance(forecast_run_id, bool) or forecast_run_id <= 0:
        raise ValueError("A saved forecast run id is required")
    changes = evaluation.changes if hasattr(evaluation, "changes") else evaluation["changes"]
    ids = []
    seen = set()
    for change in changes:
        if change.get("lever") != "SendReminder":
            continue
        invoice_id = change.get("invoice_id")
        if not isinstance(invoice_id, int) or isinstance(invoice_id, bool) or invoice_id <= 0:
            raise ValueError("Invalid reminder invoice id")
        if invoice_id in seen:
            continue
        seen.add(invoice_id)
        invoice = _open_invoice(invoice_id)
        body = _reminder_body(invoice)
        ids.append(db.save_action(forecast_run_id, "reminder", "invoice", invoice_id,
                                  "awaiting_approval", draft_text=body))
    return ids


def _reminder_body(invoice: dict) -> str:
    return (f"Hello,\n\nThis is a friendly reminder about invoice {invoice['invoice_number']}, "
            f"due {invoice['due_date']}, with an outstanding balance of "
            f"${invoice['amount_outstanding']:,.2f}. Please let us know when payment is expected "
            "or if you have any questions.\n\nThank you.")


def _open_invoice(invoice_id: int) -> dict:
    invoice = next((row for row in db.get_unpaid_invoices() if row["id"] == invoice_id), None)
    if not invoice or invoice.get("status") not in ("sent", "overdue", "partially_paid"):
        raise ValueError("Invoice is no longer eligible for a reminder")
    if invoice.get("amount_outstanding", 0) <= 0:
        raise ValueError("Invoice has no outstanding balance")
    return invoice


def _check_policy(content: dict) -> None:
    """Guardrail policy (config/guardrails.json): reminders go out automatically only to the customer's
    known address and at most once per invoice per week; otherwise PermissionError before any claim."""
    invoice = _open_invoice(content["invoice_id"])
    guardrails.enforce("reminder", "invoice", content["invoice_id"], recipient=content["to_address"],
                       customer=db.get_customer(invoice["customer_id"]), history=db.get_recent_actions(7))


def _address(value: str) -> str:
    name, address = parseaddr(value or "")
    if name or address != (value or "").strip() or address.count("@") != 1 or any(c.isspace() for c in address):
        raise ValueError("Expected one plain email address")
    local, domain = address.split("@")
    if not local or not domain or "." not in domain:
        raise ValueError("Invalid email address")
    return address


def preview(action_id: int, business_email: str) -> dict:
    action = db.get_action(action_id)
    if not action or action.get("status") != "awaiting_approval" or action.get("type") != "reminder" or action.get("target_type") != "invoice":
        raise ValueError("Action is not an awaiting-approval invoice reminder")
    if action.get("plan_id"):
        raise ValueError("Analyst plan actions require the plan-aware executor before sending")
    invoice = _open_invoice(action["target_id"])
    customer = db.get_customer(invoice["customer_id"])
    if not customer or not action.get("draft_text"):
        raise ValueError("Customer or reminder draft is missing")
    if action["draft_text"] != _reminder_body(invoice):
        from app.draft_generation.service import snapshot_fingerprint
        recipient = _address(customer.get("ap_email") or customer.get("email"))
        fingerprint = snapshot_fingerprint(action_id, invoice, recipient, action["draft_text"])
        if not db.has_draft_snapshot(action_id, fingerprint):
            raise ValueError("Invoice, recipient or draft changed since generation; stage a fresh reminder")
    data = {"action_id": action_id, "invoice_id": invoice["id"], "from_address": _address(business_email),
            "to_address": _address(customer.get("ap_email") or customer.get("email")),
            "subject": f"Payment reminder: invoice {invoice['invoice_number']}",
            "body": action["draft_text"], "amount_outstanding": invoice["amount_outstanding"],
            "due_date": invoice["due_date"]}
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return {**data, "review_digest": digest}


def send_to_mailpit(action_id: int, business_email: str, review_digest: str) -> str:
    """Submit one reviewed reminder to 127.0.0.1:1025; return its message ID.

    Mailpit captures messages locally; it does not deliver them to a customer.
    Any exception after the action claim requires manual reconciliation.
    """
    content = preview(action_id, business_email)
    if not review_digest or review_digest != content["review_digest"]:
        raise ValueError("Review digest does not match the current message; preview again")
    _check_policy(content)
    action = db.get_action(action_id)
    if not action or action.get("draft_text") != content["body"] or action.get("target_id") != content["invoice_id"]:
        raise ValueError("Action changed; preview again")
    if not db.claim_reminder(action):
        raise ValueError("Action was already claimed or changed; do not resend")

    message_id = make_msgid(domain="agentware.local")
    now = datetime.now(timezone.utc).isoformat()
    row = {"message_id": message_id, "thread_id": f"action:{action_id}", "source": "outbound_mailpit",
           "from_address": content["from_address"], "to_address": content["to_address"],
           "subject": content["subject"], "body_text": content["body"], "received_at": now,
           "visible": False, "held_back": False, "labels": ["outbound", "submission_pending"]}
    # Abort before SMTP if the intent cannot be durably recorded. Do not retry
    # the claimed action automatically even when the database response is lost.
    if db.upsert_emails([row]) != 1:
        raise RuntimeError("Outbound intent was not confirmed; reconcile the claimed action")
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = content["from_address"], content["to_address"], content["subject"]
    message["Message-ID"] = message_id
    message.set_content(content["body"])
    with smtplib.SMTP("127.0.0.1", 1025, timeout=10) as smtp:
        smtp.send_message(message)
    db.set_outbound_email_labels(message_id, ["outbound", "captured_mailpit"])
    db.update_action_status(action_id, "captured_mailpit")
    return message_id


def send_via_gmail(action_id: int, business_email: str, review_digest: str) -> dict:
    """Send once via Gmail, then capture a local copy. Never retry ambiguous sends."""
    content = preview(action_id, business_email)
    if not review_digest or review_digest != content["review_digest"]:
        raise ValueError("Review digest does not match the current message; preview again")
    _check_policy(content)
    # Verify both credentials and account identity before acquiring the send claim.
    creds = gmail_sender.authorized_sender(content["from_address"])
    action = db.get_action(action_id)
    if not action or action.get("draft_text") != content["body"] or action.get("target_id") != content["invoice_id"]:
        raise ValueError("Action changed; preview again")
    if not db.claim_reminder(action):
        raise ValueError("Action was already claimed or changed; do not resend")

    message_id = make_msgid(domain="agentware.local")
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = content["from_address"], content["to_address"], content["subject"]
    message["Message-ID"] = message_id
    message.set_content(content["body"])
    row = {"message_id": message_id, "thread_id": f"action:{action_id}", "source": "outbound_gmail",
           "from_address": content["from_address"], "to_address": content["to_address"],
           "subject": content["subject"], "body_text": content["body"],
           "received_at": datetime.now(timezone.utc).isoformat(), "visible": False, "held_back": False,
           "labels": ["outbound", "submission_pending"]}
    if db.upsert_emails([row]) != 1:
        raise RuntimeError("Outbound intent was not confirmed; reconcile the claimed action")

    # A timeout or error can occur after Gmail accepts the message. Leave the
    # claim and pending record intact and require manual reconciliation.
    gmail_id = gmail_sender.send(creds, message)
    db.set_outbound_email_labels(message_id, ["outbound", "gmail_accepted", "gmail_id:" + gmail_id])
    db.update_action_status(action_id, "sent")

    try:
        with smtplib.SMTP("127.0.0.1", 1025, timeout=10) as smtp:
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        return {"status": "sent", "mailpit": "failed", "message_id": message_id}
    # Failure to annotate a successful capture must never cause a Gmail retry.
    try:
        db.set_outbound_email_labels(message_id, ["outbound", "gmail_accepted", "gmail_id:" + gmail_id, "captured_mailpit"])
    except Exception:
        return {"status": "sent", "mailpit": "captured_record_unconfirmed", "message_id": message_id}
    return {"status": "sent", "mailpit": "captured", "message_id": message_id}
