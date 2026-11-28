"""Turn simulated balance paths into the numbers the owner, the agent and the judges see.

Definitions (all from the same simulated futures):
  * shortfall: the balance drops below -credit_line (0 without an overdraft) at any point;
  * daily rows are the primary output (balance percentiles, P(negative), flows, known events);
  * weekly rows are built from the daily ones; a week's "low" is the LOWEST balance during the week
    in each future, not the week-end balance (payroll can dip mid-week and recover by Friday);
  * gap profile: among futures with a shortfall, how deep it gets, how many days it lasts and when
    it starts;
  * facility needed: the credit line that keeps P(shortfall) at the target;
  * CVaR(5%): the average lowest balance over the worst 5% of futures;
  * drivers: each invoice's paired effect (common random numbers) of being paid on its due date;
    each bill's effect of not being there;
  * spare cash on day d: the largest amount that could be spent that day while the balance stays
    above the line from d onward in at least (1 - target) of futures.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np

from forecast import lateness as L
from forecast.engine import SimOutput
from forecast.inputs import ForecastInputs

PCTS = (5, 10, 25, 50, 75, 90, 95)


BILL_LABEL = {"wages": "Payroll", "payroll_remittance": "CRA payroll deductions", "hst": "HST", "rent": "Rent",
              "loan": "Loan payment", "insurance": "Insurance", "software": "Software", "utilities": "Utilities"}


def _k(x: float) -> str:
    return f"${x / 1000:,.1f}k"


def bill_label(b) -> str:
    return BILL_LABEL.get(b.category) or (b.supplier_name or b.category.replace("_", " ").title())


def day_events(inputs: ForecastInputs) -> dict[int, list[dict]]:
    """Known dated events per horizon day: bills paid, invoices due, orders invoiced, custom changes."""
    H = inputs.horizon_days
    ev: dict[int, list[dict]] = {}
    for b in inputs.bills:
        d = max(b.day, 1)
        if d <= H:
            note = " (scheduled before its due date)" if b.is_movable and 0 < b.day < b.due_day else ""
            ev.setdefault(d, []).append({"kind": "bill", "bill_id": b.bill_id, "category": b.category,
                                         "amount": round(b.amount, 2), "is_movable": b.is_movable,
                                         "label": f"{bill_label(b)} {_k(b.amount)}{note}"})
    for i in inputs.invoices:
        who = (i.customer_name or "customer").split(" ")[0]
        if i.kind == "open" and 1 <= i.due_day <= H:
            ev.setdefault(i.due_day, []).append({"kind": "invoice_due", "invoice_id": i.invoice_id,
                                                 "amount": i.amount, "customer": i.customer_name,
                                                 "label": f"{who} {i.invoice_number} due ({_k(i.amount)})"})
        if i.kind == "order_book" and 1 <= i.issued_day <= H:
            ev.setdefault(i.issued_day, []).append({"kind": "order_invoiced", "invoice_id": i.invoice_id,
                                                    "amount": i.amount, "customer": i.customer_name,
                                                    "label": f"{who} {i.invoice_number} invoiced ({_k(i.amount)})"})
    for d, a, label in inputs.custom_flows:
        if 1 <= d <= H:
            ev.setdefault(d, []).append({"kind": "custom", "amount": a, "label": f"{label} ({'+' if a >= 0 else '-'}{_k(abs(a))})"})
    return ev


def daily_table(inputs: ForecastInputs, sim: SimOutput, buffer: float = 0.0) -> list[dict]:
    """One row per day 1..H: balance percentiles, P(negative), P(below the line / buffer), flows, events."""
    n, H = sim.balance.shape
    pc = np.percentile(sim.balance, PCTS, axis=0)
    p_neg = (sim.balance < 0).mean(axis=0)
    p_short = (sim.balance < -sim.credit_line).mean(axis=0)
    p_buf = (sim.balance < buffer).mean(axis=0)
    events = day_events(inputs)
    rows = []
    for k in range(H):
        day = inputs.as_of + timedelta(days=k + 1)
        row = {"day": k + 1, "date": day.isoformat(), "weekday": day.strftime("%a"), "week": k // 7 + 1}
        row.update({f"p{p}": round(float(pc[i, k]), 2) for i, p in enumerate(PCTS)})
        row.update({"p_negative": round(float(p_neg[k]), 4), "p_shortfall": round(float(p_short[k]), 4),
                    "p_below_buffer": round(float(p_buf[k]), 4),
                    "expected_inflow": round(float(sim.inflow_mean[k]), 2),
                    "expected_outflow": round(float(sim.outflow_mean[k]), 2),
                    "events": [e["label"] for e in events.get(k + 1, [])],
                    "event_items": events.get(k + 1, [])})
        rows.append(row)
    return rows


def weekly_table(inputs: ForecastInputs, sim: SimOutput, buffer: float = 0.0,
                 daily: list[dict] | None = None) -> list[dict]:
    """Weekly summary BUILT FROM the daily rows (totals, end-of-week bands, busiest day), plus each week's
    lowest balance per future (a path statistic, which daily percentiles alone can't give)."""
    daily = daily if daily is not None else daily_table(inputs, sim, buffer)
    n, H = sim.balance.shape
    W = inputs.horizon_weeks
    low = sim.balance.reshape(n, W, 7).min(axis=2)
    lp = np.percentile(low, PCTS, axis=0)
    rows = []
    for w, (start, stop) in enumerate(inputs.week_ranges()):
        days = daily[7 * w:7 * w + 7]
        last = days[-1]
        row = {"week": w + 1, "start": start.isoformat(), "end": stop.isoformat()}
        row.update({f"low_p{p}": round(float(lp[i, w]), 2) for i, p in enumerate(PCTS)})
        row.update({f"end_p{p}": last[f"p{p}"] for p in PCTS})
        worst = max(days, key=lambda r: (r["p_shortfall"], -r["p50"]))
        row.update({"expected_inflow": round(sum(r["expected_inflow"] for r in days), 2),
                    "expected_outflow": round(sum(r["expected_outflow"] for r in days), 2),
                    "p_negative": round(float((low[:, w] < 0).mean()), 4),
                    "p_shortfall": round(float((low[:, w] < -sim.credit_line).mean()), 4),
                    "p_below_buffer": round(float((low[:, w] < buffer).mean()), 4),
                    "max_daily_p_negative": max(r["p_negative"] for r in days),
                    "riskiest_day": worst["date"],
                    "events": [e for r in days for e in r["events"]]})
        rows.append(row)
    return rows


def riskiest_day(daily: list[dict]) -> dict | None:
    """Highest P(below the line); ties (within 0.5 pts) -> lowest median balance."""
    top = max(r["p_shortfall"] for r in daily)
    if top <= 0:
        return None
    tied = [r for r in daily if r["p_shortfall"] >= top - 0.005]
    return min(tied, key=lambda r: r["p50"])


def gap_profile(inputs: ForecastInputs, sim: SimOutput) -> dict:
    line = -sim.credit_line
    short = sim.shortfall
    if not short.any():
        return {"p_shortfall": 0.0, "depth_p50": None, "depth_p90": None, "days_below_p50": None,
                "days_below_p90": None, "first_negative_day_p50": None, "first_negative_date_p50": None}
    bal = sim.balance[short]
    depth = line - bal.min(axis=1)
    below = (bal < line).sum(axis=1)
    first = (bal < line).argmax(axis=1) + 1
    f50 = int(np.percentile(first, 50))
    return {"p_shortfall": round(float(short.mean()), 4),
            "depth_p50": round(float(np.percentile(depth, 50)), 2), "depth_p90": round(float(np.percentile(depth, 90)), 2),
            "days_below_p50": float(np.percentile(below, 50)), "days_below_p90": float(np.percentile(below, 90)),
            "first_negative_day_p50": f50, "first_negative_date_p50": (inputs.as_of + timedelta(days=f50)).isoformat(),
            "first_negative_day_p10": int(np.percentile(first, 10))}


def facility_needed(sim: SimOutput, target: float) -> float:
    """Total credit line L with P(min balance < -L) <= target."""
    return round(max(0.0, -float(np.quantile(sim.min_balance, target))), 2)


def cvar(sim: SimOutput, q: float = 0.05) -> float:
    m = np.sort(sim.min_balance)
    k = max(1, int(np.ceil(q * len(m))))
    return round(float(m[:k].mean()), 2)


def _p_after(balance: np.ndarray, delta: np.ndarray, line: float) -> tuple[float, float]:
    """(P(shortfall), expected shortfall $) after adding `delta` to every path."""
    m = (balance + delta).min(axis=1)
    return float((m < line).mean()), float(np.maximum(0.0, line - m).mean())


def expected_gap(sim: SimOutput) -> float:
    """Average (over ALL futures) of how far the lowest balance falls below the line; 0 if never."""
    return float(np.maximum(0.0, -sim.credit_line - sim.min_balance).mean())


def riskiest_week(weekly: list[dict]) -> int | None:
    """Highest P(shortfall); ties (within 0.5 pts, e.g. several weeks at ~100%) -> lowest median low."""
    top = max(r["p_shortfall"] for r in weekly)
    if top <= 0:
        return None
    tied = [r for r in weekly if r["p_shortfall"] >= top - 0.005]
    return min(tied, key=lambda r: r["low_p50"])["week"]


def drivers(inputs: ForecastInputs, sim: SimOutput, top: int = 5) -> tuple[list[dict], list[dict]]:
    """Paired (CRN) what-ifs on the SAME futures: no re-simulation needed, so they are cheap and stable."""
    n, H = sim.balance.shape
    t = np.arange(1, H + 1)[None, :]
    line = -sim.credit_line
    base = float(sim.shortfall.mean())
    base_gap = expected_gap(sim)
    inv_rows = []
    for inv in inputs.invoices:
        days = sim.invoice_days.get(inv.key)
        if days is None or inv.amount <= 0 or inv.forced_day is not None:
            continue
        got = sim.invoice_received[inv.key]
        new_day = max(inv.due_day, 1)
        if new_day > H:
            continue
        delta = inv.amount * (t >= new_day) - got[:, None] * (t >= days[:, None])
        p, gap = _p_after(sim.balance, delta, line)
        med = int(np.median(days))
        inv_rows.append({
            "invoice_id": inv.invoice_id, "invoice_number": inv.invoice_number, "customer_id": inv.customer_id,
            "customer": inv.customer_name, "amount": inv.amount, "kind": inv.kind,
            "due_date": inv.due_date(inputs.as_of).isoformat(),
            "expected_pay_date": (inputs.as_of + timedelta(days=med)).isoformat() if med <= H else "after horizon",
            "p_paid_in_horizon": round(float((days <= H).mean()), 3),
            "typical_days_late": L.quantile(inputs.config, inputs.models[inv.customer_id].pmf, 0.5)
            if inv.customer_id in inputs.models else None,
            "risk_reduction": round(base - p, 4), "expected_gap_reduction": round(base_gap - gap, 2)})
    inv_rows.sort(key=lambda r: (-r["risk_reduction"], -r["expected_gap_reduction"]))
    bill_rows = []
    for b in inputs.bills:
        d = max(b.day, 1)
        if d > H:
            continue
        p, gap = _p_after(sim.balance, b.amount * (t >= d), line)
        bill_rows.append({"bill_id": b.bill_id, "category": b.category, "description": b.description,
                          "supplier": b.supplier_name, "amount": round(b.amount, 2),
                          "pay_date": (inputs.as_of + timedelta(days=d)).isoformat(),
                          "is_movable": b.is_movable, "risk_reduction_if_absent": round(base - p, 4),
                          "expected_gap_reduction_if_absent": round(base_gap - gap, 2)})
    bill_rows.sort(key=lambda r: (-r["risk_reduction_if_absent"], -r["expected_gap_reduction_if_absent"]))
    return inv_rows[:top], bill_rows[:top]


def spare_cash(inputs: ForecastInputs, sim: SimOutput, target: float, weeks: tuple[int, int] = (10, 13)) -> dict:
    suffix_min = np.minimum.accumulate(sim.balance[:, ::-1], axis=1)[:, ::-1] + sim.credit_line
    safe = np.maximum(0.0, np.quantile(suffix_min, target, axis=0))       # (H,)
    out = {"definition": f"largest one-off spend on that day keeping P(balance below the line from then on) <= {target:.0%}",
           "by_week": []}
    for w in range(inputs.horizon_weeks):
        seg = safe[7 * w:7 * w + 7]
        k = int(seg.argmax())
        out["by_week"].append({"week": w + 1, "amount": round(float(seg[k]), 2),
                               "date": (inputs.as_of + timedelta(days=7 * w + k + 1)).isoformat()})
    lo, hi = weeks
    sel = [r for r in out["by_week"] if lo <= r["week"] <= hi]
    best_w = max(sel, key=lambda r: r["amount"])
    best_all = max(out["by_week"], key=lambda r: r["amount"])
    out.update({f"weeks_{lo}_{hi}_amount": best_w["amount"], f"weeks_{lo}_{hi}_date": best_w["date"],
                "best_amount": best_all["amount"], "best_date": best_all["date"]})
    return out


def daily_bands(inputs: ForecastInputs, sim: SimOutput, det: SimOutput | None) -> dict:
    p = np.percentile(sim.balance, (5, 25, 50, 75, 95), axis=0)
    return {"dates": [(inputs.as_of + timedelta(days=d)).isoformat() for d in range(1, sim.balance.shape[1] + 1)],
            **{f"p{q}": [round(float(x), 2) for x in p[i]] for i, q in enumerate((5, 25, 50, 75, 95))},
            "deterministic": [round(float(x), 2) for x in det.balance[0]] if det is not None else None,
            "markers": [{"date": (inputs.as_of + timedelta(days=max(b.day, 1))).isoformat(), "category": b.category,
                         "amount": round(b.amount, 2)}
                        for b in inputs.bills if b.category in ("wages", "hst", "rent", "payroll_remittance")
                        and max(b.day, 1) <= sim.balance.shape[1]]}


def deterministic_weekly(inputs: ForecastInputs, det: SimOutput) -> list[dict]:
    b = det.balance[0]
    return [{"week": w + 1, "end": round(float(b[7 * w + 6]), 2), "low": round(float(b[7 * w:7 * w + 7].min()), 2)}
            for w in range(inputs.horizon_weeks)]
