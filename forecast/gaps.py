"""Cash gaps: risky days grouped into stretches, each traced to the receipts and bills behind it.

A day is risky when P(balance below the line) > risk_threshold (line = 0, or -limit once an overdraft
is in place). Consecutive risky days form a gap; gaps separated by <= gap_merge_days safe days are
merged. For each gap, on the same simulated futures:

  * risk: P(the balance goes below the line on some day of the gap);
  * depth: lowest balance within the gap (p50/p90) among futures that go below the line there;
  * duration: days below the line within the gap (p50/p90) among those futures;
  * causes: bills landing in or up to `gap_cause_lookback_days` before the gap, and invoices due by
    the end of the gap that often arrive late. Each cause's contribution is a paired what-if with
    common random numbers (no re-simulation): how much P(negative in this gap) falls if this bill
    weren't there / moved to its due date, or if this invoice were paid on its due date. When the risk
    is saturated (~100%), the drop in the average shortfall ($) within the gap breaks ties.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from forecast import lateness as L
from forecast.engine import SimOutput
from forecast.inputs import ForecastInputs
from forecast.metrics import bill_label


def detect_windows(p_short: np.ndarray, threshold: float, merge_days: int) -> list[tuple[int, int]]:
    """1-based inclusive (start_day, end_day) windows of days with p_short > threshold."""
    risky = np.asarray(p_short) > threshold
    windows: list[list[int]] = []
    for d, r in enumerate(risky, start=1):
        if not r:
            continue
        if windows and d - windows[-1][1] - 1 <= merge_days:
            windows[-1][1] = d
        else:
            windows.append([d, d])
    return [(a, b) for a, b in windows]


def window_stats(sim: SimOutput, a: int, b: int) -> dict:
    """Risk, depth and duration of one window (days a..b) on a simulation."""
    line = -sim.credit_line
    w = sim.balance[:, a - 1:b]
    low = w.min(axis=1)
    below = (w < line)
    hit = below.any(axis=1)
    out = {"p_negative": round(float(hit.mean()), 4),
           "expected_shortfall": round(float(np.maximum(0.0, line - low).mean()), 2),
           "expected_days_below": round(float(below.sum(axis=1).mean()), 2),
           "lowest_p50": None, "lowest_p90": None, "depth_p50": None, "depth_p90": None,
           "days_below_p50": None, "days_below_p90": None}
    if hit.any():
        lows = low[hit]
        days = below[hit].sum(axis=1)
        out.update({"lowest_p50": round(float(np.percentile(lows, 50)), 2),
                    "lowest_p90": round(float(np.percentile(lows, 10)), 2),      # 1-in-10 worse
                    "depth_p50": round(float(np.percentile(line - lows, 50)), 2),
                    "depth_p90": round(float(np.percentile(line - lows, 90)), 2),
                    "days_below_p50": float(np.percentile(days, 50)), "days_below_p90": float(np.percentile(days, 90))})
    return out


def _effect(w: np.ndarray, delta: np.ndarray, line: float, base_p: float, base_es: float) -> tuple[float, float]:
    m = (w + delta).min(axis=1)
    return round(base_p - float((m < line).mean()), 4), round(base_es - float(np.maximum(0.0, line - m).mean()), 2)


def _short_date(d: date) -> str:
    return d.strftime("%b %-d")


def gap_causes(inputs: ForecastInputs, sim: SimOutput, a: int, b: int) -> list[dict]:
    cfg = inputs.config
    line = -sim.credit_line
    w = sim.balance[:, a - 1:b]
    t = np.arange(a, b + 1)[None, :]
    m0 = w.min(axis=1)
    base_p, base_es = float((m0 < line).mean()), float(np.maximum(0.0, line - m0).mean())
    causes = []
    for bill in inputs.bills:
        d = max(bill.day, 1)
        if not (a - cfg.gap_cause_lookback_days <= d <= b):
            continue
        dp, des = _effect(w, bill.amount * (t >= d), line, base_p, base_es)
        row = {"type": "outflow", "bill_id": bill.bill_id, "category": bill.category, "label": bill_label(bill),
               "description": bill.description, "supplier": bill.supplier_name, "amount": round(bill.amount, 2),
               "date": (inputs.as_of + timedelta(days=d)).isoformat(),
               "due_date": (inputs.as_of + timedelta(days=bill.due_day)).isoformat(),
               "is_movable": bill.is_movable, "contribution": dp, "shortfall_reduction": des,
               "effect_if_moved_to_due": None, "fix": None}
        if bill.is_movable and bill.due_day > d and bill.bill_id is not None:
            mp, mes = _effect(w, bill.amount * ((t >= d) & (t < bill.due_day)), line, base_p, base_es)
            row.update(effect_if_moved_to_due=mp, shortfall_reduction_if_moved=mes, fix="MoveBillToDueDate")
        causes.append(row)
    for inv in inputs.invoices:
        days = sim.invoice_days.get(inv.key)
        if days is None or inv.amount <= 0 or inv.forced_day is not None or inv.due_day > b:
            continue
        got = sim.invoice_received[inv.key]
        delta = inv.amount * (t >= max(inv.due_day, 1)) - got[:, None] * (t >= days[:, None])
        dp, des = _effect(w, delta, line, base_p, base_es)
        if dp <= 0 and des <= 0:
            continue
        model = inputs.models.get(inv.customer_id)
        causes.append({
            "type": "inflow", "invoice_id": inv.invoice_id, "invoice_number": inv.invoice_number,
            "customer_id": inv.customer_id, "customer": inv.customer_name, "amount": inv.amount, "kind": inv.kind,
            "due_date": inv.due_date(inputs.as_of).isoformat(),
            "p_paid_before_gap": round(float((days < a).mean()), 3),
            "expected_pay_date": (inputs.as_of + timedelta(days=int(np.median(days)))).isoformat()
            if np.median(days) <= inputs.horizon_days else "after horizon",
            "typical_days_late": L.quantile(cfg, model.pmf, 0.5) if model else None,
            "contribution": dp, "shortfall_reduction": des,
            "fix": "SendReminder / EarlyPaymentDiscount / InvoiceFinance" if inv.kind == "open" else None})
    causes = [c for c in causes if c["contribution"] > 0 or c["shortfall_reduction"] > 0]
    causes.sort(key=lambda c: (-c["contribution"], -c["shortfall_reduction"]))
    return causes[:cfg.gap_max_causes]


def describe(inputs: ForecastInputs, start: date, end: date, causes: list[dict]) -> str:
    outs = sorted((c for c in causes if c["type"] == "outflow"), key=lambda c: -c["amount"])[:3]
    ins = [c for c in causes if c["type"] == "inflow"][:1]
    when = f"{_short_date(start)}–{_short_date(end)}" if start != end else _short_date(start)
    parts = []
    if outs:
        names = [f"{c['label'].lower() if c['label'] in ('Payroll', 'Rent', 'Insurance') else c['label']} "
                 f"${c['amount'] / 1000:,.1f}k" for c in outs]
        parts.append((" + ".join(names)) + (" land together" if len(outs) > 1 else " lands"))
    if ins:
        c = ins[0]
        late = c.get("typical_days_late")
        lateness = f"usually arrives ~{late:.0f} days late" if late and late > 0 else "may arrive late"
        parts.append(f"{c['customer']}'s ${c['amount'] / 1000:,.1f}k ({c['invoice_number']}) {lateness}")
    return f"{when}: " + (" while ".join(parts) if parts else "balance runs low") + "."


def find_gaps(inputs: ForecastInputs, sim: SimOutput, daily: list[dict] | None = None) -> list[dict]:
    cfg = inputs.config
    p_short = (sim.balance < -sim.credit_line).mean(axis=0)
    out = []
    for k, (a, b) in enumerate(detect_windows(p_short, cfg.risk_threshold, cfg.gap_merge_days), start=1):
        start, end = inputs.as_of + timedelta(days=a), inputs.as_of + timedelta(days=b)
        peak = a + int(np.argmax(p_short[a - 1:b]))
        causes = gap_causes(inputs, sim, a, b)
        out.append({"id": f"gap-{k}", "start_day": a, "end_day": b, "start": start.isoformat(), "end": end.isoformat(),
                    "length_days": b - a + 1, "peak_day": (inputs.as_of + timedelta(days=peak)).isoformat(),
                    "max_daily_p_negative": round(float(p_short[peak - 1]), 4),
                    **window_stats(sim, a, b), "causes": causes,
                    "description": describe(inputs, start, end, causes)})
    return out
