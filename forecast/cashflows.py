"""Build the money going out and the models for money coming in from sales not invoiced yet.

Outflows
  * upcoming_bills from the snapshot, on scheduled_pay_date (else due date); dates never vary.
    Amount behaviour by category (learned from bills paid up to as_of):
      - fixed by contract (rent, loan, insurance, software): exact amount;
      - regular but variable (wages, payroll_remittance, hst, utilities): bills dated after as_of
        are estimates, so they get noise with the stream's own historical spread (std/mean, capped);
        bills already received are known amounts;
      - volume-driven (raw_materials, ink, adhesive, freight, pallets, tooling, maintenance):
        received bills are known; purchases for sales not billed yet are estimated below.
  * recurring streams projected forward if their known bills stop before the horizon ends
    (cadence and amount from history; never double-counts a bill already present);
  * future purchases: materials for each future order = purchase_ratio x order amount, billed
    `purchase_lead_days` before it ships and paid `purchase_pay_offset` days later. Orders whose
    materials would have been billed by as_of are skipped: those bills are already in upcoming_bills;
  * small card purchases and bank fees (bank transactions with no bill/invoice), as a daily rate.
    Owner dividends / shareholder loans are discretionary and NOT forecast.

Inflows from future sales
  * the known order book (draft invoices + orders in production) is an InvoiceItem list (inputs.py);
  * beyond it, each customer places new orders as a Poisson process at its historical rate, with
    sizes bootstrapped from its own invoices (engine.py simulates them).
"""
from __future__ import annotations

import statistics
from datetime import date, timedelta

import numpy as np

from forecast.config import ForecastConfig
from forecast.inputs import BillItem, InvoiceItem, Row, SalesModel, _d


def _pay_date(b: Row) -> date:
    return _d(b.get("paid_date") or b.get("scheduled_pay_date") or b["due_date"])


def _stream_key(b: Row) -> tuple:
    return (b["category"], b.get("supplier_id"))


def _stream_cv(cfg: ForecastConfig, history: list[Row]) -> dict[tuple, float]:
    amounts: dict[tuple, list[float]] = {}
    for b in history:
        amounts.setdefault(_stream_key(b), []).append(float(b["amount"]))
    out = {}
    for k, a in amounts.items():
        a = a[-12:]
        out[k] = min(cfg.variable_cv_cap, statistics.pstdev(a) / statistics.mean(a)) if len(a) >= 3 and statistics.mean(a) else cfg.variable_cv_default
    return out


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    raise ValueError(d)


def build_bills(cfg: ForecastConfig, as_of: date, horizon_days: int, snapshot: Row, warnings: list[str]) -> list[BillItem]:
    rows = snapshot.get("upcoming_bills")
    if rows is None:
        rows = snapshot.get("unpaid_bills") or []
        warnings.append("snapshot has no upcoming_bills; using unpaid_bills (future payroll will be missing)")
    history = snapshot.get("bill_history") or []
    cv = _stream_cv(cfg, history)
    end = as_of + timedelta(days=horizon_days)
    bills: list[BillItem] = []
    for b in rows:
        pay = _d(b.get("scheduled_pay_date") or b["due_date"])
        if pay > end:
            continue
        cat = b["category"]
        installment_id = b.get("installment_id")
        key = f"bill:{b['id']}" if installment_id is None else f"bill:{b['id']}:installment:{installment_id}"
        noisy = (not cfg.zero_variance and cat in cfg.variable_categories
                 and b.get("bill_date") and _d(b["bill_date"]) > as_of)
        bills.append(BillItem(
            key=key, bill_id=b["id"], category=cat, description=b.get("description"),
            supplier_name=b.get("supplier_name"), amount=float(b["amount"]), day=(pay - as_of).days,
            due_day=(_d(b["due_date"]) - as_of).days, is_movable=bool(b.get("is_movable", True)),
            is_recurring=bool(b.get("is_recurring", False)),
            cv=cv.get(_stream_key(b), cfg.variable_cv_default) if noisy else 0.0, installment_id=installment_id))

    if cfg.project_recurring:
        streams: dict[tuple, list[Row]] = {}
        for b in history + list(rows):
            if b.get("is_recurring"):
                streams.setdefault(_stream_key(b), []).append(b)
        for key, items in streams.items():
            items = sorted({b["id"]: b for b in items}.values(), key=_pay_date)
            dates = [_pay_date(b) for b in items]
            if len(dates) < 3:
                continue
            gaps = [(b - a).days for a, b in zip(dates[-7:], dates[-6:]) if (b - a).days > 0]
            cadence = statistics.median(gaps) if gaps else 0
            if cadence < 7:                       # not a regular stream we can project safely
                continue
            last, last_bill = dates[-1], items[-1]
            amount = statistics.mean(float(b["amount"]) for b in items[-3:])
            for k in range(1, 200):
                if 12 <= cadence <= 16:
                    nxt = last + timedelta(days=14 * k)
                elif 27 <= cadence <= 33:
                    nxt = _add_months(last, k)
                elif 85 <= cadence <= 95:
                    nxt = _add_months(last, 3 * k)
                else:
                    nxt = last + timedelta(days=int(round(cadence)) * k)
                if nxt > end:
                    break
                if nxt <= as_of:
                    continue
                cat = key[0]
                bills.append(BillItem(
                    key=f"proj:{cat}:{key[1]}:{nxt.isoformat()}", bill_id=None, category=cat,
                    description=f"projected {last_bill.get('description') or cat}",
                    supplier_name=last_bill.get("supplier_name"), amount=round(amount, 2),
                    day=(nxt - as_of).days, due_day=(nxt - as_of).days,
                    is_movable=bool(last_bill.get("is_movable", False)), is_recurring=True,
                    cv=0.0 if cat in cfg.fixed_categories else cv.get(key, cfg.variable_cv_default),
                    source="projected", notes=[f"cadence {cadence:.0f} days from history"]))
    return bills


def purchase_model(cfg: ForecastConfig, as_of: date, snapshot: Row) -> tuple[float, int]:
    """(materials $ per $ of sales, days from purchase bill to payment), from history up to as_of."""
    start = as_of - timedelta(days=cfg.purchase_ratio_window_days)
    vol = {}
    for b in (snapshot.get("bill_history") or []) + list(snapshot.get("upcoming_bills") or []):
        if b["category"] in cfg.volume_categories and b.get("bill_date") and start < _d(b["bill_date"]) <= as_of:
            vol[b["id"]] = b
    sales = sum(float(i["amount"]) for i in snapshot.get("invoice_history") or []
                if start < _d(i["issued_date"]) <= as_of)
    ratio = sum(float(b["amount"]) for b in vol.values()) / sales if sales > 0 else 0.0
    lags = [(_d(b["paid_date"]) - _d(b["bill_date"])).days for b in snapshot.get("bill_history") or []
            if b["category"] in cfg.volume_categories and b.get("paid_date") and b.get("bill_date")]
    return round(ratio, 4), int(round(statistics.median(lags))) if lags else 30


def attach_purchases(cfg: ForecastConfig, invoices: list[InvoiceItem], ratio: float, offset: int) -> None:
    """Materials for known future orders; the engine skips the part already billed by as_of."""
    for inv in invoices:
        if inv.kind != "order_book" or ratio <= 0:
            continue
        if inv.issued_day - cfg.purchase_lead_days + cfg.purchase_lead_spread <= 0:
            continue                                          # certainly already in upcoming_bills
        inv.purchase = (round(ratio * inv.amount, 2), cfg.purchase_noise_cv)


def sales_models(cfg: ForecastConfig, as_of: date, snapshot: Row, customers: dict, models: dict,
                 terms_override: dict[int, int], known_orders: list[Row] | None = None) -> list[SalesModel]:
    """Per-customer order process learned from invoices issued in the window before as_of."""
    hist = snapshot.get("invoice_history") or []
    if not hist:
        return []
    first = min(_d(i["issued_date"]) for i in hist)
    window = max(30, min(cfg.order_rate_window_days, (as_of - first).days))
    start = as_of - timedelta(days=window)
    by: dict[int, list[Row]] = {}
    for i in hist:
        if start < _d(i["issued_date"]) <= as_of:
            by.setdefault(i["customer_id"], []).append(i)
    last_known: dict[int, date] = {}
    for i in hist + list(known_orders or []):
        d = _d(i["issued_date"])
        last_known[i["customer_id"]] = max(d, last_known.get(i["customer_id"], d))
    out = []
    for cid, rows in sorted(by.items()):
        c = customers.get(cid) or {}
        days = sorted(_d(r["issued_date"]) for r in rows)
        gaps = [(b - a).days for a, b in zip(days, days[1:]) if (b - a).days > 0]
        rate = len(rows) / window
        if len(gaps) >= 3:
            gap_mean, gap_cv = statistics.mean(gaps), max(0.15, statistics.pstdev(gaps) / statistics.mean(gaps))
        else:
            gap_mean, gap_cv = 1 / rate, 1.0
        out.append(SalesModel(cid, c.get("name"), rate, np.array([float(r["amount"]) for r in rows]),
                              int(terms_override.get(cid) or c.get("payment_terms_days") or 30),
                              models[cid].pmf if cid in models else None,
                              gap_mean=gap_mean, gap_cv=gap_cv,
                              last_issue_day=(last_known.get(cid, as_of) - as_of).days))
    return out


def misc_daily(cfg: ForecastConfig, as_of: date, snapshot: Row) -> float:
    start = as_of - timedelta(days=cfg.misc_window_days)
    total = 0.0
    for t in snapshot.get("bank_transactions") or []:
        if t.get("bill_id") or t.get("invoice_id") or float(t["amount"]) >= 0:
            continue
        if "SHAREHOLDER" in (t.get("description") or "").upper():
            continue
        if start < _d(t["date"]) <= as_of:
            total -= float(t["amount"])
    return round(total / cfg.misc_window_days, 2)
