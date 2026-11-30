"""Turn "what the business knew at the end of as_of" into clean, numpy-ready forecast inputs.

Sources (nothing after as_of is used):
  * db.get_snapshot(as_of): balance, unpaid invoices, upcoming_bills (NOT unpaid_bills: that one
    has no future payroll), customer_stats, paid history, bank transactions, credit facilities;
  * db.get_order_book_as_of(as_of): orders known that day (draft invoices + orders in production);
  * db.get_bill_history / get_invoice_history(as_of): paid bills and issued invoices up to as_of,
    for recurring cadences, amount spreads, purchase ratios and order frequency;
  * db.get_payment_signals(as_of): accepted email signals, plus `extra_signals` passed in
    (e.g. a FreshMart promise for the demo before the validator accepts it).

Days are integers relative to as_of: day 1 = the day after as_of, day H = as_of + 7*weeks.

Edge cases handled here (each has a test):
  * due date counted once: pay day = due_date + sampled lateness. No due date -> issued + terms.
    Terms are never added on top of a due date;
  * overdue invoices: sampled conditional on paying on day 1 or later (lateness.py);
  * partially paid: only the outstanding amount is simulated;
  * disputed: disputed amount removed (or delayed past the horizon), the rest pays later;
  * bills past their scheduled date but unpaid: paid on day 1.
"""
from __future__ import annotations

import copy
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from forecast import lateness as L
from forecast.config import DEFAULT, ForecastConfig

Row = dict[str, Any]


def _d(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


@dataclass
class InvoiceItem:
    """Money we expect to receive: an open invoice or a known future order (order book)."""
    key: str                         # stable id for common random numbers, e.g. "inv:165"
    invoice_id: int | None
    invoice_number: str | None
    customer_id: int
    customer_name: str | None
    amount: float                    # outstanding amount (after partial payments / disputes)
    due_day: int                     # due date relative to as_of (may be <= 0: overdue)
    issued_day: int
    status: str                      # sent | overdue | partially_paid | disputed | order_book
    pmf: np.ndarray                  # days late relative to due_day
    nonpay_prob: float
    kind: str = "open"               # open | order_book
    notes: list[str] = field(default_factory=list)
    # set by signals / levers:
    forced_day: int | None = None    # remittance: lands on this day
    reminder_days: int = 0
    discount: tuple[float, int, float] | None = None   # (pct, within_days, accept_prob)
    finance: tuple[float, float, int] | None = None    # (advance, fee_pct_per_30d, advance_day)
    purchase: tuple[float, float] | None = None        # (amount, cv): materials for this order

    def due_date(self, as_of: date) -> date:
        return as_of + timedelta(days=self.due_day)


@dataclass
class BillItem:
    """Money we expect to pay. Dates are never random; only variable amounts get noise."""
    key: str
    bill_id: int | None
    category: str
    description: str | None
    supplier_name: str | None
    amount: float
    day: int                         # planned pay day relative to as_of (<= 0 -> paid on day 1)
    due_day: int
    is_movable: bool
    is_recurring: bool
    cv: float = 0.0                  # relative amount noise (0 = known amount)
    source: str = "bill"             # bill | projected | custom
    notes: list[str] = field(default_factory=list)
    installment_id: int | None = None


@dataclass
class SalesModel:
    """New orders beyond the known order book for one customer.

    Orders arrive as a renewal process: gaps between invoices are gamma-distributed with the
    customer's own mean and coefficient of variation (CV = 1 is a Poisson process; a regular
    customer has CV well below 1). Sizes are bootstrapped from its own past invoices.
    """
    customer_id: int
    customer_name: str | None
    rate_per_day: float
    sizes: np.ndarray                # bootstrapped invoice totals from history
    terms_days: int
    pmf: np.ndarray
    gap_mean: float = 30.0           # days between invoices
    gap_cv: float = 1.0
    last_issue_day: int = 0          # latest known invoice/order issue day (relative to as_of, <= 0 if past)


@dataclass
class ForecastInputs:
    as_of: date
    horizon_weeks: int
    start_balance: float
    balance_date: str | None
    invoices: list[InvoiceItem]
    bills: list[BillItem]
    sales: list[SalesModel]
    order_cutoff_day: int            # latest known order date (day); info only, see SalesModel
    purchase_ratio: float            # materials bought per $ of sales (incl. HST both sides)
    purchase_pay_offset: int         # days from purchase bill date to payment
    misc_daily: float                # small card purchases + bank fees per day
    models: dict[int, L.LatenessModel]
    customers: dict[int, Row]
    credit_facilities: list[Row]
    config: ForecastConfig
    signals_applied: list[Row] = field(default_factory=list)
    credit_line: float = 0.0         # overdraft limit available (levers)
    overdraft_rate: float = 0.0
    overdraft_fee: float = 0.0
    custom_flows: list[tuple[int, float, str]] = field(default_factory=list)
    purchase_price_steps: list[tuple[int, float]] = field(default_factory=list)  # (from day, factor): supplier price changes
    warnings: list[str] = field(default_factory=list)

    @property
    def horizon_days(self) -> int:
        return 7 * self.horizon_weeks

    def week_ranges(self) -> list[tuple[date, date]]:
        return [(self.as_of + timedelta(days=7 * w + 1), self.as_of + timedelta(days=7 * w + 7))
                for w in range(self.horizon_weeks)]

    def copy(self) -> "ForecastInputs":
        return copy.deepcopy(self)

    def invoice(self, invoice_id: int) -> InvoiceItem:
        for i in self.invoices:
            if i.invoice_id == invoice_id:
                return i
        raise KeyError(f"invoice {invoice_id} not in forecast inputs")

    def bill(self, bill_id: int) -> BillItem:
        for b in self.bills:
            if b.bill_id == bill_id:
                return b
        raise KeyError(f"bill {bill_id} not in forecast inputs")


# ----------------------------------------------------------------------------- data loading

def load_snapshot(as_of: date, horizon_weeks: int) -> Row:
    """Snapshot plus the extra as-of history the engine needs (all read through app.db)."""
    from app import db
    snap = db.get_snapshot(as_of, horizon_weeks=horizon_weeks)
    since = as_of - timedelta(days=400)
    snap["known_orders"] = db.get_order_book_as_of(as_of)
    snap["bill_history"] = db.get_bill_history(as_of, since=since)
    snap["invoice_history"] = db.get_invoice_history(as_of, since=since)
    snap["customers"] = [{k: c.get(k) for k in ("id", "name", "payment_terms_days", "is_large_company")}
                         for c in db.get_customers()]            # never avg_days_late (future leakage)
    return snap


# ----------------------------------------------------------------------------- signals

def _signal_time(s: Row) -> str:
    return str(s.get("created_at") or "")


def local_day(value) -> date | None:
    """Toronto calendar day of a timestamp (ISO string or datetime); plain dates pass through."""
    if value is None:
        return None
    if isinstance(value, datetime):
        ts = value
    elif isinstance(value, date):
        return value
    else:
        text = str(value).replace("Z", "+00:00")
        if len(text) <= 10:
            return date.fromisoformat(text)
        ts = datetime.fromisoformat(text)
    if ts.tzinfo is None:
        return ts.date()
    return ts.astimezone(ZoneInfo("America/Toronto")).date()


def normalise_signals(signals: list[Row], as_of: date) -> list[Row]:
    """Keep signals created by the end of as_of (Toronto); sort oldest first."""
    out = []
    for s in signals or []:
        day = local_day(s.get("created_at"))
        if day is not None and day > as_of:
            continue
        out.append(dict(s))
    return sorted(out, key=_signal_time)


def _promise_pmf(cfg: ForecastConfig, offset: int, keep: float, slip_mean: float) -> np.ndarray:
    """Mixture relative to the due date: kept (offset +- jitter) with prob `keep`, otherwise broken and
    paid 1+ days after the promise (exponential, mean `slip_mean`). No history of kept/broken promises
    exists yet, so `keep` comes from config (lower for slow payers)."""
    kept = L.normal_pmf(cfg, offset, cfg.promise_jitter_sd)
    g = L.grid(cfg)
    k = g - offset
    slip = np.where(k >= 1, np.exp(-(k - 1) / max(slip_mean, 1e-9)), 0.0)
    slip = slip / slip.sum() if slip.sum() > 0 else kept
    return keep * kept + (1 - keep) * slip


def apply_signals(inputs: ForecastInputs, signals: list[Row]) -> None:
    """Apply accepted signals per invoice. Conflicts: the most recent signal wins (logged)."""
    cfg = inputs.config
    by_number = {i.invoice_number: i for i in inputs.invoices if i.invoice_number}
    by_id = {i.invoice_id: i for i in inputs.invoices if i.invoice_id is not None}
    latest: dict[str, Row] = {}
    for s in signals:
        t = (s.get("type") or "").lower()
        if t in CUSTOMER_LEVEL:
            continue
        inv = by_id.get(s.get("invoice_id")) or by_number.get(s.get("invoice_number"))
        if inv is None:
            inputs.warnings.append(f"signal for unknown/closed invoice {s.get('invoice_number') or s.get('invoice_id')} ignored")
            continue
        if inv.key in latest:
            inputs.signals_applied.append({"invoice": inv.invoice_number, "rule": cfg.signal_conflict_rule,
                                           "superseded": latest[inv.key].get("type")})
        latest[inv.key] = s
    for key, s in latest.items():
        inv = next(i for i in inputs.invoices if i.key == key)
        t = s["type"].lower()
        model = inputs.models.get(inv.customer_id)
        slow = model is not None and model.mean(cfg) >= cfg.slow_payer_days
        keep = cfg.promise_keep_slow_payer if slow else cfg.promise_keep_default
        slip_mean = cfg.promise_slip_mean_slow if slow else cfg.promise_slip_mean_days
        promised = s.get("promised_date")
        applied = {"invoice": inv.invoice_number, "type": t, "promised_date": str(promised) if promised else None}
        if t in ("promise", "delay", "extension"):
            if promised:
                if _d(promised) <= inputs.as_of and inputs.balance_date and _d(promised) <= _d(inputs.balance_date):
                    inputs.warnings.append(f"{inv.invoice_number}: the promised date passed with a balance still outstanding")
                    continue
                offset = (_d(promised) - inputs.as_of).days - inv.due_day
                inv.pmf = _promise_pmf(cfg, offset, keep, slip_mean)
                inv.notes.append(f"{t} for {_d(promised)} (p_keep={keep:.2f})")
                applied["p_keep"] = keep
            else:
                inv.pmf = L.remap_pmf(cfg, inv.pmf, lambda g: g * (1 - cfg.vague_promise_shrink))
                inv.notes.append("vague promise: lateness shrunk toward on time")
        elif t == "dispute":
            amt = s.get("disputed_amount") or s.get("amount")
            if amt:
                part = min(float(amt), inv.amount)
                inv.amount = round(inv.amount - part, 2)
                inv.notes.append(f"dispute: ${part:,.2f} {'removed' if cfg.dispute_mode == 'remove' else 'delayed past horizon'}")
                applied["disputed_amount"] = part
            inv.pmf = L.shift_pmf(inv.pmf, cfg.dispute_extra_delay)
            inv.notes.append(f"dispute: remainder +{cfg.dispute_extra_delay} days")
        elif t == "remittance":
            when = _d(promised) if promised else (local_day(s.get("created_at")) or inputs.as_of)
            if when < inputs.as_of and inputs.balance_date and when < _d(inputs.balance_date):
                inputs.warnings.append(f"{inv.invoice_number}: the reported payment remains unverified in the bank ledger")
                continue
            inv.forced_day = max(1, (when - inputs.as_of).days)
            amt = s.get("amount")
            if amt:
                inv.amount = min(inv.amount, float(amt))
            inv.nonpay_prob = 0.0
            inv.notes.append(f"remittance: lands on day {inv.forced_day}")
        else:
            inputs.warnings.append(f"signal type {t!r} not modelled")
            continue
        inputs.signals_applied.append(applied)


CUSTOMER_LEVEL = ("terms", "customer_lost", "insolvency", "price_change")


def apply_entity_signals(inputs: ForecastInputs, signals: list[Row]) -> None:
    """Customer / supplier-level news (the latest per customer wins):

    * insolvency (customer_id | invoice_number): open invoices of that customer probably never arrive in
      the horizon (nonpay = insolvency_nonpay), its order-book orders are dropped, no new orders;
    * customer_lost: no new orders from that customer; confirmed order-book orders still ship
      (lost_customer_keeps_order_book) unless dated after `effective_date`;
    * price_change (category / supplier, pct, effective_date): estimated material purchases billed on or
      after that date cost (1 + pct) more.
    """
    cfg = inputs.config
    by_number = {i.invoice_number: i for i in inputs.invoices if i.invoice_number}
    for s in signals:
        t = (s.get("type") or "").lower()
        if t not in ("customer_lost", "insolvency", "price_change"):
            continue
        eff = s.get("effective_date") or s.get("promised_date")
        eff_day = max(1, (_d(eff) - inputs.as_of).days) if eff else None
        if t == "price_change":
            pct = float(s.get("pct") or 0)
            inputs.purchase_price_steps.append((eff_day or 1, 1 + pct))
            inputs.signals_applied.append({"type": t, "pct": pct, "from_day": eff_day,
                                           "category": s.get("category"), "supplier": s.get("supplier")})
            continue
        cid = s.get("customer_id")
        if cid is None and s.get("invoice_number") in by_number:
            cid = by_number[s["invoice_number"]].customer_id
        if cid is None:
            inputs.warnings.append(f"{t} signal without a known customer ignored")
            continue
        cid = int(cid)
        inputs.sales = [m for m in inputs.sales if m.customer_id != cid]
        dropped = 0
        for inv in inputs.invoices:
            if inv.customer_id != cid:
                continue
            if t == "insolvency":
                if inv.kind == "order_book":
                    inv.amount, inv.purchase = 0.0, None
                    dropped += 1
                elif inv.forced_day is None:
                    inv.nonpay_prob = max(inv.nonpay_prob, cfg.insolvency_nonpay)
                    inv.notes.append("customer insolvency: probably not paid in the horizon")
            elif inv.kind == "order_book" and (not cfg.lost_customer_keeps_order_book
                                               or (eff_day is not None and inv.issued_day >= eff_day)):
                inv.amount, inv.purchase = 0.0, None
                dropped += 1
        inputs.signals_applied.append({"type": t, "customer_id": cid, "orders_dropped": dropped})


def _terms_overrides(signals: list[Row]) -> dict[int, int]:
    """Customer-level 'terms' signals ({"type": "terms", "customer_id", "terms_days"}); latest wins."""
    out = {}
    for s in signals:
        if (s.get("type") or "").lower() == "terms" and s.get("customer_id") and s.get("terms_days"):
            out[int(s["customer_id"])] = int(s["terms_days"])
    return out


# ----------------------------------------------------------------------------- build

def build_inputs(as_of: date | str, *, horizon_weeks: int | None = None, snapshot: Row | None = None,
                 signals: list[Row] | None = None, extra_signals: list[Row] | None = None,
                 config: ForecastConfig | None = None) -> ForecastInputs:
    """Build ForecastInputs. Pass `snapshot` (and `signals`) to run without a database (tests)."""
    from forecast import cashflows

    cfg = config or DEFAULT
    as_of = _d(as_of)
    weeks = horizon_weeks or cfg.horizon_weeks
    from_db = snapshot is None
    if from_db:
        snapshot = load_snapshot(as_of, weeks)
        if signals is None:
            from app import db
            signals = db.get_payment_signals(as_of)
    signals = normalise_signals(list(signals or []) + list(extra_signals or []), as_of)
    H = 7 * weeks

    customers = {c["id"]: c for c in snapshot.get("customers", [])}
    stats = {int(k): v for k, v in (snapshot.get("customer_stats") or {}).items()}
    for cid, st in stats.items():
        customers.setdefault(cid, {"id": cid, "name": None, "payment_terms_days": st.get("payment_terms_days"),
                                   "is_large_company": False})
    models = L.build_models(cfg, as_of, customers, snapshot.get("paid_invoice_history") or [], stats)
    terms_override = _terms_overrides(signals)
    warnings: list[str] = []

    def nonpay(due_day: int) -> float:
        if -due_day >= cfg.nonpay_overdue_days:
            return cfg.nonpay_overdue_60
        return cfg.nonpay_base

    def due_day_of(row: Row, cid: int) -> int:
        terms = terms_override.get(cid)
        if terms is not None and row.get("issued_date"):
            return (_d(row["issued_date"]) + timedelta(days=terms) - as_of).days
        if row.get("due_date"):
            return (_d(row["due_date"]) - as_of).days          # due date already includes terms
        t = row.get("payment_terms_days") or (customers.get(cid) or {}).get("payment_terms_days") or 30
        return (_d(row["issued_date"]) + timedelta(days=int(t)) - as_of).days

    invoices: list[InvoiceItem] = []
    for r in snapshot.get("unpaid_invoices") or []:
        cid = r["customer_id"]
        outstanding = r.get("amount_outstanding")
        if outstanding is None:
            outstanding = float(r["amount"]) - float(r.get("amount_paid") or 0)
        if outstanding <= 0:
            continue
        dd = due_day_of(r, cid)
        pmf = models[cid].pmf.copy() if cid in models else L.prior_pmf(cfg, False)
        notes = []
        if r.get("status") == "disputed" and cfg.disputed_status_extra_delay:
            pmf = L.shift_pmf(pmf, cfg.disputed_status_extra_delay)
            notes.append(f"status disputed: +{cfg.disputed_status_extra_delay} days")
        if cid in terms_override:
            notes.append(f"stated terms {terms_override[cid]} days")
        invoices.append(InvoiceItem(
            key=f"inv:{r['id']}", invoice_id=r["id"], invoice_number=r.get("invoice_number"), customer_id=cid,
            customer_name=r.get("customer_name") or (customers.get(cid) or {}).get("name"),
            amount=round(float(outstanding), 2), due_day=dd,
            issued_day=(_d(r["issued_date"]) - as_of).days if r.get("issued_date") else dd - 30,
            status=r.get("status") or "sent", pmf=pmf, nonpay_prob=0.0 if cfg.zero_variance else nonpay(dd),
            notes=notes))

    orders = snapshot.get("known_orders")
    if orders is None:
        orders = snapshot.get("order_book") or []
    max_order_day = 0
    for r in orders:
        cid = r["customer_id"]
        dd = due_day_of(r, cid)
        if r.get("order_date"):
            max_order_day = max(max_order_day, (_d(r["order_date"]) - as_of).days)
        invoices.append(InvoiceItem(
            key=f"ord:{r['id']}", invoice_id=r["id"], invoice_number=r.get("invoice_number"), customer_id=cid,
            customer_name=r.get("customer_name") or (customers.get(cid) or {}).get("name"),
            amount=round(float(r["amount"]), 2), due_day=dd, issued_day=(_d(r["issued_date"]) - as_of).days,
            status="order_book", kind="order_book",
            pmf=models[cid].pmf.copy() if cid in models else L.prior_pmf(cfg, False),
            nonpay_prob=0.0 if cfg.zero_variance else cfg.nonpay_base))

    bills = cashflows.build_bills(cfg, as_of, H, snapshot, warnings)
    ratio, offset = cashflows.purchase_model(cfg, as_of, snapshot)
    if cfg.estimate_purchases:
        cashflows.attach_purchases(cfg, invoices, ratio, offset)
    sales = cashflows.sales_models(cfg, as_of, snapshot, customers, models, terms_override, orders) \
        if cfg.include_future_sales else []

    bal = snapshot.get("balance") or {}
    demo_overdraft = snapshot.get("demo_overdraft") or {}
    inputs = ForecastInputs(
        as_of=as_of, horizon_weeks=weeks, start_balance=float(bal.get("balance") or 0.0),
        balance_date=bal.get("date"), invoices=invoices, bills=bills, sales=sales,
        order_cutoff_day=max(0, max_order_day), purchase_ratio=ratio, purchase_pay_offset=offset,
        misc_daily=cashflows.misc_daily(cfg, as_of, snapshot) if cfg.include_misc_outflows else 0.0,
        models=models, customers=customers, credit_facilities=list(snapshot.get("credit_facilities") or []),
        credit_line=float(demo_overdraft.get("available_limit") or 0),
        overdraft_rate=float(demo_overdraft.get("annual_rate") or 0),
        config=cfg, warnings=warnings)
    if bal.get("date") and _d(bal["date"]) < as_of:
        inputs.warnings.append(f"latest bank balance is from {bal['date']} (no bank data after that)")
    apply_signals(inputs, signals)
    apply_entity_signals(inputs, signals)
    for cid, t in terms_override.items():
        inputs.signals_applied.append({"customer_id": cid, "type": "terms", "terms_days": t})
    return inputs


def median_or(values, default):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else default
