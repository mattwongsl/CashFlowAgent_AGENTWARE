"""Simple DETERMINISTIC 13-week cash projection, used to engineer and verify the demo gap.

This is NOT the Monte Carlo forecast (that comes later). Rules:
  * unpaid invoice (incl. drafts) arrives on due_date + that customer's avg lateness
    (0 for customers with no history, i.e. their stated terms); never earlier than tomorrow;
  * bill leaves on scheduled_pay_date (or due_date); never earlier than tomorrow;
  * "free fixes" = move movable bills that are scheduled before their due date to the due date.
Week w covers days TODAY+7(w-1)+1 .. TODAY+7w.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable

from seed import scenario as S


def _d(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def week_start(today: date, week: int) -> date:
    return today + timedelta(days=7 * (week - 1) + 1)


def week_of(today: date, day: date) -> int:
    """1-based forecast week for a future date (0 for today or earlier)."""
    delta = (day - today).days
    return 0 if delta <= 0 else (delta - 1) // 7 + 1


def expected_invoice_date(inv: dict[str, Any], avg_late: float | None, today: date) -> date:
    d = _d(inv["due_date"]) + timedelta(days=round(float(avg_late or 0)))
    return max(d, today + timedelta(days=1))


def bill_pay_date(bill: dict[str, Any], today: date, free_fixes: bool) -> date:
    due = _d(bill["due_date"])
    sched = _d(bill["scheduled_pay_date"]) if bill.get("scheduled_pay_date") else due
    if free_fixes and bill.get("is_movable", True) and sched < due:
        sched = due
    return max(sched, today + timedelta(days=1))


def project(today: date, opening_balance: float, invoices: Iterable[dict[str, Any]],
            bills: Iterable[dict[str, Any]], avg_late: dict[int, float | None],
            free_fixes: bool = False, weeks: int = S.HORIZON_WEEKS) -> list[dict[str, Any]]:
    """Weekly inflow/outflow/end-balance table for the next `weeks` weeks."""
    inflow = [0.0] * (weeks + 1)
    outflow = [0.0] * (weeks + 1)
    for inv in invoices:
        if inv.get("status") == "paid":
            continue
        outstanding = float(inv["amount"]) - float(inv.get("amount_paid") or 0)
        if outstanding <= 0:
            continue
        w = week_of(today, expected_invoice_date(inv, avg_late.get(inv["customer_id"]), today))
        if 1 <= w <= weeks:
            inflow[w] += outstanding
    for bill in bills:
        if bill.get("paid_date"):
            continue
        w = week_of(today, bill_pay_date(bill, today, free_fixes))
        if 1 <= w <= weeks:
            outflow[w] += float(bill["amount"])
    rows, bal = [], float(opening_balance)
    for w in range(1, weeks + 1):
        bal += inflow[w] - outflow[w]
        rows.append({"week": w, "start": week_start(today, w), "inflows": round(inflow[w], 2),
                     "outflows": round(outflow[w], 2), "end_balance": round(bal, 2)})
    return rows


def evaluate_gap(base: list[dict[str, Any]], fixed: list[dict[str, Any]]) -> dict[str, Any]:
    """Check the engineered story conditions. Returns metrics + list of problems (empty = OK)."""
    bal = [r["end_balance"] for r in base]
    fbal = [r["end_balance"] for r in fixed]
    neg = [r["week"] for r in base if r["end_balance"] < 0]
    first_neg = neg[0] if neg else None
    worst = min(base, key=lambda r: r["end_balance"])
    fworst = min(fixed, key=lambda r: r["end_balance"])
    last_neg = neg[-1] if neg else None
    recovery = (last_neg + 1) if last_neg else None
    s0, s1 = S.SURPLUS_WEEKS
    surplus_min = min(bal[s0 - 1:s1])
    problems = []
    if first_neg not in S.GAP_FIRST_NEGATIVE_WEEKS:
        problems.append(f"first negative week is {first_neg}, want one of {S.GAP_FIRST_NEGATIVE_WEEKS}")
    lo, hi = S.GAP_DEPTH_RANGE
    if not lo <= worst["end_balance"] <= hi:
        problems.append(f"worst balance {worst['end_balance']:,.0f} not in [{lo:,}, {hi:,}]")
    r0, r1 = S.RECOVERY_WEEK_RANGE
    if recovery is None or not r0 <= recovery <= r1:
        problems.append(f"recovers in week {recovery}, want {r0}-{r1}")
    if surplus_min < S.SURPLUS_MIN_BALANCE:
        problems.append(f"weeks {s0}-{s1} minimum {surplus_min:,.0f} < {S.SURPLUS_MIN_BALANCE:,}")
    if bal[-1] < S.SURPLUS_END_MIN:
        problems.append(f"week {len(bal)} balance {bal[-1]:,.0f} < {S.SURPLUS_END_MIN:,}")
    improvement = fworst["end_balance"] - worst["end_balance"]
    if improvement < S.FREE_FIX_MIN_IMPROVEMENT:
        problems.append(f"free fixes only improve worst week by {improvement:,.0f}")
    if fworst["end_balance"] >= 0:
        problems.append("free fixes close the gap entirely (agent would have nothing to compare)")
    return {"ok": not problems, "problems": problems, "first_negative_week": first_neg,
            "worst_week": worst["week"], "worst_balance": worst["end_balance"],
            "fixed_worst_week": fworst["week"], "fixed_worst_balance": fworst["end_balance"],
            "free_fix_improvement": round(improvement, 2), "recovery_week": recovery,
            "surplus_min": surplus_min, "end_balance": bal[-1], "fixed_end_balance": fbal[-1]}
