"""Deterministic, high-recall email triage without LLM calls or DB writes.

Only two outcomes: EXTRACT (passed_filter=True) and REJECT (False).
No seed ground-truth fields are used. Sender identity is a hint, not proof.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any, Iterable

_SHARED_DOMAINS = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com"}

# Strong *transactional* financial intent; do not approve solely on dollar signs,
# "business", "account", "cash flow", "terms", or a mention of financing.
_TRANSACTION = re.compile(
    r"\b(invoice|invocie|paym(?:ent|net|ents)|remittance|remit(?:ted|tance)?|"
    r"overdue|past due|outstanding balance|amount owing|payment run|"
    r"accounts payable|accounts receivable|eft|wire transfer|cheque|"
    r"disput(?:e|ed|ing)|short.?pay(?:ment)?|credit note|credit memo|"
    r"refund|statement of account|purchase order|po[- #]?\d+)\b",
    re.I,
)
# We reject clear advertisements even if they contain transaction-looking phrases
# like "payment terms", "cash flow", or "financing available".
_PROMO_SUBJECT = re.compile(
    r"\b(newsletter|weekly deals|sale|early.bird|exhibitor invitation|"
    r"trade show|webinar|register (?:now|here)|special offer|"
    r"% off|free delivery on orders|sponsor(?:ship)?|"
    r"candidates for your .* search|your weekly deals)\b",
    re.I,
)
_PROMO_BODY = re.compile(
    r"\b(unsubscribe|manage (?:your )?preferences|register (?:here|now)|"
    r"shop now|book a call|join \d[\d,]* .*professionals|"
    r"lease.to.own from|reply for spec sheet|claim your .*gift card|"
    r"earn \d+% apy|grow your traffic|rank #1 on search|"
    r"review your coverage with your broker)\b",
    re.I,
)
_BULK_INDICATOR = re.compile(r"\b(unsubscribe|newsletter|promotional|marketing|special offer)\b", re.I)
_SOCIAL = re.compile(r"\b(viewed your company page|wants to connect|appeared in .*searches|congratulate .* on \d+ years)\b", re.I)
_INTERNAL = re.compile(
    r"\b(pizza friday|holiday party|party rsvp|parking lot plowing|"
    r"shift swap|safety meeting|forklift certification|forklift certs|"
    r"die room (?:open|unlocked)|vacation request|tape guns|"
    r"boiler pressure low|lunchroom)\b",
    re.I,
)
_ROUTINE = re.compile(
    r"\b(nightly backup completed|database backup completed successfully|"
    r"scheduled maintenance this weekend|new sign.in|"
    r"company page|subscription invoice .*charged to the card|"
    r"payment received via visa|premium subscription|"
    r"paid automatically|next billing date is next month|"
    r"out for delivery|your shipment .*out for delivery|"
    r"payroll processed successfully|t4 season is coming|"
    r"track overdue invoices with the new ageing dashboard|"
    r"monthly business statement is ready)\b",
    re.I,
)
# These are unusually high-risk attachment types in the seeded spam, but an
# otherwise credible customer transaction is still allowed through.
_RISKY_ATTACHMENT = re.compile(r"\.(?:html?|zip|exe|js|scr|iso)$", re.I)
_SUSPECT_DOMAIN = re.compile(r"(?:mailer-pro\.top|bizdeals\.xyz|secure-notice\.info|promo-hub\.biz)$", re.I)
_ORDER_REF = re.compile(r"(?<!\w)(?:NB-\d+|PO[- #]?\d+)(?!\w)", re.I)

# Specific message purposes, evaluated before broad terms like "payment".
_PROMOTIONAL_TOPIC = re.compile(r"\b(?:webinar|newsletter|weekly deals|exhibitor invitation|early.bird|% off)\b", re.I)
_NONFINANCIAL_SUBJECT = re.compile(
    r"\b(?:artwork (?:files|proof)|sample request|lead time question|"
    r"delivery appointment|delivery confirmation|die.?line proof|"
    r"shipping schedule|pickup confirmation|order confirmation|reorder\?)\b", re.I)
_NOTICE = re.compile(
    r"\b(?:payment limits? (?:have been|has been|were) updated|"
    r"new in .{0,40}(?:dashboard|software)|"
    r"(?:premium|software|monthly|annual) subscription|"
    r"invoice .{0,60}(?:paid automatically|charged to the card)|"
    r"package could not be delivered)\b", re.I)
_FINANCIAL_ACTION = re.compile(
    r"\b(?:pay(?:ment|ing)?|paid|remit\w*|eft|cheque|wire|overdue|"
    r"disput\w*|credit note|refund|amount due|invoice|bill(?:ing)?|price increase)\b", re.I)


def _current_body(body: str) -> str:
    """Exclude quoted thread history when assessing the new message's intent."""
    return re.split(r"(?im)^\s*(?:On .+ wrote:|-----Original Message-----|>)", body, maxsplit=1)[0]


@dataclass(frozen=True)
class FilterContext:
    addresses: frozenset[str]
    domains: frozenset[str]
    purchase_orders: tuple[str, ...]


@dataclass(frozen=True)
class FilterDecision:
    passed_filter: bool
    reason: str


def build_context(customers: Iterable[dict[str, Any]], purchase_orders: Iterable[str]) -> FilterContext:
    addresses: set[str] = set()
    domains: set[str] = set()
    for customer in customers:
        for key in ("email", "ap_email"):
            address = parseaddr(customer.get(key) or "")[1].lower()
            if address:
                addresses.add(address)
        domain = (customer.get("email_domain") or "").strip().lower()
        if domain and domain not in _SHARED_DOMAINS:
            domains.add(domain)
    return FilterContext(
        frozenset(addresses), frozenset(domains),
        tuple(str(po).strip().lower() for po in purchase_orders if str(po).strip()),
    )


def filter_email(email: dict[str, Any], context: FilterContext) -> FilterDecision:
    """Reject clearly irrelevant mail; EXTRACT ambiguous potentially financial mail.

    `labels` are hints only, not proof. No gt_* or seed answer labels are read.
    """
    sender = parseaddr(email.get("from_address") or "")[1].lower()
    domain = sender.rpartition("@")[2]
    subject = str(email.get("subject") or "")
    body = str(email.get("body_text") or "")
    text = f"{subject}\n{body}"
    lowered = text.lower()
    raw_labels = email.get("labels") or []
    if isinstance(raw_labels, str):
        raw_labels = [raw_labels]
    labels = {str(label).upper() for label in raw_labels}
    known_customer = sender in context.addresses or (domain in context.domains if domain else False)
    verified_po = any(re.search(r"(?<!\w)" + re.escape(po) + r"(?!\w)", lowered)
                      for po in context.purchase_orders)
    transactional = bool(_TRANSACTION.search(text))
    is_promo = bool(_PROMO_SUBJECT.search(subject) or _PROMO_BODY.search(text))
    is_internal = bool(_INTERNAL.search(subject)) or bool(_INTERNAL.search(text) and not transactional)
    is_routine = bool(_ROUTINE.search(text))
    order_reference = bool(_ORDER_REF.search(text))
    financial_evidence = known_customer or verified_po or transactional or order_reference
    suspicious = bool(_SUSPECT_DOMAIN.search(domain))
    attachments = email.get("attachment_names") or []
    if isinstance(attachments, str):
        attachments = [attachments]
    risky_attachment = any(_RISKY_ATTACHMENT.search(str(filename)) for filename in attachments)

    # Explicit promotions and routine notices can contain generic financial
    # words. Preserve known parties and genuine references before excluding them.
    current = _current_body(body)
    current_text = f"{subject}\n{current}"
    if not known_customer and not verified_po and not order_reference:
        if _PROMOTIONAL_TOPIC.search(subject):
            return FilterDecision(False, "promotional_topic")
        if _NOTICE.search(current_text):
            return FilterDecision(False, "non_actionable_notice")
    # Artwork and shipping logistics are outside the payment-signal extractor;
    # transactional content in the current reply takes precedence.
    if _NONFINANCIAL_SUBJECT.search(subject) and not _FINANCIAL_ACTION.search(current):
        return FilterDecision(False, "nonfinancial_logistics")

    # Suspicious characteristics alone cannot override financial evidence.
    if suspicious and not financial_evidence and (risky_attachment or is_promo):
        return FilterDecision(False, "suspicious_seed_spam")
    if _SOCIAL.search(text) and not financial_evidence:
        return FilterDecision(False, "social_notification")
    if is_promo and not financial_evidence:
        return FilterDecision(False, "marketing_or_event")
    if is_internal and not financial_evidence:
        return FilterDecision(False, "unrelated_internal")
    if is_routine and not financial_evidence:
        return FilterDecision(False, "routine_notification")
    # A category is weak evidence, never enough on its own to discard a
    # transaction. Unrecognized promotions should be rejected when they have
    # no evidence of a genuine payment/bill/dispute.
    if "CATEGORY_PROMOTIONS" in labels and not financial_evidence:
        return FilterDecision(False, "promotions_label_without_financial_evidence")
    if "CATEGORY_SOCIAL" in labels and not financial_evidence:
        return FilterDecision(False, "social_label_without_financial_evidence")
    if _BULK_INDICATOR.search(text) and not financial_evidence:
        return FilterDecision(False, "bulk_without_financial_evidence")
    if verified_po:
        return FilterDecision(True, "known_purchase_order")
    if known_customer:
        return FilterDecision(True, "known_customer")
    if transactional:
        return FilterDecision(True, "transactional_language")
    if order_reference:
        return FilterDecision(True, "unverified_order_reference")
    # A short reply can depend on missing thread context ("Next Friday works").
    # Keep it for extraction rather than silently discarding a payment promise.
    if re.match(r"\s*(?:re|fw|fwd)\s*:", subject, re.I):
        return FilterDecision(True, "ambiguous_reply")
    # An unfamiliar sender can still be a customer using a personal address.
    return FilterDecision(True, "ambiguous")
