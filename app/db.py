"""Data-access layer: the ONLY application module that talks to the database.

Uses the Supabase client (PostgREST) with the service key. Every function returns plain
dicts / lists. Need a new query? Add a function here — never query Supabase elsewhere.

Dates are returned as ISO strings (as Supabase returns them); amounts as floats.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from postgrest.exceptions import APIError
from supabase import Client, create_client

Row = dict[str, Any]
PAGE = 1000          # PostgREST max rows per request

UNPAID_STATUSES = ["sent", "overdue", "disputed", "partially_paid"]
AGENT_TABLES = ["processed_emails", "payment_signals", "forecast_runs", "actions", "action_plans",
                "action_plan_decisions", "event_log"]

# Columns of `emails` the agent may see. gt_* columns are deliberately absent.
EMAIL_AGENT_COLUMNS = ("id, message_id, thread_id, source, from_name, from_address, to_address, cc, subject, "
                       "body_text, has_attachment, attachment_names, received_at, in_reply_to, labels")


@lru_cache(maxsize=1)
def client() -> Client:
    """Shared Supabase client built from SUPABASE_URL / SUPABASE_SERVICE_KEY."""
    load_dotenv()
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL / SUPABASE_SERVICE_KEY missing — fill in .env (see .env.example).")
    return create_client(url, key)


def _iso(value: date | datetime | str | None) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return value.isoformat()


def _all(query: Any) -> list[Row]:
    """Run a select query, following pagination until all rows are fetched."""
    rows: list[Row] = []
    start = 0
    while True:
        batch = query.range(start, start + PAGE - 1).execute().data or []
        rows.extend(batch)
        if len(batch) < PAGE:
            return rows
        start += PAGE


def _num(row: Row, *keys: str) -> Row:
    for k in keys:
        if row.get(k) is not None:
            row[k] = float(row[k])
    return row


# ----------------------------------------------------------------------------- customers

def get_customers() -> list[Row]:
    """All customers, ordered by id."""
    return [_num(r, "avg_days_late", "std_days_late") for r in
            _all(client().table("customers").select("*").order("id"))]


def get_customer(customer_id: int) -> Row | None:
    """One customer by id (or None)."""
    data = client().table("customers").select("*").eq("id", customer_id).limit(1).execute().data
    return _num(data[0], "avg_days_late", "std_days_late") if data else None


def get_customer_by_email(address: str) -> Row | None:
    """Match an email address to a customer: exact email / ap_email first, then the domain.

    Personal addresses (e.g. @gmail.com) will not match — the agent must use other evidence.
    """
    addr = (address or "").strip().lower()
    if not addr:
        return None
    exact = (client().table("customers").select("*")
             .or_(f'email.eq."{addr}",ap_email.eq."{addr}"').limit(1).execute().data)
    if exact:
        return _num(exact[0], "avg_days_late", "std_days_late")
    domain = addr.split("@")[-1]
    by_domain = client().table("customers").select("*").eq("email_domain", domain).limit(1).execute().data
    return _num(by_domain[0], "avg_days_late", "std_days_late") if by_domain else None


# ----------------------------------------------------------------------------- invoices

_INVOICE_SELECT = ("*, customers(name, payment_terms_days, payment_method, avg_days_late, std_days_late, "
                   "payment_profile, is_large_company), purchase_orders(po_number)")


def _flatten_invoice(r: Row) -> Row:
    cust = r.pop("customers", None) or {}
    po = r.pop("purchase_orders", None) or {}
    r["customer_name"] = cust.get("name")
    r["payment_terms_days"] = cust.get("payment_terms_days")
    r["payment_method"] = cust.get("payment_method")
    r["payment_profile"] = cust.get("payment_profile")
    r["is_large_company"] = cust.get("is_large_company")
    r["avg_days_late"] = float(cust["avg_days_late"]) if cust.get("avg_days_late") is not None else None
    r["std_days_late"] = float(cust["std_days_late"]) if cust.get("std_days_late") is not None else None
    r["po_number"] = po.get("po_number")
    _num(r, "subtotal", "hst", "amount", "amount_paid")
    r["amount_outstanding"] = round(r["amount"] - (r.get("amount_paid") or 0.0), 2)
    return r


def get_unpaid_invoices(include_drafts: bool = False) -> list[Row]:
    """Open invoices with customer terms, lateness stats, profile and amount outstanding.

    include_drafts=True also returns 'draft' invoices (the confirmed order book, not yet shipped).
    """
    statuses = UNPAID_STATUSES + (["draft"] if include_drafts else [])
    q = client().table("invoices").select(_INVOICE_SELECT).in_("status", statuses).order("due_date")
    return [_flatten_invoice(r) for r in _all(q)]

def get_unpaid_invoices_as_of(as_of: date | str) -> list[Row]:
    """Return issued invoices with money still owed at the end of the given day.

    Draft invoices (the future order book) are never receivables, so they are excluded.
    Each row carries customer_name, payment_terms_days and `status` as of that day:
    'partially_paid' if a short payment had landed by then, 'disputed' if the invoice is
    disputed (the seed doesn't record when a dispute started), otherwise 'overdue' / 'sent'
    by due date. Lateness is deliberately NOT included: use get_snapshot()["customer_stats"].
    """
    cutoff = _iso(as_of)
    query = (
        client().table("invoices")
        .select("id, invoice_number, customer_id, issued_date, due_date, amount, paid_date, amount_paid, "
                "status, import_opening_paid, customers(name, payment_terms_days)")
        .lte("issued_date", cutoff)
        .neq("status", "draft")
        .order("id")
    )

    rows = _all(query)
    imported = {}
    if any(row.get("import_opening_paid") is not None for row in rows):
        imported = {row["invoice_id"]: row for row in _all(client().rpc(
            "imported_invoice_payments_as_of", {"p_as_of": cutoff}))}
    unpaid = []
    for invoice in rows:
        invoice.pop("import_opening_paid", None)
        if payment := imported.get(invoice["id"]):
            invoice.update(amount_paid=payment["amount_paid"], paid_date=payment["paid_date"])
        _num(invoice, "amount", "amount_paid")
        customer = invoice.pop("customers", None) or {}
        invoice["customer_name"] = customer.get("name")
        invoice["payment_terms_days"] = customer.get("payment_terms_days")
        stored_status = invoice["status"]
        paid_date = invoice["paid_date"]
        paid_by_then = paid_date is not None and paid_date <= cutoff
        if not paid_by_then:
            invoice["paid_date"] = None
            invoice["amount_paid"] = 0.0

        remaining = round(invoice["amount"] - invoice["amount_paid"], 2)
        if remaining > 0:
            if stored_status == "disputed":
                invoice["status"] = "disputed"
            elif paid_by_then:
                invoice["status"] = "partially_paid"
            else:
                invoice["status"] = "overdue" if invoice["due_date"] < cutoff else "sent"
            invoice["amount_outstanding"] = remaining
            unpaid.append(invoice)

    return unpaid

def get_invoice(invoice_id: int) -> Row | None:
    data = client().table("invoices").select(_INVOICE_SELECT).eq("id", invoice_id).limit(1).execute().data
    return _flatten_invoice(data[0]) if data else None


def get_invoice_by_number(invoice_number: str) -> Row | None:
    data = (client().table("invoices").select(_INVOICE_SELECT)
            .eq("invoice_number", invoice_number.strip().upper()).limit(1).execute().data)
    return _flatten_invoice(data[0]) if data else None


def get_invoices_by_po(po_number: str) -> list[Row]:
    """Invoices for a customer PO number (exact match)."""
    pos = client().table("purchase_orders").select("id").eq("po_number", po_number.strip()).execute().data or []
    if not pos:
        return []
    q = client().table("invoices").select(_INVOICE_SELECT).in_("purchase_order_id", [p["id"] for p in pos])
    return [_flatten_invoice(r) for r in _all(q)]


def get_invoice_lines(invoice_id: int) -> list[Row]:
    rows = client().table("invoice_lines").select("*, products(sku, name, category)").eq("invoice_id", invoice_id) \
        .order("id").execute().data or []
    for r in rows:
        prod = r.pop("products", None) or {}
        r["sku"], r["product_name"], r["product_category"] = prod.get("sku"), prod.get("name"), prod.get("category")
        _num(r, "unit_price", "line_total")
    return rows


def get_paid_invoice_history(customer_id: int | None = None, *, as_of: date | str | None = None) -> list[Row]:
    """Fully paid invoices (status 'paid') with days_late = paid_date - due_date."""
    q = client().table("invoices").select(_INVOICE_SELECT).eq("status", "paid").order("paid_date")
    if as_of is not None:
        q = q.lte("paid_date", _iso(as_of))
    if customer_id is not None:
        q = q.eq("customer_id", customer_id)
    rows = [_flatten_invoice(r) for r in _all(q)]
    for r in rows:
        r["days_late"] = (date.fromisoformat(r["paid_date"]) - date.fromisoformat(r["due_date"])).days
    return rows


def get_all_purchase_order_numbers() -> list[str]:
    """Every customer PO number (used by the free email filter)."""
    return [r["po_number"] for r in _all(client().table("purchase_orders").select("po_number")) if r["po_number"]]


# ----------------------------------------------------------------------------- bills / bank / credit

def get_bill_payment_schedule(as_of: date | str) -> dict[int, list[Row]]:
    """Amounts remaining on confirmed installments at the business cutoff."""
    try:
        rows = _all(client().rpc("bill_payment_schedule_as_of", {"p_as_of": _iso(as_of)}))
    except APIError as exc:
        if exc.code not in ("PGRST202", "42883"):
            raise
        return {}  # Legacy database before the schedule migration.
    schedules: dict[int, list[Row]] = {}
    for row in rows:
        _num(row, "amount", "remaining_amount")
        remaining = row["remaining_amount"]
        row["status"] = "settled" if remaining == 0 else "partially_paid" if remaining < row["amount"] else "unpaid"
        schedules.setdefault(row["bill_id"], []).append(row)
    return schedules


def _unpaid_bill_filter(query, cutoff: str, schedules: dict[int, list[Row]], *, historical: bool = True):
    clauses = ["paid_date.is.null"]
    if historical:
        clauses.append(f"paid_date.gt.{cutoff}")
    if schedules:
        clauses.append(f"id.in.({','.join(map(str, schedules))})")
    return query.or_(",".join(clauses))


def _expand_bill_payments(rows: list[Row], schedules: dict[int, list[Row]], until: str | None,
                          *, planned_cutoff: bool) -> list[Row]:
    result = []
    for bill in rows:
        if bill["id"] not in schedules:
            pay = (bill.get("scheduled_pay_date") or bill["due_date"]) if planned_cutoff else bill["due_date"]
            if until is None or pay <= until:
                result.append(bill)
            continue
        for installment in schedules[bill["id"]]:
            amount, pay_on = installment["remaining_amount"], installment["pay_on"]
            if amount > 0 and (until is None or pay_on <= until):
                result.append(dict(bill, amount=amount, installment_id=installment["installment_id"],
                                   original_due_date=bill["due_date"], scheduled_pay_date=pay_on,
                                   due_date=pay_on, is_movable=False, is_recurring=False, paid_date=None))
    result.sort(key=lambda r: (r.get("scheduled_pay_date") or r["due_date"], r["id"], r.get("installment_id", 0)))
    return result


def get_upcoming_bills(until_date: date | str | None = None, *, as_of: date | str | None = None) -> list[Row]:
    """Unpaid bills ordered by planned pay date (incl. is_movable, scheduled_pay_date, due_date, supplier).

    Without `as_of` (original behaviour): every bill unpaid right now, filtered by due_date <= until_date.

    With `as_of`: what the business knows it will have to pay, seen from the end of that day.
      * unpaid as of that day (paid_date empty or later than as_of);
      * received by then (bill_date <= as_of) OR recurring (payroll, CRA, rent, loan, HST,
        utilities: known commitments even though their bill is dated in the future).
        Non-recurring supplier bills dated after as_of are excluded: that would be future knowledge;
      * planned pay date (scheduled_pay_date, else due_date) <= until_date, if given.
        Overdue bills with a pay date before as_of are kept: they are still owed.
    """
    cutoff = _iso(as_of) or datetime.now(ZoneInfo("America/Toronto")).date().isoformat()
    until = _iso(until_date)
    schedules = get_bill_payment_schedule(cutoff)
    if as_of is None:
        q = client().table("bills").select("*, suppliers(name, email, category)").order("scheduled_pay_date")
        q = _unpaid_bill_filter(q, cutoff, schedules, historical=False)
        rows = _all(q)
        for r in rows:
            sup = r.pop("suppliers", None) or {}
            r["supplier_name"], r["supplier_email"] = sup.get("name"), sup.get("email")
            _num(r, "amount")
        return _expand_bill_payments(rows, schedules, until, planned_cutoff=False)

    q = (client().table("bills")
         .select("id, supplier_id, category, amount, bill_date, due_date, scheduled_pay_date, is_movable, "
                 "is_recurring, description, reference, paid_date, suppliers(name,email)")
         .or_(f"bill_date.lte.{cutoff},is_recurring.is.true")
         .order("id"))
    q = _unpaid_bill_filter(q, cutoff, schedules)
    rows = []
    previous_dates = {}
    if cutoff < datetime.now(ZoneInfo("America/Toronto")).date().isoformat():
        try:
            changes = _all(client().rpc("bill_dates_before_later_changes", {"p_as_of": cutoff}))
            previous_dates = {change["bill_id"]: change["scheduled_on"] for change in changes}
        except APIError as exc:
            if exc.code not in ("PGRST202", "42883"):
                raise
    for r in _all(q):
        supplier = r.pop("suppliers", None) or {}
        r["supplier_name"], r["supplier_email"] = supplier.get("name"), supplier.get("email")
        if r["id"] in previous_dates:
            r["scheduled_pay_date"] = previous_dates[r["id"]]
        r.pop("paid_date")        # unpaid as of as_of by construction; a later paid_date is future knowledge
        rows.append(_num(r, "amount"))
    return _expand_bill_payments(rows, schedules, until, planned_cutoff=True)


def get_order_book(as_of: date | str | None = None) -> list[Row]:
    """Draft invoices: confirmed orders not shipped yet (planned issued_date and due_date).

    With `as_of`, only drafts planned to be issued after that day (earlier ones would
    already be real invoices by then).
    """
    q = (client().table("invoices")
         .select("id, invoice_number, customer_id, issued_date, due_date, subtotal, hst, amount, "
                 "customers(name, payment_terms_days)")
         .eq("status", "draft").order("issued_date").order("id"))
    if as_of is not None:
        q = q.gt("issued_date", _iso(as_of))
    rows = []
    for r in _all(q):
        cust = r.pop("customers", None) or {}
        r["customer_name"], r["payment_terms_days"] = cust.get("name"), cust.get("payment_terms_days")
        rows.append(_num(r, "subtotal", "hst", "amount"))
    return rows

def get_unpaid_bills_as_of(as_of: date | str) -> list[Row]:
    """Return bills already received and still unpaid at the end of the given day."""
    cutoff = _iso(as_of)
    schedules = get_bill_payment_schedule(cutoff)
    query = (
        client().table("bills")
        .select("id, supplier_id, category, amount, bill_date, due_date, scheduled_pay_date, is_movable")
        .lte("bill_date", cutoff)
        .order("due_date")
        .order("id")
    )
    rows = []
    for row in _all(_unpaid_bill_filter(query, cutoff, schedules)):
        if row["id"] in schedules:
            outstanding = round(sum(item["remaining_amount"] for item in schedules[row["id"]]), 2)
            if outstanding <= 0:
                continue
            row["amount"] = outstanding
        rows.append(_num(row, "amount"))
    return rows


def confirm_bill_payment_schedule(bill_id: int, confirmation_ref: str, installments: list[Row], *,
                                  fee: float = 0, plan_id: str | None = None) -> int:
    """Record a confirmed agreement. A fee requires the exact client-approved plan."""
    return client().rpc("confirm_bill_payment_schedule", {"p_bill_id": bill_id, "p_confirmation_ref": confirmation_ref,
                         "p_installments": installments, "p_fee": fee, "p_plan_id": plan_id}).execute().data


def allocate_bill_payment(installment_id: int, transaction_id: int, amount: float) -> Row:
    data = client().rpc("allocate_bill_payment", {"p_installment_id": installment_id,
                        "p_transaction_id": transaction_id, "p_amount": amount}).execute().data
    return data[0] if isinstance(data, list) else data

def get_current_balance(as_of: date | str | None = None) -> Row | None:
    """Return the latest bank balance on or before the requested date."""
    query = client().table("bank_balance").select("date, balance")

    if as_of is not None:
        query = query.lte("date", _iso(as_of))

    rows = query.order("date", desc=True).limit(1).execute().data
    return _num(rows[0], "balance") if rows else None


def get_bank_balance_history(
    days: int = 90,
    as_of: date | str | None = None,
) -> list[Row]:
    """Return daily balances from the requested number of days ago through as_of."""
    end = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if end is None:
        end = date.today()
    start = end - timedelta(days=days)

    query = (
        client().table("bank_balance").select("date, balance")
        .gte("date", start.isoformat())
        .lte("date", end.isoformat())
        .order("date")
    )
    return [_num(row, "balance") for row in _all(query)]


def get_bank_transactions(
    since: date | str | None = None,
    as_of: date | str | None = None,
) -> list[Row]:
    """Return bank transactions within the requested date range, inclusive."""
    query = client().table("bank_transactions").select("*").order("date")

    if since is not None:
        query = query.gte("date", _iso(since))
    if as_of is not None:
        query = query.lte("date", _iso(as_of))

    return [_num(row, "amount") for row in _all(query)]


def import_bank_statement(source: str, as_of: date, balance: str, rows: list[Row]) -> Row:
    return client().rpc("import_bank_statement", {"p_source": source, "p_as_of": _iso(as_of),
                        "p_balance": balance, "p_rows": rows}).execute().data


def get_cash_followups(as_of: date) -> list[Row]:
    return [_num(row, "outstanding") for row in _all(client().rpc("cash_followups", {"p_as_of": _iso(as_of)}))]


def queue_cash_monitoring(daily: bool = False) -> int:
    return int(client().rpc("queue_cash_monitoring", {"p_daily": daily}).execute().data)


def get_credit_facilities() -> list[Row]:
    return [_num(r, "limit_amount", "annual_rate", "fee_pct") for r in
            _all(client().table("credit_facilities").select("*").order("id"))]


# ----------------------------------------------------------------------------- inbox

def claim_email(message_id: str, token: str, max_attempts: int = 3) -> bool:
    """Lease an eligible inbox email for one worker."""
    return bool(client().rpc("claim_email", {"p_message_id": message_id, "p_token": token,
                                            "p_max_attempts": max_attempts}).execute().data)


def fail_email(message_id: str, token: str, error: str, max_attempts: int = 3) -> bool:
    """Record a sanitized error and leave retryable failures eligible."""
    return bool(client().rpc("fail_email", {"p_message_id": message_id, "p_token": token,
        "p_error": error, "p_max_attempts": max_attempts}).execute().data)


def finish_email(message_id: str, token: str, passed: bool, classification: str,
                 model: str | None, status: str, signals: list[Row], extraction: Row | None) -> bool:
    """Atomically commit validated signals and a terminal email outcome."""
    return bool(client().rpc("finish_email", {"p_message_id": message_id, "p_token": token,
        "p_passed": passed, "p_classification": classification, "p_model": model,
        "p_status": status, "p_signals": signals, "p_extraction": extraction}).execute().data)


def get_unprocessed_emails(limit: int | None = None, *, as_of: date | str | None = None) -> list[Row]:
    """Visible emails with no processed_emails row, oldest first.

    Two independent gates, and an email must pass BOTH:
      1. visible = true. Held-back story emails stay hidden until scripts/drip_email.py
         releases them (the agent_inbox view filters this).
      2. as_of (optional): received on or before the end of that Toronto business day.
    So a dripped email whose received_at is after `as_of` is still hidden, and a hidden email
    is never returned however late `as_of` is.

    IMPORTANT: the `emails` table also holds ground-truth columns (gt_category, gt_invoice_id,
    gt_promised_date, gt_disputed_amount, gt_story). They exist ONLY to score the agent's accuracy
    and must NEVER be passed to the agent or the LLM. This function reads the `agent_inbox` view,
    which has no gt_* columns, and still selects an explicit non-ground-truth column list.
    """
    q = client().table("agent_inbox").select(EMAIL_AGENT_COLUMNS).order("received_at").order("id")
    if as_of is not None:
        day = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
        next_day = day + timedelta(days=1)
        cutoff = datetime.combine(next_day, datetime.min.time(), tzinfo=ZoneInfo("America/Toronto"))
        q = q.lt("received_at", cutoff.isoformat())
    if limit is not None:
        return q.limit(limit).execute().data or []
    return _all(q)


def mark_email_processed(message_id: str, passed_filter: bool, classification: str | None = None,
                         model_used: str | None = None, tokens_in: int | None = None,
                         tokens_out: int | None = None) -> None:
    """Record that the pipeline handled an email (idempotent on message_id)."""
    client().table("processed_emails").upsert({
        "message_id": message_id, "passed_filter": passed_filter, "classification": classification,
        "model_used": model_used, "tokens_in": tokens_in, "tokens_out": tokens_out,
        "status": "processed" if passed_filter else "irrelevant",
        "processed_at": datetime.now(timezone.utc).isoformat()}, on_conflict="message_id").execute()


def upsert_emails(emails: list[Row]) -> int:
    """Insert emails, skipping any message_id that already exists. Returns the number inserted.

    Used by every EmailSource; safe to call repeatedly. Existing rows are never overwritten
    (so the seed's held-back flags and ground truth survive re-syncs).
    """
    if not emails:
        return 0
    inserted = 0
    for i in range(0, len(emails), 200):
        batch = [{k: _iso(v) if isinstance(v, (date, datetime)) else v for k, v in e.items()}
                 for e in emails[i:i + 200]]
        res = client().table("emails").upsert(batch, on_conflict="message_id", ignore_duplicates=True).execute()
        inserted += len(res.data or [])
    return inserted


def release_next_held_email() -> Row | None:
    """Make the oldest held-back story email visible and return it (agent-safe columns only)."""
    data = (client().table("emails").select(EMAIL_AGENT_COLUMNS).eq("held_back", True).eq("visible", False)
            .order("received_at").limit(1).execute().data)
    if not data:
        return None
    client().table("emails").update({"visible": True}).eq("id", data[0]["id"]).execute()
    return data[0]


def get_sync_cursor(source: str) -> str | None:
    data = client().table("sync_state").select("cursor").eq("source", source).limit(1).execute().data
    return data[0]["cursor"] if data else None


def set_sync_cursor(source: str, cursor: str | None) -> None:
    client().table("sync_state").upsert({"source": source, "cursor": cursor,
                                         "updated_at": datetime.now(timezone.utc).isoformat()},
                                        on_conflict="source").execute()


# ----------------------------------------------------------------------------- agent memory

def add_payment_signal(invoice_id: int, type: str, source_email_id: str | None = None,
                       promised_date: date | str | None = None, disputed_amount: float | None = None,
                       confidence: float | None = None) -> Row:
    """Store a promise / dispute / remittance the pipeline extracted from an email."""
    row = {"invoice_id": invoice_id, "type": type, "source_email_id": source_email_id,
           "promised_date": _iso(promised_date), "disputed_amount": disputed_amount, "confidence": confidence}
    return client().table("payment_signals").insert(row).execute().data[0]


def get_signals_for_invoice(invoice_id: int) -> list[Row]:
    return client().table("payment_signals").select("*").eq("invoice_id", invoice_id).order("created_at") \
        .execute().data or []


def save_forecast_run(trigger: str, n_simulations: int, shortfall_probability: float, worst_week: int | None,
                      weekly_summary: list[Row], details: Row | None = None) -> int:
    """Store a forecast run; returns its id. `details` (optional, jsonb): daily rows, gaps, headline."""
    row = {"trigger": trigger, "n_simulations": n_simulations, "shortfall_probability": shortfall_probability,
           "worst_week": worst_week, "weekly_summary": weekly_summary}
    if details is not None:
        row["details"] = details
    return client().table("forecast_runs").insert(row).execute().data[0]["id"]


def get_dashboard_forecasts(as_of: date) -> list[Row]:
    columns = "id,run_at,trigger,n_simulations,shortfall_probability,worst_week,weekly_summary,as_of:details->>as_of"
    query = client().table("forecast_runs").select(columns)
    rows = _all(query.eq("details->>as_of", as_of.isoformat()).order("run_at", desc=True).order("id", desc=True))
    if rows:
        return rows
    end = datetime.combine(as_of + timedelta(days=1), datetime.min.time(), ZoneInfo("America/Toronto"))
    return _all(client().table("forecast_runs").select(columns).is_("details->>as_of", "null")
                .lt("run_at", end.isoformat()).order("run_at", desc=True).order("id", desc=True))


def save_action(forecast_run_id: int | None, type: str, target_type: str, target_id: int, status: str,
                cost: float | None = None, risk_removed: float | None = None, draft_text: str | None = None) -> int:
    """Store a proposed/executed action; returns its id."""
    row = {"forecast_run_id": forecast_run_id, "type": type, "target_type": target_type, "target_id": target_id,
           "cost": cost, "risk_removed": risk_removed, "status": status, "draft_text": draft_text}
    return client().table("actions").insert(row).execute().data[0]["id"]


def update_action_status(action_id: int, status: str) -> None:
    client().table("actions").update({"status": status}).eq("id", action_id).execute()


def get_recent_actions(days: int = 7) -> list[Row]:
    """Actions created in the last `days` days (guardrail limits: reminders per invoice, discount budget)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return [_num(r, "cost") for r in _all(client().table("actions")
            .select("id, type, target_type, target_id, cost, status, created_at").gte("created_at", since).order("id"))]


def get_action(action_id: int) -> Row | None:
    rows = client().table("actions").select("*").eq("id", action_id).limit(1).execute().data
    return rows[0] if rows else None


def approved_plan_email_actions(limit: int = 25, after_id: int = 0) -> list[Row]:
    return (client().table('actions').select('*').eq('status', 'approved')
            .not_.is_('plan_id', 'null').in_('type', ['reminder', 'discount_offer'])
            .gt('id', after_id).order('id').limit(limit).execute().data or [])


def claim_plan_email(action_id: int, details: Row, invoice: Row, recipient: str, sender: str,
                     subject: str, body: str, message_id: str, *, transport: str = 'gmail') -> bool:
    return bool(client().rpc('claim_plan_email', {'p_action_id': action_id, 'p_details': details,
        'p_invoice': invoice, 'p_recipient': recipient, 'p_sender': sender, 'p_subject': subject,
        'p_body': body, 'p_message_id': message_id, 'p_transport': transport}).execute().data)


def complete_plan_email(action_id: int, message_id: str, gmail_id: str | None) -> bool:
    return bool(client().rpc('complete_plan_email', {'p_action_id': action_id,
        'p_message_id': message_id, 'p_gmail_id': gmail_id}).execute().data)


def claim_email_forecast(token: str, *, mailpit_workflow: bool = False) -> Row | None:
    params = {"p_token": token}
    if mailpit_workflow:
        params["p_mailpit_workflow"] = True
    rows = client().rpc("claim_email_forecast", params).execute().data or []
    return rows[0] if rows else None


def claim_seed_forecast(token: str) -> Row | None:
    params = {'p_token': token}
    if os.getenv('DEMO_AUTO_ACCEPT_OVERDRAFT') == '1':
        params['p_demo_overdraft'] = True
    rows = client().rpc('claim_seed_forecast', params).execute().data or []
    return rows[0] if rows else None


def queue_manual_forecast(event_id: str, business_date: date) -> None:
    client().table('seed_forecast_queue').insert({'event_id': event_id, 'trigger': 'manual',
        'business_date': business_date.isoformat()}).execute()


def finish_email_forecast(message_id: str, token: str, success: bool) -> bool:
    return finish_forecast_job('email', message_id, token, success)


def finish_forecast_job(kind: str, job_id: str, token: str, success: bool) -> bool:
    return bool(client().rpc('finish_forecast_job', {'p_kind': kind, 'p_id': job_id,
                       'p_token': token, 'p_success': success}).execute().data)


def claim_reminder(action: Row) -> bool:
    """Atomically claim the exact draft reviewed by the operator, once only."""
    q = (client().table("actions").update({"status": "sending"})
         .eq("id", action["id"]).eq("status", "awaiting_approval")
         .eq("type", "reminder").eq("target_type", "invoice")
         .eq("target_id", action["target_id"]).eq("draft_text", action["draft_text"])
         .is_("plan_id", "null"))
    return bool(q.execute().data)


def set_outbound_email_labels(message_id: str, labels: list[str]) -> None:
    client().table("emails").update({"labels": labels}).eq("message_id", message_id).execute()


def record_draft_snapshot(action_id: int, fingerprint: str) -> None:
    log_event("outbound_draft_snapshot", {"action_id": action_id, "fingerprint": fingerprint})


def has_draft_snapshot(action_id: int, fingerprint: str) -> bool:
    rows = (client().table("event_log").select("id").eq("step", "outbound_draft_snapshot")
            .contains("details", {"action_id": action_id, "fingerprint": fingerprint})
            .limit(1).execute().data)
    return bool(rows)


def save_generated_draft(action: Row, body: str) -> bool:
    """Only fill an untouched proposed action; never overwrite a reviewed draft."""
    rows = (client().table("actions").update({"draft_text": body, "status": "awaiting_approval"})
            .eq("id", action["id"]).eq("status", "proposed").eq("type", "reminder")
            .eq("target_type", "invoice").eq("target_id", action["target_id"])
            .is_("draft_text", "null").execute().data)
    return bool(rows)


def log_event(step: str, details: dict[str, Any]) -> None:
    client().table("event_log").insert({"step": step, "details": details}).execute()


def get_agent_control(key: str) -> Row:
    """Operator control value (e.g. 'kill_switch'); {} when unset."""
    rows = client().table("agent_control").select("value").eq("key", key).limit(1).execute().data
    return (rows[0]["value"] or {}) if rows else {}


def set_agent_control(key: str, value: Row) -> None:
    client().table("agent_control").upsert({"key": key, "value": value,
                                            "updated_at": datetime.now(timezone.utc).isoformat()},
                                           on_conflict="key").execute()


def get_events(after_id: int = 0, limit: int = 200) -> list[Row]:
    """event_log rows with id > after_id, oldest first (live monitor / audit replay)."""
    return (client().table("event_log").select("*").gt("id", after_id).order("id").limit(limit).execute().data or [])


def get_cash_risk_case(case_key: str) -> Row | None:
    rows = (client().table("event_log").select("details").eq("step", "cash_risk_analyst")
            .eq("details->>case_key", case_key).limit(1).execute().data)
    return rows[0]["details"] if rows else None


def get_latest_cash_risk_case(as_of: date) -> Row | None:
    rows = (client().table("event_log").select("details").eq("step", "cash_risk_analyst")
            .eq("details->baseline->>as_of", as_of.isoformat()).order("id", desc=True).limit(1).execute().data)
    return rows[0]["details"] if rows else None


def get_recent_cash_risk_cases(as_of: date, limit: int = 10) -> list[Row]:
    rows = (client().table('event_log').select('id,ts,details').eq('step', 'cash_risk_analyst')
            .eq('details->baseline->>as_of', as_of.isoformat()).order('id', desc=True).limit(limit).execute().data or [])
    return [{'id': row['id'], 'recorded_at': row['ts'], 'report': row['details']} for row in rows]


def save_cash_risk_case(report: Row) -> Row:
    """Atomically save one forecast, trace and optional recommendation bundle."""
    return client().rpc("save_cash_risk_case", {"p_report": report}).execute().data


def decide_action_plan(plan_id: str, decision: str, client_actor: str, terms: list[Row]) -> Row:
    """Record a decision from an authenticated client against the exact terms they reviewed."""
    data = client().rpc("decide_action_plan", {"p_plan_id": plan_id, "p_decision": decision,
                        "p_client_actor": client_actor, "p_terms": terms}).execute().data
    return data[0] if isinstance(data, list) else data


def approve_demo_overdraft_plan(plan_id: str, client_actor: str, terms: list[Row]) -> Row:
    data = client().rpc('approve_demo_overdraft_plan', {'p_plan_id': plan_id,
                        'p_client_actor': client_actor, 'p_terms': terms}).execute().data
    return data[0] if isinstance(data, list) else data


def demo_overdraft_as_of(day: date) -> Row:
    if os.getenv('DEMO_AUTO_ACCEPT_OVERDRAFT') != '1':
        return {}
    cutoff = datetime.combine(day + timedelta(days=1), datetime.min.time(), ZoneInfo('America/Toronto'))
    rows = (client().table('event_log').select('details').eq('step', 'demo.overdraft_activated')
            .lt('ts', cutoff.isoformat()).order('id', desc=True).limit(1).execute().data or [])
    return rows[0]['details'] if rows else {}


def get_action_plan(plan_id: str) -> Row | None:
    rows = (client().table("action_plans").select("*,action_plan_decisions(*),actions(*)")
            .eq("id", plan_id).limit(1).execute().data)
    return rows[0] if rows else None


def get_bill_action_plan_id(event_id: str | None) -> str | None:
    prefix, _, action_id = (event_id or '').partition(':')
    if prefix != 'bill-action' or not action_id.isdecimal():
        return None
    return (get_action(int(action_id)) or {}).get('plan_id')


def apply_bill_due_date_move(action_id: int) -> Row:
    """Apply a verified action once, using its recorded dates and bundle decision."""
    data = client().rpc("apply_bill_due_date_move", {"p_action_id": action_id}).execute().data
    return data[0] if isinstance(data, list) else data


def apply_approved_bill_action(action_id: int, confirmation: str | None) -> Row:
    return client().rpc("apply_approved_bill_action",
                        {"p_action_id": action_id, "p_confirmation": confirmation}).execute().data


def get_payment_review_emails(as_of: date | str) -> list[Row]:
    """Unresolved classifications and candidate references visible by the business cutoff."""
    day = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), ZoneInfo("America/Toronto")).isoformat()
    rows = _all(client().table("processed_emails")
                .select("message_id,classification,extraction_result,email:emails!inner(subject,received_at)")
                .eq("status", "review_required").eq("email.visible", True)
                .lt("processed_at", end).lt("email.received_at", end).order("processed_at").order("message_id"))
    return [{"message_id": row["message_id"], "classification": row["classification"], **row["email"],
             "candidates": [{k: signal.get(k) for k in ("invoice_number", "type", "evidence")}
                            for signal in (row["extraction_result"] or {}).get("signals", [])]} for row in rows]


# ----------------------------------------------------------------------------- forecast inputs (read-only)

ACCEPTED_SIGNAL_STATUSES = ("validated", "unverified")


def get_payment_signals(as_of: date | str | None = None, *,
                        statuses: tuple[str, ...] = ACCEPTED_SIGNAL_STATUSES) -> list[Row]:
    """Accepted payment signals (promise / delay / extension / dispute / remittance), oldest first.

    Only rows whose validation_status is in `statuses` (default: validated and unverified;
    legacy records are excluded). Unverified model proposals may affect forecasts. With `as_of`, only signals created
    by the end of that Toronto day. Each row gets invoice_number and an `amount` key (None while
    the table has no amount column), so callers don't break when that column is added.
    """
    q = (client().table("payment_signals")
         .select("*, invoices(invoice_number)")
         .in_("validation_status", list(statuses))
         .order("created_at").order("id"))
    if as_of is not None:
        day = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
        end = datetime.combine(day + timedelta(days=1), datetime.min.time(), ZoneInfo("America/Toronto"))
        q = q.lt("created_at", end.isoformat())
    rows = []
    for r in _all(q):
        r["invoice_number"] = (r.pop("invoices", None) or {}).get("invoice_number")
        r.setdefault("amount", None)
        rows.append(_num(r, "disputed_amount", "confidence", "amount"))
    return rows


def get_bill_history(as_of: date | str, since: date | str | None = None) -> list[Row]:
    """Bills PAID on or before as_of (optionally paid on/after `since`), oldest payment first.

    Used by the forecast to learn recurring cadences, amount spreads per category and the
    purchases-to-sales ratio, without seeing anything after as_of.
    """
    q = (client().table("bills")
         .select("id, supplier_id, category, description, amount, bill_date, due_date, scheduled_pay_date, "
                 "paid_date, is_recurring, is_movable")
         .not_.is_("paid_date", "null").lte("paid_date", _iso(as_of))
         .order("paid_date").order("id"))
    if since is not None:
        q = q.gte("paid_date", _iso(since))
    return [_num(r, "amount") for r in _all(q)]


def get_invoice_history(as_of: date | str, since: date | str | None = None) -> list[Row]:
    """Invoices ISSUED on or before as_of (no drafts), with amounts, as known at the end of that day.

    paid_date / amount_paid are blanked when the payment happened after as_of. Used for order
    frequency and size per customer.
    """
    cutoff = _iso(as_of)
    q = (client().table("invoices")
         .select("id, invoice_number, customer_id, issued_date, due_date, amount, paid_date, amount_paid")
         .lte("issued_date", cutoff).neq("status", "draft").order("issued_date").order("id"))
    if since is not None:
        q = q.gte("issued_date", _iso(since))
    rows = []
    for r in _all(q):
        _num(r, "amount", "amount_paid")
        if r["paid_date"] is not None and r["paid_date"] > cutoff:
            r["paid_date"], r["amount_paid"] = None, 0.0
        rows.append(r)
    return rows


def get_order_book_as_of(as_of: date | str) -> list[Row]:
    """Orders known at the end of as_of that will be invoiced later, with their PO order_date.

    = invoices issued after as_of whose customer PO was placed on or before as_of (orders in
    production at that time), plus, on the live day (as_of on/after the latest bank-balance date),
    ALL draft invoices: the seed's confirmed order book runs ~9 weeks ahead, including orders it
    dates after today. Same fields as snapshot["order_book"] plus order_date and source.
    On seed day this equals snapshot["order_book"]; for past dates it rebuilds the book honestly
    (drafts belong to the future of a past date, so they're excluded there).
    """
    cutoff = _iso(as_of)
    latest = client().table("bank_balance").select("date").order("date", desc=True).limit(1).execute().data
    live = bool(latest) and cutoff >= latest[0]["date"]
    q = (client().table("invoices")
         .select("id, invoice_number, customer_id, issued_date, due_date, subtotal, hst, amount, status, "
                 "customers(name, payment_terms_days), purchase_orders(order_date)")
         .gt("issued_date", cutoff).order("issued_date").order("id"))
    rows = []
    for r in _all(q):
        order_date = (r.pop("purchase_orders", None) or {}).get("order_date")
        status = r.pop("status")
        known_by_then = order_date is not None and order_date <= cutoff
        if not (known_by_then or (live and status == "draft")):
            continue
        cust = r.pop("customers", None) or {}
        r["customer_name"], r["payment_terms_days"] = cust.get("name"), cust.get("payment_terms_days")
        r["order_date"], r["source"] = order_date, "draft" if status == "draft" else "in_production"
        rows.append(_num(r, "subtotal", "hst", "amount"))
    return rows


# ----------------------------------------------------------------------------- verification / scoring only

def count_rows(table: str) -> int:
    """Exact row count of a table (or view)."""
    return client().table(table).select("*", count="exact").limit(1).execute().count or 0


def get_emails_for_scoring() -> list[Row]:
    """ALL emails INCLUDING ground truth. For verify/scoring scripts only — never the agent."""
    return _all(client().table("emails").select("*").order("received_at").order("id"))


def get_seed_meta() -> Row:
    """How the database was seeded: {"mode": "healthy"|"story", "today": ..., "seed": 42} ({} if unknown)."""
    rows = client().table("seed_meta").select("value").eq("key", "seed").limit(1).execute().data
    return (rows[0]["value"] or {}) if rows else {}


def get_new_seed_email_ids() -> set[str]:
    """Identify post-seed arrivals and released story emails without reading ground truth."""
    rows = client().table('seed_meta').select('updated_at').eq('key', 'seed').limit(1).execute().data or []
    if not rows or not rows[0].get('updated_at'):
        raise RuntimeError('Seed timestamp unavailable; cannot distinguish new emails from the seed backlog')
    cutoff = datetime.fromisoformat(rows[0]['updated_at'].replace('Z', '+00:00'))
    emails = _all(client().table('emails').select('message_id,created_at,held_back').eq('source', 'seed').eq('visible', True).order('id'))
    return {e['message_id'] for e in emails if e.get('held_back') or
            (e.get('created_at') and datetime.fromisoformat(e['created_at'].replace('Z', '+00:00')) > cutoff)}


def get_incident_ground_truth(as_of: date | str | None = None) -> list[Row]:
    """GROUND TRUTH of injected incidents (scoring / demo oracle only). NEVER call from agent code:
    the agent must discover incidents from the emails, bills and orders they create."""
    q = client().table("incidents").select("*").order("id")
    if as_of is not None:
        q = q.lte("as_of", _iso(as_of))
    return _all(q)


def get_customer_payment_stats() -> list[Row]:
    return [_num(r, "avg_days_late", "std_days_late") for r in
            _all(client().table("customer_payment_stats").select("*").order("customer_id"))]


def iter_table(table: str, columns: str = "*") -> Iterable[Row]:
    """Every row of a table (paged). For scripts/diagnostics."""
    return _all(client().table(table).select(columns))

def _lateness_stats(customers: list[Row], paid_history: list[Row]) -> dict[int, Row]:
    """Per-customer lateness from the given paid invoices only (same maths as customer_payment_stats)."""
    by_customer: dict[int, list[int]] = {}
    for invoice in paid_history:
        by_customer.setdefault(invoice["customer_id"], []).append(invoice["days_late"])
    stats: dict[int, Row] = {}
    for customer in customers:
        lates = by_customer.get(customer["id"], [])
        n = len(lates)
        avg = sum(lates) / n if n else None
        std = (sum((x - avg) ** 2 for x in lates) / (n - 1)) ** 0.5 if n > 1 else None   # sample stddev
        stats[customer["id"]] = {
            "n_paid": n,
            "avg_days_late": round(avg, 2) if avg is not None else None,
            "std_days_late": round(std, 2) if std is not None else None,
            "payment_terms_days": customer["payment_terms_days"],
        }
    return stats


def get_snapshot(as_of: date | str, horizon_weeks: int = 13) -> Row:
    """Return the accounting records known by the end of the chosen day.

    For a forecast over the next `horizon_weeks`:
      * upcoming_bills: everything that will have to be paid in the horizon. Unlike
        unpaid_bills (bills RECEIVED by as_of), it includes recurring commitments dated in
        the future: payroll, CRA deductions, rent, loan, HST, utilities. Use THIS for outflows.
        Rows add is_recurring, description and supplier_name to the unpaid_bills columns.
      * order_book: draft invoices (confirmed orders, planned issued_date / due_date).
      * credit_facilities: overdraft, invoice finance, early-payment discount terms.

    customer_stats = {customer_id: {n_paid, avg_days_late, std_days_late, payment_terms_days}},
    computed ONLY from invoices paid on or before `as_of`. Customers with no paid invoice by
    then (e.g. Northern Harvest, the "no history" case) get None for avg/std.

    IMPORTANT: the simulation must use snapshot["customer_stats"], NOT customers.avg_days_late /
    std_days_late. Those stored columns are computed at seed time from ALL paid invoices,
    including ones paid after `as_of`, so using them would leak future payment behaviour.
    """
    day = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of

    history_fields = ("invoice_number", "customer_id", "due_date", "paid_date", "days_late")
    paid_history = [
        {field: invoice[field] for field in history_fields}
        for invoice in get_paid_invoice_history(as_of=day)
    ]
    customers = _all(client().table("customers").select("id, payment_terms_days").order("id"))
    horizon_end = day + timedelta(weeks=horizon_weeks)

    return {
        "as_of": day.isoformat(),
        "balance": get_current_balance(as_of=day),
        "unpaid_invoices": get_unpaid_invoices_as_of(day),
        "unpaid_bills": get_unpaid_bills_as_of(day),
        "paid_invoice_history": paid_history,
        "customer_stats": _lateness_stats(customers, paid_history),
        "bank_transactions": get_bank_transactions(as_of=day),
        "horizon_weeks": horizon_weeks,
        "upcoming_bills": get_upcoming_bills(horizon_end, as_of=day),
        "order_book": get_order_book(as_of=day),
        "credit_facilities": get_credit_facilities(),
        **({"demo_overdraft": demo} if (demo := demo_overdraft_as_of(day)) else {}),
    }
