"""Process visible inbox emails using a bounded lease and atomic completion."""
from collections import Counter
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from pydantic import ValidationError

from app import db
from app.email_filter import build_context, filter_email
from app.email_pipeline.validation import validate


class AccountingLookupError(Exception):
    """An accounting lookup failed during validation."""


def error_category(stage, exc):
    """Return an allowlisted code without copying exception text or email content."""
    if isinstance(exc, AccountingLookupError):
        return "accounting_lookup_error"
    if stage == "extraction":
        if isinstance(exc, ValidationError):
            return "gemini_invalid_response"
        if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            return "gemini_timeout"
        if isinstance(exc, (ConnectionError, httpx.NetworkError)):
            return "gemini_connection_error"
        code = getattr(exc, "code", None)
        if type(code) is int:
            return {400: "gemini_bad_request", 401: "gemini_auth_error",
                    403: "gemini_permission_error", 404: "gemini_not_found",
                    429: "gemini_rate_limited"}.get(code, "gemini_server_error" if 500 <= code <= 599 else "gemini_api_error")
        return "gemini_error"
    return {"filter": "filter_error", "validation": "validation_error",
            "persistence": "database_save_error"}.get(stage, "processing_error")


def process_batch(extractor, as_of, limit=5, max_attempts=3, source=None):
    """Run at most limit eligible messages; errors are recorded without secrets."""
    context = build_context(db.get_customers(), db.get_all_purchase_order_numbers())
    counts = Counter()
    errors = Counter()

    def invoice_with_customer(number):
        try:
            invoice = db.get_invoice_by_number(number)
            if invoice and invoice.get("customer_id"):
                invoice["customer_identity"] = db.get_customer(invoice["customer_id"])
            return invoice
        except Exception as exc:
            raise AccountingLookupError from exc

    for email in db.get_unprocessed_emails():
        if source is not None and email.get("source") != source:
            continue
        if counts["claimed"] >= limit:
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
        stage = "filter"
        try:
            decision = filter_email(email, context)
            if not decision.passed_filter:
                status, classification, model, signals, extraction = "irrelevant", decision.reason, None, [], None
            else:
                stage = "extraction"
                result = extractor.extract(email)
                extraction = result.model_dump(mode="json")
                stage = "validation"
                signals, review = validate(email, result, invoice_with_customer)
                status = "review_required" if review else ("irrelevant" if result.classification == "irrelevant" else "processed")
                if review:
                    # Keep raw proposals for review, but publish no partial assumptions.
                    signals = []
                classification, model = result.classification, getattr(extractor, "model", None)
            stage = "persistence"
            if not db.finish_email(message_id, token, decision.passed_filter, classification, model, status, signals, extraction):
                counts["lease_lost"] += 1
                continue
            counts[status] += 1
            counts["signals"] += len(signals)
        except Exception as exc:
            category = error_category(stage, exc)
            errors[category] += 1
            counts["errors"] += 1
            try:
                if not db.fail_email(message_id, token, category, max_attempts):
                    counts["lease_lost"] += 1
            except Exception:
                # The lease will expire; don't expose exception text or credentials.
                counts["failure_recording_errors"] += 1
    output = dict(counts)
    if errors:
        output["error_categories"] = dict(errors)
    return output
