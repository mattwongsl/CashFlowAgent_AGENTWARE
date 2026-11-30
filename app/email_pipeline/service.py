"""Process visible inbox emails using a bounded lease and atomic completion."""
from collections import Counter
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from pydantic import ValidationError

import concurrent.futures

from app import control, db
from app.audit import audit, excerpt
from app.email_filter import build_context, filter_email
from app.email_pipeline.validation import save_observations, verified_mailpit_dispute
from app.llm import LLMError


class AccountingLookupError(Exception):
    """An accounting lookup failed during validation."""


def error_category(stage, exc):
    """Return an allowlisted code without copying exception text or email content."""
    if isinstance(exc, AccountingLookupError):
        return "accounting_lookup_error"
    if stage == "extraction":
        if isinstance(exc, ValidationError) or isinstance(exc, LLMError) and exc.kind == 'invalid_response':
            return "adaption_invalid_response"
        if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            return "adaption_timeout"
        if isinstance(exc, (ConnectionError, httpx.NetworkError)):
            return "adaption_connection_error"
        code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        if type(code) is int:
            return {400: "adaption_bad_request", 401: "adaption_auth_error",
                    403: "adaption_permission_error", 404: "adaption_not_found",
                    429: "adaption_rate_limited"}.get(code, "adaption_server_error" if 500 <= code <= 599 else "adaption_api_error")
        return "adaption_error"
    return {"filter": "filter_error", "validation": "validation_error",
            "persistence": "database_save_error"}.get(stage, "processing_error")


def _killed() -> bool:
    try:
        return control.is_killed()
    except Exception:                 # control table unreadable (e.g. offline tests): DB claims fail anyway
        return False


def _extract_with_kill_switch(extractor, email, poll=0.25):
    """Run the model call in a worker thread and poll the kill switch; on kill, abandon the call:
    its result is discarded and never acted on."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    fut = pool.submit(extractor.extract, email)
    try:
        while True:
            done, _ = concurrent.futures.wait([fut], timeout=poll)
            if done:
                return fut.result()          # re-raises the model's own errors (incl. its TimeoutError)
            if _killed():
                fut.cancel()
                raise control.Killed("kill switch pulled during the model call")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def process_batch(extractor, as_of, limit=5, max_attempts=3, source=None, only_ids=None, *, newest_first=False):
    """Run at most limit eligible messages; errors are recorded without secrets.

    Every step is written to the audit trail; the kill switch is checked before each email and while
    waiting on the model (a killed email is released for a later run, not finished)."""
    context = build_context(db.get_customers(), db.get_all_purchase_order_numbers())
    counts = Counter()
    errors = Counter()
    audit("pipeline.start", as_of=str(as_of), limit=limit, source=source, model=getattr(extractor, "model", None))

    def invoice_with_customer(number):
        try:
            invoice = db.get_invoice_by_number(number)
            if invoice and invoice.get("customer_id"):
                invoice["customer_identity"] = db.get_customer(invoice["customer_id"])
            return invoice
        except Exception as exc:
            raise AccountingLookupError from exc

    wanted = set(only_ids) if only_ids is not None else None
    emails = db.get_unprocessed_emails()
    if newest_first:
        # Restrict before sorting so unrelated sources and messages are unaffected.
        emails = [email for email in emails if (source is None or email.get('source') == source)
                  and (wanted is None or email['message_id'] in wanted)]
        def received_key(email):
            received = datetime.fromisoformat(email['received_at'].replace('Z', '+00:00'))
            if received.tzinfo is None:
                raise ValueError('Email received_at must include a timezone')
            # Seed receipt times are simulated; insertion ID reflects actual arrival.
            if source == 'seed':
                return email.get('id') or 0, received.timestamp()
            return received.timestamp(), email.get('id') or 0
        emails.sort(key=received_key, reverse=True)
    for email in emails:
        if source is not None and email.get("source") != source:
            continue
        if wanted is not None and email["message_id"] not in wanted:     # e.g. just the emails that arrived in a run
            continue
        if counts["claimed"] >= limit:
            break
        if _killed():
            counts["killed"] += 1
            audit("pipeline.killed", before=email["message_id"], reason="kill switch is on")
            break
        received = datetime.fromisoformat(email["received_at"].replace("Z", "+00:00"))
        if received.tzinfo is None:
            raise ValueError("Email received_at must include a timezone")
        if received.astimezone(ZoneInfo("America/Toronto")).date() > as_of:
            continue
        message_id = email["message_id"]
        token = str(uuid4())
        if not db.claim_email(message_id, token, max_attempts):
            continue
        counts["claimed"] += 1
        audit("email.claimed", message_id=message_id, sender_domain=(email.get("from_address") or "").rpartition("@")[2],
              subject=excerpt(email.get("subject"), 100))
        stage = "filter"
        try:
            decision = filter_email(email, context)
            audit("email.filtered", message_id=message_id, decision="extract" if decision.passed_filter else "reject",
                  reason=decision.reason)
            if not decision.passed_filter:
                status, classification, model, signals, extraction = "irrelevant", decision.reason, None, [], None
            else:
                stage = "validation"
                verified = verified_mailpit_dispute(email, invoice_with_customer)
                if verified:
                    result, signals = verified
                    model, usage = "verified-dispute", {}
                else:
                    stage = "extraction"
                    result = _extract_with_kill_switch(extractor, email)
                    model = getattr(extractor, "model", None)
                    usage = getattr(extractor, "last_usage", None) or {}
                    stage = "validation"
                    signals = save_observations(email, result, invoice_with_customer)
                extraction = result.model_dump(mode="json")
                audit("email.extracted", message_id=message_id, classification=result.classification,
                      proposals=[{"type": x.type, "invoice_number": x.invoice_number, "promised_date": x.promised_date,
                                  "amount": x.amount, "evidence": excerpt(x.evidence, 120)} for x in result.signals],
                      model=model, **usage)
                status = "irrelevant" if result.classification == "irrelevant" and not signals else "processed"
                classification = result.classification
            stage = "persistence"
            if not db.finish_email(message_id, token, decision.passed_filter, classification, model, status, signals, extraction):
                counts["lease_lost"] += 1
                audit("email.lease_lost", message_id=message_id)
                continue
            counts[status] += 1
            counts["signals"] += len(signals)
            audit("email.finished", message_id=message_id, status=status, classification=classification,
                  signals=[{"type": x["type"], "invoice_id": x["invoice_id"], "promised_date": x["promised_date"],
                            "disputed_amount": x["disputed_amount"]} for x in signals])
        except control.Killed:
            counts["killed"] += 1
            try:
                db.fail_email(message_id, token, "killed_by_operator", max_attempts + 1)   # released, not finished
            except Exception:
                pass
            audit("email.cancelled", message_id=message_id, stage=stage, reason="kill switch: model call abandoned, "
                  "result discarded, email released for a later run")
            break
        except Exception as exc:
            category = error_category(stage, exc)
            errors[category] += 1
            counts["errors"] += 1
            audit("email.failed", message_id=message_id, stage=stage, error=category)
            try:
                if not db.fail_email(message_id, token, category, max_attempts):
                    counts["lease_lost"] += 1
            except Exception:
                # The lease will expire; don't expose exception text or credentials.
                counts["failure_recording_errors"] += 1
    output = dict(counts)
    if errors:
        output["error_categories"] = dict(errors)
    audit("pipeline.end", counts=output)
    return output
