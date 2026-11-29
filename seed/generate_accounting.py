"""Generate the accounting mirror: customers, orders, invoices, bills, bank activity.

Pipeline (all in memory, deterministic given scenario.SEED):
  1. plan orders per customer (cadence, lateness, paid dates) + forced story orders
  2. plan bills (payroll, remittances, rent, HST, loan, suppliers, story bills)
  3. calibrate a revenue scale so TODAY's balance ≈ target and history never goes negative
  4. search the gap knobs (gap linerboard bill, near/far order book) until the deterministic
     13-week projection tells the story in scenario.py — or fail loudly
  5. finalise rows (ids, invoice numbers in date order, statuses, seed snapshots, bank rows)
"""
from __future__ import annotations

import random
import re
from datetime import date, timedelta
from typing import Any

from seed import products as P
from seed import scenario as S
from seed.projection import evaluate_gap, project

ONE = timedelta(days=1)
Row = dict[str, Any]


class SeedError(RuntimeError):
    """The scenario's conditions could not be met."""


# ----------------------------------------------------------------------------- date helpers

def day(offset: int) -> date:
    return S.TODAY + timedelta(days=offset)


def prev_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d -= ONE
    return d


def next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += ONE
    return d


def monthly_dates(start: date, end: date, dom: int) -> list[date]:
    """Every date with day-of-month `dom` (clipped to 28) in [start, end]."""
    dom = max(1, min(28, dom))
    y, m = start.year, start.month
    out = []
    while True:
        d = date(y, m, dom)
        if d > end:
            return out
        if d >= start:
            out.append(d)
        m += 1
        if m > 12:
            y, m = y + 1, 1


def shift_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, 28))


def ship_date(d: date) -> date:
    """Weekday ship date, moved before the plant's holiday shutdown."""
    (m0, d0), (m1, d1) = S.HOLIDAY_SHUTDOWN
    if (d.month, d.day) >= (m0, d0):
        d = date(d.year, m0, d0) - ONE
    elif (d.month, d.day) <= (m1, d1):
        d = date(d.year - 1, m0, d0) - ONE
    return prev_weekday(d)


def settle_date(d: date, method: str) -> date:
    """When money actually lands, by payment method (portal runs settle on Thursdays)."""
    if method == "vendor_portal":
        return d + timedelta(days=(3 - d.weekday()) % 7)
    return next_weekday(d)


def sample_lateness(rng: random.Random, mixture: list[tuple[float, float, float]]) -> int:
    weights = [w for w, _, _ in mixture]
    _, mean, std = rng.choices(mixture, weights=weights)[0]
    return int(round(rng.gauss(mean, std))) if std else int(mean)


# ----------------------------------------------------------------------------- master data

def build_customers() -> list[Row]:
    rows = []
    for i, c in enumerate(S.CUSTOMERS, start=1):
        rows.append({
            "id": i, "key": c["key"], "name": c["name"], "segment": c["segment"],
            "contact_name": c["contact"][0], "contact_title": c["contact"][1],
            "email": c["email"], "ap_email": c["ap_email"], "email_domain": c["domain"],
            "vendor_number": c["vendor_number"], "payment_terms_days": c["terms"],
            "payment_method": c["method"], "company_number": c["company_number"],
            "is_large_company": c["large"], "payment_profile": c["profile"],
        })
    return rows


def build_suppliers() -> list[Row]:
    return [{"id": i, "key": s["key"], "name": s["name"], "contact_name": s["contact"],
             "email": s["email"], "email_domain": s["email"].split("@")[1], "category": s["category"],
             "payment_terms_days": s["terms"]} for i, s in enumerate(S.SUPPLIERS, start=1)]


def build_credit_facilities() -> list[Row]:
    return [{"id": i, **f} for i, f in enumerate(S.CREDIT_FACILITIES, start=1)]


# ----------------------------------------------------------------------------- orders

def _plan_order(rng: random.Random, c: dict[str, Any], cid: int, offset: int,
                forced: dict[str, Any] | None) -> Row:
    issued = ship_date(day(offset))
    due = issued + timedelta(days=c["terms"])
    lead = rng.randint(8, 21)
    late = sample_lateness(rng, c["lateness"])
    base = 0.0
    if c["order_subtotal"]:
        base = rng.uniform(*c["order_subtotal"])
        base *= S.MONTH_SEASONALITY.get(issued.month, 1.0) * c.get("seasonal", {}).get(issued.month, 1.0)
    paid = None
    if issued <= S.TODAY and not forced:
        cand = settle_date(max(due + timedelta(days=late), issued + timedelta(days=3)), c["method"])
        if cand <= S.TODAY:
            paid = cand
    return {"customer_key": c["key"], "customer_id": cid, "issued_date": issued, "due_date": due,
            "order_date": issued - timedelta(days=lead), "days_late": late, "paid_date": paid,
            "base_subtotal": base, "forced": forced, "tag": forced["tag"] if forced else None,
            "is_draft": issued > S.TODAY, "rng_key": f"{S.SEED}:{c['key']}:{issued.isoformat()}:{offset}"}


def plan_orders(rng: random.Random) -> list[Row]:
    """Order/invoice skeletons for every customer (amounts are filled in later)."""
    plans: list[Row] = []
    for cid, c in enumerate(S.CUSTOMERS, start=1):
        story = S.STORY_ORDERS.get(c["key"], {})
        forced = story.get("orders", [])
        window = story.get("clear_window")
        natural: list[int] = []
        if c["cadence"]:
            lo, hi = c["cadence"]
            d = -S.HISTORY_DAYS - 75 + rng.randint(0, hi)
            while d <= S.ORDER_BOOK_DAYS:
                natural.append(d)
                f = c.get("seasonal_cadence", {}).get(day(d).month, 1.0)
                d += max(5, round(rng.randint(lo, hi) * f))
        for d in natural:
            if window and window[0] <= d <= window[1]:
                continue
            if any(abs(d - f["issued"]) <= 4 for f in forced):
                continue
            plans.append(_plan_order(rng, c, cid, d, None))
        for f in forced:
            plans.append(_plan_order(rng, c, cid, f["issued"], f))
    start = day(-S.HISTORY_DAYS)
    plans = [p for p in plans if p["paid_date"] is None or p["paid_date"] >= start]
    plans.sort(key=lambda p: (p["issued_date"], p["customer_id"]))
    _smooth_monthly_revenue(plans)
    return plans


def _smooth_monthly_revenue(plans: list[Row]) -> None:
    """Damp month-to-month lumpiness from random cadences (keeps seasonality + order-size noise).

    Each complete month's natural order value is pulled toward the median month, so the bank
    history has believable swings rather than six-figure random ones. Partial months at the
    edges (lead-in, end of the order book) are left alone.
    """
    first_ok = day(-S.HISTORY_DAYS - 75 + 50)
    last_ok = day(S.ORDER_BOOK_DAYS)
    month_total: dict[tuple[int, int], float] = {}
    for p in plans:
        d = p["issued_date"]
        m_start = date(d.year, d.month, 1)
        m_end = date(d.year + (d.month == 12), d.month % 12 + 1, 1) - ONE
        if not p["forced"] and m_start >= first_ok and m_end <= last_ok:
            k = (d.year, d.month)
            month_total[k] = month_total.get(k, 0.0) + p["base_subtotal"]
    if not month_total:
        return
    totals = sorted(month_total.values())
    typical = totals[len(totals) // 2]
    for p in plans:
        k = (p["issued_date"].year, p["issued_date"].month)
        if p["forced"] or k not in month_total:
            continue
        target = typical * S.MONTH_SEASONALITY.get(k[1], 1.0)
        p["base_subtotal"] *= max(0.7, min(1.4, target / month_total[k]))


def build_amounts(plan: Row, products: list[Row], mult: float) -> tuple[list[Row], float, float, float]:
    """Invoice lines + subtotal/HST/total for one plan (deterministic per plan)."""
    c = next(x for x in S.CUSTOMERS if x["key"] == plan["customer_key"])
    rng = random.Random(plan["rng_key"])
    forced = plan["forced"] or {}
    if forced.get("fixed_lines"):
        lines = P.build_lines(rng, products, c, 0, fixed_lines=forced["fixed_lines"])
    elif forced.get("total"):
        lines = P.build_lines(rng, products, c, forced["total"] / (1 + S.HST_RATE))
        P.scale_lines_to_total(lines, forced["total"], S.HST_RATE)
    else:
        lines = P.build_lines(rng, products, c, plan["base_subtotal"] * mult)
    subtotal = round(sum(l["line_total"] for l in lines), 2)
    hst = round(subtotal * S.HST_RATE, 2)
    return lines, subtotal, hst, round(subtotal + hst, 2)


def order_multiplier(plan: Row, scale: float, near: float, far: float, open_factor: float) -> float:
    """Size multiplier: paid history = scale; still-unpaid invoices also × open_factor;
    order-book drafts × near/far (holiday slowdown / new-year pickup)."""
    if plan["is_draft"]:
        ahead = (plan["issued_date"] - S.TODAY).days
        return scale * (near if ahead <= S.NEAR_BOOK_DAYS else far)
    if plan["paid_date"] is None:
        return scale * open_factor
    return scale


def _in_group(plan: Row, only: str | None) -> bool:
    if only is None:
        return True
    group = "drafts" if plan["is_draft"] else ("paid" if plan["paid_date"] else "open")
    return group == only


def apply_amounts(plans: list[Row], products: list[Row], scale: float, near: float = 1.0, far: float = 1.0,
                  open_factor: float = 1.0, only: str | None = None) -> None:
    """Fill amounts into plans in place. `only` = 'paid' | 'open' | 'drafts' | None (all).

    Paid invoices drive the bank history; open invoices and drafts only affect the forecast,
    so the gap can be tuned without disturbing the calibrated history.
    """
    for p in plans:
        if not _in_group(p, only):
            continue
        lines, sub, hst, amt = build_amounts(p, products, order_multiplier(p, scale, near, far, open_factor))
        p.update(lines=lines, subtotal=sub, hst=hst, amount=amt,
                 amount_paid=amt if p["paid_date"] else 0.0)
    if only in (None, "paid"):
        _apply_short_pay(plans)


def _apply_short_pay(plans: list[Row]) -> None:
    sp = S.SHORT_PAY
    cands: list[Row] = []
    for widen in (0, 10, 20):                     # widen the window if the cadence missed it
        lo, hi = day(sp["paid_window"][0] - widen), day(sp["paid_window"][1] + min(widen, 8))
        cands = [p for p in plans if p["customer_key"] == sp["customer"] and p["paid_date"]
                 and lo <= p["paid_date"] <= hi and not p["forced"]]
        if cands:
            break
    if not cands:
        raise SeedError("No candidate invoice for the historic short-payment story.")
    p = cands[-1]
    main = max(p["lines"], key=lambda l: l["line_total"])
    disputed = round(main["line_total"] * sp["fraction"] * (1 + S.HST_RATE), 2)
    p["short_pay"] = disputed
    p["amount_paid"] = round(p["amount"] - disputed, 2)
    p["tag"] = p["tag"] or "pawsome_short_pay"


# ----------------------------------------------------------------------------- bills

def _bill(category: str, amount: float, bill_date: date, due: date, *, supplier: Row | None = None,
          description: str = "", recurring: bool = False, movable: bool = True,
          scheduled: date | None = None, kind: str | None = None, bank: str = "") -> Row:
    return {"supplier_id": supplier["id"] if supplier else None,
            "supplier_key": supplier["key"] if supplier else None, "category": category,
            "description": description, "amount": round(amount, 2), "bill_date": bill_date,
            "due_date": due, "scheduled_pay_date": scheduled, "is_recurring": recurring,
            "is_movable": movable, "kind": kind, "bank": bank}


def plan_bills(rng: random.Random, suppliers: list[Row]) -> list[Row]:
    """All bills from 12 months ago to the end of the horizon (gap bill amount set later)."""
    anchor = S.gap_anchor()
    sup = {s["key"]: s for s in suppliers}
    cfg = {s["key"]: s for s in S.SUPPLIERS}
    start, end = day(-S.HISTORY_DAYS - 70), day(7 * S.HORIZON_WEEKS)
    bills: list[Row] = []

    # payroll: fortnightly Fridays, one of them in the gap week
    wk_start = S.TODAY + timedelta(days=((anchor - S.TODAY).days - 1) // 7 * 7 + 1)
    fri = wk_start + timedelta(days=(4 - wk_start.weekday()) % 7)
    d = fri
    while d - timedelta(days=14) >= start:
        d -= timedelta(days=14)
    while d <= end:
        amt = rng.gauss(S.PAYROLL["amount_mean"], S.PAYROLL["amount_std"])
        pay = d
        while (pay.month, pay.day) in ((12, 25), (12, 26), (1, 1)) or pay.weekday() >= 5:
            pay -= ONE
        bills.append(_bill("wages", amt, pay, pay, description=f"Payroll – net pay, period ending {d:%b %d}",
                           recurring=True, movable=False, kind="payroll", bank=S.PAYROLL["bank"]))
        d += timedelta(days=14)

    for d in monthly_dates(start, end, anchor.day):
        amt = rng.gauss(S.PAYROLL_REMITTANCE["amount_mean"], S.PAYROLL_REMITTANCE["amount_std"])
        prior = shift_months(d, -1)
        bills.append(_bill("payroll_remittance", amt, d - timedelta(days=20), d, recurring=True, movable=False,
                           description=f"CRA payroll source deductions – {prior:%B %Y}",
                           bank=S.PAYROLL_REMITTANCE["bank"]))
    for d in monthly_dates(start, end, S.RENT["day"]):
        bills.append(_bill("rent", S.RENT["amount"], d - timedelta(days=10), d, recurring=True, movable=False,
                           description=f"Rent – 455 Trillium Dr Unit 7 ({S.RENT['landlord']}) – {d:%B %Y}",
                           bank=S.RENT["bank"]))
    for k in range(0, 6):
        d = shift_months(anchor, -3 * k) if k else anchor
        if d < start:
            break
        amt = S.HST_REMITTANCE["gap_amount"] if k == 0 else rng.gauss(
            S.HST_REMITTANCE["amount_mean"], S.HST_REMITTANCE["amount_std"])
        q_end = shift_months(d, -1)
        bills.append(_bill("hst", amt, d - timedelta(days=30), d, recurring=True, movable=False,
                           description=f"HST net remittance – quarter ending {q_end:%b %Y}",
                           kind="hst_gap" if k == 0 else None, bank=S.HST_REMITTANCE["bank"]))
    loan_dom = (anchor.day + S.LOAN["day_offset_from_anchor"] - 1) % 28 + 1
    for d in monthly_dates(start, end, loan_dom):
        bills.append(_bill("loan", S.LOAN["amount"], d - timedelta(days=15), d, recurring=True, movable=False,
                           description=S.LOAN["description"], bank=S.LOAN["bank"]))

    for key, c in cfg.items():
        s = sup[key]
        if c.get("monthly_day"):
            for bd in monthly_dates(start, end, c["monthly_day"]):
                amt = rng.uniform(*c["amount"])
                if c.get("winter_factor") and bd.month in (11, 12, 1, 2, 3):
                    amt *= c["winter_factor"]
                bills.append(_bill(c["bill_category"], amt, bd, bd + timedelta(days=c["terms"]), supplier=s,
                                   description=f"{s['name']} – {bd:%B %Y} statement", recurring=True,
                                   bank=c["bank"]))
        else:
            bd = start + timedelta(days=rng.randint(0, c["every"][1]))
            while bd <= S.TODAY:
                amt = rng.uniform(*c["amount"])
                bills.append(_bill(c["bill_category"], amt, bd, bd + timedelta(days=c["terms"]), supplier=s,
                                   description=_supplier_desc(rng, c), bank=c["bank"]))
                bd += timedelta(days=rng.randint(*c["every"]))

    dip = S.HISTORY_DIP_EVENT
    dd = prev_weekday(day(dip["day"]))
    bills.append(_bill("maintenance", dip["amount"], dd - timedelta(days=30), dd, supplier=sup[dip["supplier"]],
                       description=dip["description"], bank=cfg[dip["supplier"]]["bank"], kind="dip"))

    if S.MODE != "story":                         # healthy baseline: no engineered gap bills
        return _settle_bills(rng, bills)
    g = S.GAP_LINERBOARD
    gdue = prev_weekday(anchor + ONE)
    bills.append(_bill("raw_materials", 0.0, day(-3), gdue, supplier=sup[g["supplier"]],
                       description=g["description"], kind="gap_linerboard", bank=cfg[g["supplier"]]["bank"]))
    for e in S.EARLY_BILLS:
        c = cfg[e["supplier"]]
        due = prev_weekday(anchor + timedelta(days=e["due_after_anchor"]))
        bd = min(due - timedelta(days=c["terms"]), day(-1))
        sched = prev_weekday(due - timedelta(days=e["early_by"]))
        bills.append(_bill(c["bill_category"], e["amount"], bd, due, supplier=sup[e["supplier"]],
                           description=e["description"], scheduled=sched, kind="early", bank=c["bank"]))
    return _settle_bills(rng, bills)


def _supplier_desc(rng: random.Random, c: dict[str, Any]) -> str:
    cat = c["category"]
    if cat == "linerboard":
        return rng.choice([
            f"Corrugated sheets {rng.choice(['32ECT C-flute', '44ECT C-flute', '32ECT B-flute', 'E-flute white'])}, "
            f"{rng.randint(12, 36)} skids",
            f"Kraft linerboard {rng.choice(['35lb', '42lb', '56lb'])}, {rng.randint(8, 24)} rolls",
            f"Medium {rng.choice(['23lb', '26lb'])} + white-top liner, {rng.randint(10, 22)} rolls"])
    return {
        "ink": rng.choice(["Water-based flexo ink – process colours", "PMS spot inks (186, 293, 7547)",
                           "Ink + anilox cleaner"]),
        "adhesive": rng.choice(["Corrugating starch adhesive, 4 totes", "PVA glue for folder-gluer, 6 pails"]),
        "tooling": rng.choice(["Rotary cutting die – custom mailer", "Flexo plate set (2-colour)",
                               "Flat-bed die – display tray", "Photopolymer plates, 4-colour"]),
        "freight": "LTL freight – outbound deliveries, 2-week statement",
        "pallets": f"GMA 48x40 pallets x {rng.randint(60, 180)}",
        "maintenance": rng.choice(["Preventive maintenance – corrugator", "Slotter knife replacement",
                                   "Boiler inspection and service", "Die-cutter anvil cover replacement"]),
    }.get(cat, cat)


def _settle_bills(rng: random.Random, bills: list[Row]) -> list[Row]:
    """Set scheduled/paid dates and drop bills outside the window / not yet received."""
    habit = random.Random(S.SEED + 3)              # separate stream: story mode stays byte-identical
    out = []
    for b in bills:
        if b["scheduled_pay_date"] is None:
            if b["is_movable"]:                   # supplier terms: weekend due dates roll to Monday
                b["due_date"] = next_weekday(b["due_date"])
            sched = prev_weekday(b["due_date"])
            if b["due_date"] <= S.TODAY and b["is_movable"] and rng.random() < 0.2:
                sched = prev_weekday(sched - timedelta(days=rng.randint(1, 3)))
            elif (S.MODE != "story" and b["is_movable"] and b["due_date"] > S.TODAY and b["bill_date"] <= S.TODAY
                  and habit.random() < S.EARLY_PAY_HABIT["share"]):
                early = prev_weekday(sched - timedelta(days=habit.randint(*S.EARLY_PAY_HABIT["days_early"])))
                sched = max(early, next_weekday(S.TODAY + ONE)) if early > S.TODAY else sched
            b["scheduled_pay_date"] = sched
        b["paid_date"] = b["scheduled_pay_date"] if b["scheduled_pay_date"] <= S.TODAY else None
        if b["paid_date"] and b["paid_date"] < day(-S.HISTORY_DAYS):
            continue
        if not b["paid_date"]:
            if b["due_date"] > day(7 * S.HORIZON_WEEKS):
                continue
            if b["bill_date"] > S.TODAY and not b["is_recurring"]:
                continue
        out.append(b)
    return out


# ----------------------------------------------------------------------------- bank

def _bank_name(name: str) -> str:
    return re.sub(r"[^A-Z0-9 &]", "", name.upper()).replace("  ", " ").strip()


def invoice_bank_desc(rng: random.Random, c: dict[str, Any]) -> str:
    name = _bank_name(c["name"])
    method = c["method"]
    if method == "vendor_portal":
        return f"EFT CREDIT {name} AP PMT"[:44]
    if method == "cheque":
        return rng.choice(["MOBILE CHQ DEPOSIT", "BRANCH DEPOSIT - CHQ", "REMOTE DEPOSIT CHQ"])
    if method == "credit_card":
        return "CARD SETTLEMENT NB MERCHANT SVCS"
    return f"EFT CREDIT {name}"[:44]


def misc_transactions(rng: random.Random) -> list[Row]:
    m = S.MISC_BANK
    out: list[Row] = []
    start = day(-S.HISTORY_DAYS)
    for d in monthly_dates(start, S.TODAY, 28):
        last = prev_weekday(date(d.year, d.month, 28))
        out.append({"date": last, "amount": -m["monthly_fee"], "description": "MONTHLY ACCOUNT FEE"})
        out.append({"date": last, "amount": -25.00, "description": "OD STANDBY FEE"})
        for _ in range(rng.randint(*m["card_per_month"])):
            cd = prev_weekday(date(d.year, d.month, rng.randint(1, 27)))
            if start <= cd <= S.TODAY:
                out.append({"date": cd, "amount": -round(rng.uniform(*m["card_amount"]), 2),
                            "description": f"VISA BUS PURCHASE {rng.choice(m['card_merchants'])}"})
    return [t for t in out if start <= t["date"] <= S.TODAY]


def daily_net(plans: list[Row], bills: list[Row], misc: list[Row]) -> list[float]:
    """Net cash per day for days -HISTORY_DAYS..0 (index 0 = first history day)."""
    n = S.HISTORY_DAYS + 1
    start = day(-S.HISTORY_DAYS)
    net = [0.0] * n
    for p in plans:
        if p["paid_date"] and p["paid_date"] >= start:
            net[(p["paid_date"] - start).days] += p["amount_paid"]
    for b in bills:
        if b["paid_date"] and b["paid_date"] >= start:
            net[(b["paid_date"] - start).days] -= b["amount"]
    for t in misc:
        net[(t["date"] - start).days] += t["amount"]
    return net


def _draw_day_indexes(bills: list[Row]) -> set[int]:
    """Days the owner may take a dividend: payroll Fridays and the last weekday of each month."""
    start = day(-S.HISTORY_DAYS)
    out = {(b["due_date"] - start).days for b in bills
           if b["category"] == "wages" and start <= b["due_date"] <= S.TODAY}
    for d in monthly_dates(start, S.TODAY, 28):
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        last = prev_weekday(nxt - ONE)
        if start <= last <= S.TODAY:
            out.add((last - start).days)
    return out


def simulate_history(plans: list[Row], bills: list[Row], misc: list[Row], opening: float,
                     ceiling: float | None) -> dict[str, Any]:
    """Day-by-day bank history with the owner's cash management.

    * receipts and misc transactions land on their dates;
    * non-movable bills (payroll, CRA, rent, loan) are always paid on schedule;
    * movable supplier bills are stretched (paid later, up to STRETCH_MAX_DAYS) while paying
      them would push cash below STRETCH_FLOOR;
    * on payroll Fridays and at month-end, cash above `ceiling` is taken out as an owner dividend;
    * if cash would still go below OWNER_LOAN.floor, the owner lends the company money (rare).
    Returns {"path", "draws": [(day_idx, amount)], "loans": [(day_idx, amount)],
             "paid": {bill_index: day_idx | None}}.
    """
    start = day(-S.HISTORY_DAYS)
    n = S.HISTORY_DAYS + 1
    flows = [0.0] * n
    for p in plans:
        if p["paid_date"] and p["paid_date"] >= start:
            flows[(p["paid_date"] - start).days] += p["amount_paid"]
    for t in misc:
        flows[(t["date"] - start).days] += t["amount"]
    due_on: dict[int, list[int]] = {}
    for idx, b in enumerate(bills):
        if b["paid_date"] and b["paid_date"] >= start:
            due_on.setdefault((b["paid_date"] - start).days, []).append(idx)
    month_ends = _draw_day_indexes(bills)
    ceiling = float("inf") if ceiling is None else ceiling
    reset = ceiling * S.OWNER_DRAW["reset_fraction"]
    bal, path, draws, loans, paid, pending = opening, [], [], [], {}, []
    for k in range(n):
        bal += flows[k]
        weekday = (start + timedelta(days=k)).weekday() < 5
        queue = pending + [(idx, k) for idx in due_on.get(k, [])]
        queue.sort(key=lambda q: (bills[q[0]]["is_movable"], q[1]))
        pending = []
        for idx, orig in queue:
            b = bills[idx]
            must = not b["is_movable"] or k - orig >= S.STRETCH_MAX_DAYS
            if weekday and (must or bal - b["amount"] >= S.STRETCH_FLOOR):
                bal -= b["amount"]
                paid[idx] = k
            else:
                pending.append((idx, orig))
        if bal < S.OWNER_LOAN["floor"]:
            step = S.OWNER_LOAN["step"]
            amt = float(step * (int((S.OWNER_LOAN["floor"] - bal) // step) + 1))
            bal += amt
            loans.append((k, amt))
        if k in month_ends and bal > ceiling:
            amt = float(int((bal - reset) / 5000) * 5000)
            if amt > 0:
                bal -= amt
                draws.append((k, amt))
        path.append(bal)
    for idx, _ in pending:
        paid[idx] = None            # still unpaid today (stretched past due)
    return {"path": path, "draws": draws, "loans": loans, "paid": paid}


def _final_draw(path: list[float]) -> tuple[int, float] | None:
    """A recent dividend (2–5 days ago) that brings today's balance to TARGET_TODAY_BALANCE.

    Returns (day_idx, amount) or None if no draw is needed / possible without breaking the floor.
    """
    excess = path[-1] - S.TARGET_TODAY_BALANCE
    if excess < 3000:
        return None
    amt = float(int(excess / 1000) * 1000)
    start = day(-S.HISTORY_DAYS)
    for back in range(2, 6):
        k = len(path) - 1 - back
        if (start + timedelta(days=k)).weekday() < 5:
            if min(path[k:]) - amt >= S.HISTORY_MIN_BALANCE_RANGE[0]:
                return k, amt
            return None
    return None


def calibrate_history(plans: list[Row], products: list[Row], bills: list[Row],
                      misc: list[Row]) -> tuple[float, float, list[Row]]:
    """Choose revenue scale, opening balance and owner-draw ceiling for a believable history.

    Conditions: lowest day in HISTORY_MIN_BALANCE_RANGE (never negative), today's balance in
    TODAY_BALANCE_RANGE (a final recent dividend trims it to the target). Shareholder loans are a
    last resort, only used if no loan-free history exists. Applies the simulated (stretched) bill
    payment dates in place and returns (scale, opening, owner draw/loan transactions).
    """
    g = S.CALIBRATION_GRID
    best: dict[bool, tuple] = {}
    for scale in g["scale"]:
        apply_amounts(plans, products, scale, only="paid")
        for opening in g["opening"]:
            for ceiling in g["ceiling"]:
                sim = simulate_history(plans, bills, misc, opening, ceiling)
                path = sim["path"]
                final = _final_draw(path)
                today_bal = path[-1] - (final[1] if final else 0)
                low = min(path[:final[0]] + [x - final[1] for x in path[final[0]:]]) if final else min(path)
                if not (S.TODAY_BALANCE_RANGE[0] <= today_bal <= S.TODAY_BALANCE_RANGE[1]):
                    continue
                if not (S.HISTORY_MIN_BALANCE_RANGE[0] <= low <= S.HISTORY_MIN_BALANCE_RANGE[1]):
                    continue
                stretched_unpaid = sum(1 for v in sim["paid"].values() if v is None)
                if S.OPERATING_MARGIN_TARGET is not None:          # healthy: profitable, steady
                    margin = _operating_margin(plans, opening, path, sim)
                    score = (abs(margin - S.OPERATING_MARGIN_TARGET) * 400
                             + abs(today_bal - S.TARGET_TODAY_BALANCE) / 4000
                             + abs(low - S.HISTORY_MIN_BALANCE_TARGET) / 8000
                             + abs(opening - S.OPENING_BALANCE_TARGET) / 40000
                             + (final[1] if final else 0) / 40000
                             + 3 * stretched_unpaid + 50 * len(sim["loans"]))
                    has_loans = bool(sim["loans"])
                    if has_loans not in best or score < best[has_loans][0]:
                        best[has_loans] = (score, scale, opening, ceiling)
                    continue
                score = (abs(today_bal - S.TARGET_TODAY_BALANCE) / 1000
                         + abs(low - S.HISTORY_MIN_BALANCE_TARGET) / 2000
                         + abs(opening - S.OPENING_BALANCE_TARGET) / 20000
                         + sum(a for _, a in sim["draws"]) / 20000          # thin margins, few dividends
                         + (final[1] if final else 0) / 15000
                         + (scale - 1.0) * 15                               # prefer thin margins
                         + 3 * stretched_unpaid + 20 * len(sim["loans"]))
                has_loans = bool(sim["loans"])
                if has_loans not in best or score < best[has_loans][0]:
                    best[has_loans] = (score, scale, opening, ceiling)
    if not best:
        raise SeedError("Could not calibrate the bank history (today's balance / never negative). "
                        "Widen CALIBRATION_GRID or adjust order sizes and costs in scenario.py.")
    _, scale, opening, ceiling = best.get(False) or best[True]
    apply_amounts(plans, products, scale, only="paid")
    sim = simulate_history(plans, bills, misc, opening, ceiling)
    final = _final_draw(sim["path"])
    if final:
        sim["draws"].append(final)
    start = day(-S.HISTORY_DAYS)
    for idx, k in sim["paid"].items():
        bills[idx]["paid_date"] = None if k is None else start + timedelta(days=k)
    rows = [{"date": start + timedelta(days=k), "amount": -a, "description": S.OWNER_DRAW["bank"]}
            for k, a in sim["draws"]]
    rows += [{"date": start + timedelta(days=k), "amount": a, "description": S.OWNER_LOAN["bank"]}
             for k, a in sim["loans"]]
    return scale, opening, rows


def _operating_margin(plans: list[Row], opening: float, path: list[float], sim: dict) -> float:
    """Cash generated over the history year before owner dividends/loans, as a share of sales received."""
    start = day(-S.HISTORY_DAYS)
    revenue = sum(p.get("amount_paid") or 0.0 for p in plans if p["paid_date"] and start <= p["paid_date"] <= S.TODAY)
    net = path[-1] - opening + sum(a for _, a in sim["draws"]) - sum(a for _, a in sim["loans"])
    return net / revenue if revenue else 0.0


# ----------------------------------------------------------------------------- gap tuning

def avg_lateness(plans: list[Row]) -> dict[int, float | None]:
    by: dict[int, list[int]] = {}
    for p in plans:
        if p["paid_date"] and not p.get("short_pay"):
            by.setdefault(p["customer_id"], []).append((p["paid_date"] - p["due_date"]).days)
    return {cid: round(sum(v) / len(v), 2) for cid, v in by.items()}


def tune_gap(plans: list[Row], products: list[Row], bills: list[Row], scale: float,
             today_balance: float) -> dict[str, Any]:
    """Search the forecast knobs; set the chosen ones in place.

    Knobs (none of them touch the bank history): size of still-unpaid invoices (open_factor,
    tried from 1.0 downward), the order book (near/far) and the gap linerboard bill.
    Raises SeedError if nothing satisfies the story in scenario.py.
    """
    late = avg_lateness(plans)
    gap_bill = next(b for b in bills if b["kind"] == "gap_linerboard")
    early = [b for b in bills if b["kind"] == "early"]
    early_base = [(b["due_date"], b["scheduled_pay_date"]) for b in early]

    def shift_early(days: int) -> None:
        for b, (due, sched) in zip(early, early_base):
            b["due_date"] = prev_weekday(due + timedelta(days=days))
            b["scheduled_pay_date"] = prev_weekday(sched + timedelta(days=days))

    closest: tuple[float, dict[str, Any]] | None = None
    best: tuple[float, dict[str, Any]] | None = None
    first_ok: float | None = None
    for open_factor, shift in [(f, sh) for f in S.TUNE_OPEN_AR for sh in S.TUNE_EARLY_SHIFT]:
        if first_ok is not None and open_factor < first_ok - 0.051:
            break                     # looked one step below the first workable size; stop
        shift_early(shift)
        apply_amounts(plans, products, scale, open_factor=open_factor, only="open")
        for near in S.TUNE_NEAR_BOOK:
            for far in S.TUNE_FAR_BOOK:
                apply_amounts(plans, products, scale, near, far, only="drafts")
                open_inv = [{"customer_id": p["customer_id"], "amount": p["amount"],
                             "amount_paid": p["amount_paid"], "due_date": p["due_date"], "status": "open"}
                            for p in plans if not p["paid_date"] or p.get("short_pay")]
                for amt in S.TUNE_GAP_LINERBOARD:
                    gap_bill["amount"] = float(amt)
                    base = project(S.TODAY, today_balance, open_inv, bills, late)
                    fixed = project(S.TODAY, today_balance, open_inv, bills, late, free_fixes=True)
                    ev = evaluate_gap(base, fixed)
                    score = abs(ev["worst_balance"] - S.GAP_DEPTH_TARGET) / 1000
                    score += 0 if ev["recovery_week"] in (9, 10) else 8
                    score += 0 if ev["first_negative_week"] == 5 else 2
                    score += abs(near - 0.6) * 5 + abs(far - 1.0) * 5        # prefer a normal order book
                    score += max(0.0, ev["fixed_worst_balance"] - S.FREE_FIX_RESIDUAL_TARGET) / 1000  # real residual gap
                    score += (1.0 - open_factor) * 40 + shift / 7                   # prefer typical sizes
                    if ev["recovery_week"] and ev["first_negative_week"]:
                        trough = base[ev["first_negative_week"] - 1:ev["recovery_week"] - 1]
                        score += 3 * sum(1 for r in trough if r["end_balance"] >= 0)   # continuous trough
                    cand = {"open_factor": open_factor, "early_shift": shift, "near": near, "far": far, "gap_bill": amt,
                            "eval": ev, "base": base, "fixed": fixed}
                    if ev["ok"] and (best is None or score < best[0]):
                        best = (score, cand)
                    miss = len(ev["problems"]) * 100 + score
                    if closest is None or miss < closest[0]:
                        closest = (miss, cand)
        if best is not None and first_ok is None:
            first_ok = open_factor
    if best is not None:
        chosen = best[1]
        shift_early(chosen["early_shift"])
        apply_amounts(plans, products, scale, open_factor=chosen["open_factor"], only="open")
        apply_amounts(plans, products, scale, chosen["near"], chosen["far"], only="drafts")
        gap_bill["amount"] = float(chosen["gap_bill"])
        return chosen
    shift_early(0)
    c = closest[1] if closest else {}
    raise SeedError("Could not engineer the cash gap. Closest attempt (open_factor="
                    f"{c.get('open_factor')}, near={c.get('near')}, far={c.get('far')}, "
                    f"gap bill={c.get('gap_bill')}): " + "; ".join(c.get("eval", {}).get("problems", []))
                    + "\n  week-end balances (k): " + str([round(r["end_balance"] / 1000) for r in c.get("base", [])])
                    + "\n  after free fixes (k):  " + str([round(r["end_balance"] / 1000) for r in c.get("fixed", [])]))


# ----------------------------------------------------------------------------- finalise rows

PO_STATUS_BY_DAYS = [(7, "in_production"), (21, "approved"), (10 ** 6, "proof_sent")]


def _po_number(c: dict[str, Any], n: int, d: date) -> str:
    return c["po"].format(n=n, yy=f"{d.year % 100:02d}")


def finalise(plans: list[Row], bills: list[Row], misc: list[Row], customers: list[Row],
             opening: float, rng: random.Random) -> dict[str, list[Row]]:
    cfg = {c["key"]: c for c in S.CUSTOMERS}
    plans.sort(key=lambda p: (p["issued_date"], p["customer_id"], p["rng_key"]))
    po_counter = {c["key"]: c["po_start"] for c in S.CUSTOMERS}
    pos, invoices, lines = [], [], []
    for i, p in enumerate(plans, start=1):
        c = cfg[p["customer_key"]]
        po_counter[c["key"]] += rng.randint(1, 9) if c["key"] in ("freshmart", "pawsome", "ocd") else 1
        ahead = (p["issued_date"] - S.TODAY).days
        po_status = "invoiced" if not p["is_draft"] else next(s for lim, s in PO_STATUS_BY_DAYS if ahead <= lim)
        pos.append({"id": i, "po_number": _po_number(c, po_counter[c["key"]], p["order_date"]),
                    "customer_id": p["customer_id"], "order_date": p["order_date"],
                    "requested_ship_date": p["issued_date"], "status": po_status})
        if p["is_draft"]:
            status = "draft"
        elif p.get("short_pay"):
            status = "partially_paid"
        elif p["paid_date"]:
            status = "paid"
        elif (p["forced"] or {}).get("status"):
            status = p["forced"]["status"]
        else:
            status = "overdue" if p["due_date"] < S.TODAY else "sent"
        inv = {"id": i, "invoice_number": f"NB-{24050 + i}", "customer_id": p["customer_id"],
               "purchase_order_id": i, "subtotal": p["subtotal"], "hst": p["hst"], "amount": p["amount"],
               "issued_date": p["issued_date"], "due_date": p["due_date"], "paid_date": p["paid_date"],
               "amount_paid": round(p["amount_paid"], 2), "status": status, "tag": p["tag"],
               "short_pay": p.get("short_pay")}
        inv.update(seed_status=status, seed_paid_date=inv["paid_date"], seed_amount_paid=inv["amount_paid"])
        invoices.append(inv)
        for ln in p["lines"]:
            lines.append({"id": len(lines) + 1, "invoice_id": i, "product_id": ln["product_id"],
                          "description": ln["description"], "quantity": ln["quantity"],
                          "unit_price": ln["unit_price"], "line_total": ln["line_total"],
                          "sku": ln["sku"], "ordered_qty": ln["ordered_qty"]})

    # bills: ids in date order, supplier references in date order
    bills.sort(key=lambda b: (b["due_date"], b["category"], b["amount"]))
    ref_counter = {s["key"]: s["ref_start"] for s in S.SUPPLIERS}
    sup_cfg = {s["key"]: s for s in S.SUPPLIERS}
    payroll_n: dict[int, int] = {}
    for b in sorted(bills, key=lambda b: (b["bill_date"], b["due_date"])):
        if b["supplier_key"]:
            ref_counter[b["supplier_key"]] += rng.randint(1, 40) if b["supplier_key"] in ("greatlakes", "atlantic") else 1
            b["reference"] = sup_cfg[b["supplier_key"]]["ref"].format(n=ref_counter[b["supplier_key"]])
        elif b["category"] == "wages":
            payroll_n[b["due_date"].year] = payroll_n.get(b["due_date"].year, 0) + 1
            b["reference"] = f"PR-{b['due_date'].year}-{payroll_n[b['due_date'].year]:02d}"
        else:
            b["reference"] = {"payroll_remittance": "CRA-PD7A", "rent": "LEASE-T7", "hst": "CRA-GST34",
                              "loan": "PEF-LN-55821"}[b["category"]] + f"-{b['due_date']:%Y%m}"
    for i, b in enumerate(bills, start=1):
        b["id"] = i
        if "{n}" in b["bank"]:
            b["bank"] = b["bank"].format(n=ref_counter.get(b["supplier_key"] or "", 0) % 1000 + i % 97)
        b["seed_scheduled_pay_date"], b["seed_paid_date"] = b["scheduled_pay_date"], b["paid_date"]

    # bank
    start = day(-S.HISTORY_DAYS)
    txns: list[Row] = []
    for inv, p in zip(invoices, plans):
        if inv["paid_date"] and inv["paid_date"] >= start:
            txns.append({"date": inv["paid_date"], "amount": inv["amount_paid"],
                         "description": invoice_bank_desc(rng, cfg[p["customer_key"]]),
                         "invoice_id": inv["id"], "bill_id": None})
    for b in bills:
        if b["paid_date"] and b["paid_date"] >= start:
            txns.append({"date": b["paid_date"], "amount": -b["amount"], "description": b["bank"],
                         "invoice_id": None, "bill_id": b["id"]})
    for t in misc:
        txns.append({**t, "invoice_id": None, "bill_id": None})
    txns.sort(key=lambda t: (t["date"], -t["amount"]))
    for i, t in enumerate(txns, start=1):
        t["id"] = i
    by_day: dict[date, float] = {}
    for t in txns:
        by_day[t["date"]] = by_day.get(t["date"], 0.0) + t["amount"]
    balances, bal = [], opening
    for k in range(S.HISTORY_DAYS + 1):
        d = start + timedelta(days=k)
        bal += by_day.get(d, 0.0)
        balances.append({"date": d, "balance": round(bal, 2)})
    return {"purchase_orders": pos, "invoices": invoices, "invoice_lines": lines, "bills": bills,
            "bank_transactions": txns, "bank_balance": balances}


# ----------------------------------------------------------------------------- entry point

def _attempt() -> dict[str, Any]:
    """One full generation with the currently active gap anchor."""
    rng = random.Random(S.SEED)
    products = P.catalogue_rows()
    customers = build_customers()
    suppliers = build_suppliers()
    plans = plan_orders(rng)
    bills = plan_bills(rng, suppliers)
    misc = misc_transactions(rng)

    for b in bills:                                  # recent linerboard price increase
        if b["category"] == "raw_materials" and b["paid_date"] is None and b["kind"] is None:
            b["amount"] = round(b["amount"] * S.LINERBOARD_PRICE_INCREASE, 2)
    scale, opening, draws = calibrate_history(plans, products, bills, misc)
    misc = sorted(misc + draws, key=lambda t: t["date"])
    today_balance = opening + sum(daily_net(plans, bills, misc))
    if S.MODE == "story":
        chosen = tune_gap(plans, products, bills, scale, today_balance)
    else:
        chosen = healthy_projection(plans, products, bills, scale, today_balance)

    rows = finalise(plans, bills, misc, customers, opening, random.Random(S.SEED + 1))
    final_balance = rows["bank_balance"][-1]["balance"]
    if abs(final_balance - today_balance) > 0.05:
        raise SeedError(f"Balance mismatch after finalise: {final_balance} vs {today_balance}")
    lows = min(rows["bank_balance"], key=lambda r: r["balance"])
    return {
        "products": products, "customers": customers, "suppliers": suppliers,
        "credit_facilities": build_credit_facilities(), **rows,
        "meta": {"revenue_scale": round(scale, 4), "opening_balance": round(opening, 2),
                 "owner_draws": [(t["date"], -t["amount"]) for t in draws],
                 "today_balance": round(today_balance, 2), "history_low": lows,
                 "mode": S.MODE, "gap_anchor": S.gap_anchor(), "gap_anchor_days": S.ACTIVE_GAP_ANCHOR["days"],
                 "operating_margin": round(_operating_margin_final(plans, opening, today_balance, draws), 4),
                 "knobs": {k: chosen.get(k) for k in ("open_factor", "early_shift", "near", "far", "gap_bill")},
                 "gap": chosen["eval"], "projection": chosen["base"], "projection_fixed": chosen["fixed"],
                 "avg_late": avg_lateness(plans)},
    }


def healthy_projection(plans: list[Row], products: list[Row], bills: list[Row], scale: float,
                       today_balance: float) -> dict[str, Any]:
    """Healthy mode: open invoices and the order book at normal size; record the projection.

    The real health check is the Monte Carlo forecast after loading (verify_seed / tests): it also
    estimates future material purchases, which this bills-only projection leaves out.
    """
    apply_amounts(plans, products, scale, only="open")
    apply_amounts(plans, products, scale, only="drafts")
    late = avg_lateness(plans)
    unpaid = [{**p, "status": "draft" if p["is_draft"] else "sent", "customer_id": p["customer_id"]}
              for p in plans if p["paid_date"] is None]
    open_bills = [b for b in bills if b["paid_date"] is None]
    base = project(S.TODAY, today_balance, unpaid, open_bills, late)
    fixed = project(S.TODAY, today_balance, unpaid, open_bills, late, free_fixes=True)
    low = min(r["end_balance"] for r in base)
    return {"open_factor": 1.0, "near": 1.0, "far": 1.0, "base": base, "fixed": fixed,
            "eval": {"ok": low > 0, "problems": [] if low > 0 else [f"bills-only projection dips to {low:,.0f}"],
                     "lowest_week_end": low, "end_balance": base[-1]["end_balance"]}}


def _operating_margin_final(plans: list[Row], opening: float, today_balance: float, draws: list[Row]) -> float:
    start = day(-S.HISTORY_DAYS)
    revenue = sum(p.get("amount_paid") or 0.0 for p in plans if p["paid_date"] and start <= p["paid_date"] <= S.TODAY)
    out_draws = -sum(t["amount"] for t in draws if t["amount"] < 0)
    loans = sum(t["amount"] for t in draws if t["amount"] > 0)
    return (today_balance - opening + out_draws - loans) / revenue if revenue else 0.0


def generate_accounting() -> dict[str, Any]:
    """Build the whole accounting dataset in memory.

    Tries each gap anchor in scenario.GAP_ANCHOR_DAYS (week 5, then 6, then 7) until the story
    conditions hold. Raises SeedError with the closest attempt per anchor if none works.
    """
    if S.MODE != "story":
        return _attempt()
    failures = []
    main_target = S.TARGET_TODAY_BALANCE
    try:
        for target in [main_target] + S.TODAY_BALANCE_FALLBACKS:
            S.TARGET_TODAY_BALANCE = target
            for offset in S.GAP_ANCHOR_DAYS:
                S.ACTIVE_GAP_ANCHOR["days"] = offset
                try:
                    return _attempt()
                except SeedError as exc:
                    failures.append(f"[today ${target:,}, anchor +{offset}d] {exc}")
    finally:
        S.TARGET_TODAY_BALANCE = main_target
    S.ACTIVE_GAP_ANCHOR["days"] = S.GAP_ANCHOR_DAYS[0]
    raise SeedError("The scenario's conditions could not be met for any gap anchor:\n" + "\n".join(failures))
