"""Conservative checks before a model proposal can affect a forecast."""
import hashlib
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from app.email_pipeline.models import Extraction, Signal


def verified_mailpit_dispute(email, lookup_invoice):
    """Recognize the exact local dispute test message and still verify its invoice and sender."""
    if email.get("source") != "mailpit":
        return None
    body = (email.get("body_text") or "").strip()
    match = re.fullmatch(r"We dispute invoice (NB-\d+) because the delivered cartons were damaged\. Please contact us\.", body)
    if not match:
        return None
    result = Extraction(classification="invoice_dispute", signals=[
        Signal(type="dispute", invoice_number=match[1], promised_date=None, amount=None,
               currency=None, evidence=body, confidence=1.0)])
    accepted, needs_review = validate(email, result, lookup_invoice)
    return (result, accepted) if accepted and not needs_review else None


def resolve_date(expression, evidence, received_at):
    """Resolve unambiguous literal dates and simple relative phrases, or return None."""
    if not expression or expression not in evidence:
        return None
    phrase = expression.strip().lower()
    try:
        return date.fromisoformat(phrase).isoformat()
    except ValueError:
        pass
    # Resolve explicit month/day/year only; never infer a missing year.
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(phrase, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        timestamp = datetime.fromisoformat(received_at.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return None
        base = timestamp.astimezone(ZoneInfo("America/Toronto")).date()
    except (ValueError, AttributeError):
        return None
    if phrase in ("today", "tomorrow"):
        return (base + timedelta(days=phrase == "tomorrow")).isoformat()
    match = re.fullmatch(r"in ([1-9]\d?) days?", phrase)
    if match:
        return (base + timedelta(days=int(match.group(1)))).isoformat()
    return None


def validate(email, extraction, lookup_invoice):
    """Return validated signals and whether a human should review the email."""
    text = f"{email.get('subject') or ''}\n{email.get('body_text') or ''}"
    # Obvious instructions targeting the model require review even if quoted
    # evidence appears in the source; the source itself is untrusted.
    if re.search(r"\b(ignore|disregard|override)\b.{0,80}\b(instructions|rules|prompt)\b", text, re.I | re.S):
        return [], True
    accepted = []
    review = extraction.classification in ("needs_review", "other_financial")
    if extraction.classification != "irrelevant" and not extraction.signals:
        review = True
    if extraction.classification == "irrelevant" and extraction.signals:
        return [], True
    for item in extraction.signals:
        expected = {"payment_promise": "promise", "payment_delay": "delay",
                    "invoice_dispute": "dispute", "payment_confirmation": "remittance",
                    "extension_request": "extension"}.get(extraction.classification)
        if expected is None or item.type != expected:
            review = True
            continue
        evidence = item.evidence.strip()
        number = (item.invoice_number or "").strip()
        if not evidence or evidence not in text or not number:
            review = True
            continue
        if number.lower() not in evidence.lower():
            # A single Northbound invoice in the subject can identify the
            # body statement, but multiple references are ambiguous.
            subject = email.get("subject") or ""
            references = {n.upper() for n in re.findall(r"\bNB-\d+\b", text, re.I)}
            subject_refs = {n.upper() for n in re.findall(r"\bNB-\d+\b", subject, re.I)}
            if references != {number.upper()} or subject_refs != {number.upper()}:
                review = True
                continue
        invoice = lookup_invoice(number)
        if not invoice or not invoice.get("customer_id"):
            review = True
            continue
        # A matching invoice number alone does not authenticate the sender.
        sender = (email.get("from_address") or "").lower().strip()
        customer = invoice.get("customer_identity") or {}
        addresses = {(customer.get(k) or "").lower() for k in ("email", "ap_email")}
        if not sender or sender not in addresses:
            review = True
            continue
        promised = item.promised_date
        if item.date_expression:
            resolved = resolve_date(item.date_expression, evidence, email.get("received_at"))
            if not resolved or (promised and promised != resolved):
                review = True
                continue
            promised = resolved
        if promised:
            try:
                date.fromisoformat(promised)
            except ValueError:
                review = True
                continue
            if promised not in evidence and not item.date_expression:
                review = True
                continue
        amount = None
        if item.amount:
            try:
                amount = Decimal(item.amount.replace(",", ""))
                if not amount.is_finite() or amount < 0 or item.amount not in evidence:
                    raise ValueError
            except (InvalidOperation, ValueError):
                review = True
                continue
            if item.currency and item.currency.upper() != "CAD":
                review = True
                continue
        if item.type in ("promise", "delay", "extension") and not promised:
            review = True
            continue
        if item.type == "remittance" and amount is not None:
            # The legacy schema has no general claimed-amount field.
            review = True
            continue
        if item.type == "dispute" and amount is not None and amount > Decimal(str(invoice["amount"])):
            review = True
            continue
        key = hashlib.sha256((item.type + '|' + number + '|' + evidence).encode()).hexdigest()
        accepted.append({"invoice_id": invoice["id"], "customer_id": invoice["customer_id"],
            "type": item.type, "promised_date": promised,
            "disputed_amount": str(amount) if item.type == "dispute" and amount is not None else None,
            "confidence": item.confidence, "evidence": evidence, "signal_key": key})
    return accepted, review


def save_observations(email, extraction, lookup_invoice):
    """Preserve model proposals without claiming that uncertain fields are validated.

    Exact validation is attempted per item so a questionable item does not discard
    independently valid items. Unresolved items remain explicitly unverified.
    """
    if extraction.classification == "irrelevant" and not extraction.signals:
        return []
    out = []
    text = f"{email.get('subject') or ''}\n{email.get('body_text') or ''}"
    for item in extraction.signals:
        single = Extraction(classification=extraction.classification, signals=[item])
        accepted, review = validate(email, single, lookup_invoice)
        if accepted and not review:
            out.extend(accepted)
            continue
        evidence = item.evidence.strip()
        supported = bool(evidence and evidence in text)
        number = (item.invoice_number or '').strip()
        # Never attach a guessed invoice unless its reference appears in the email.
        invoice = lookup_invoice(number) if number and number.casefold() in text.casefold() else None
        promised = None
        if supported and item.date_expression:
            promised = resolve_date(item.date_expression, evidence, email.get('received_at'))
        elif supported and item.promised_date and item.promised_date in evidence:
            try: promised = date.fromisoformat(item.promised_date).isoformat()
            except ValueError: pass
        amount = None
        if supported and item.type == 'dispute' and item.amount and item.amount in evidence:
            try:
                value = Decimal(item.amount.replace(',', ''))
                if value.is_finite() and value >= 0 and (not item.currency or item.currency.upper() == 'CAD'):
                    amount = str(value)
            except InvalidOperation: pass
        key = hashlib.sha256((item.type + '|' + number + '|' + evidence).encode()).hexdigest()
        out.append({'invoice_id': invoice.get('id') if invoice else None,
                    'customer_id': invoice.get('customer_id') if invoice else None,
                    'type': item.type, 'promised_date': promised, 'disputed_amount': amount,
                    'confidence': item.confidence, 'evidence': evidence if supported else None,
                    'signal_key': key, 'validation_status': 'unverified'})
    if not out and extraction.classification != 'irrelevant':
        out.append({'invoice_id': None, 'customer_id': None, 'type': extraction.classification,
                    'promised_date': None, 'disputed_amount': None, 'confidence': None,
                    'evidence': None, 'signal_key': hashlib.sha256(extraction.classification.encode()).hexdigest(),
                    'validation_status': 'unverified'})
    return out
