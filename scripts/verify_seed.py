"""Verify the seeded database: healthy baseline (default) or the engineered story (SEED_MODE=story).

Healthy mode: the Monte Carlo forecast must say "monitor" (risk under the threshold) before any
incident is injected. Story mode: the deterministic projection must show the week-5 gap.
Reads everything through app/db.py.

    python scripts/verify_seed.py

Uses ground-truth email columns — this is a verification script, NOT part of the agent.
"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db  # noqa: E402
from seed import scenario as S  # noqa: E402
from seed.projection import evaluate_gap, project  # noqa: E402

TABLES = ["customers", "products", "purchase_orders", "invoices", "invoice_lines", "suppliers", "bills",
          "bank_transactions", "bank_balance", "credit_facilities", "emails", "sync_state", "processed_emails",
          "payment_signals", "forecast_runs", "actions", "event_log", "incidents"]
KEYWORDS = re.compile(r"\b(pay|payment|payments|paid|remit|remittance|dispute|disputed|overdue|credit note|cheque|eft)\b",
                      re.IGNORECASE)
INVOICE_RE = re.compile(r"\bNB-\d{5}\b")
SIGNAL = ("payment_promise", "dispute", "remittance")


def h(title: str) -> None:
    print(f"\n{'=' * 100}\n{title}\n{'=' * 100}")


def money(x: float) -> str:
    return f"${x:,.0f}"


def main() -> None:
    h("ROW COUNTS")
    for t in TABLES:
        print(f"  {t:<20}{db.count_rows(t):>8}")

    bal = db.get_current_balance()
    today = date.fromisoformat(bal["date"])
    hist = db.get_bank_balance_history(days=400)
    low = min(hist, key=lambda r: r["balance"])
    h("BANK")
    print(f"  current balance ({today}): ${bal['balance']:,.2f}")
    print(f"  12-month low: ${low['balance']:,.2f} on {low['date']}  (never negative: {low['balance'] >= 0})")

    h("CUSTOMERS (lateness computed from fully paid invoices)")
    paid = db.get_paid_invoice_history()
    n_paid = Counter(r["customer_id"] for r in paid)
    print(f"  {'name':<30}{'segment':<17}{'terms':>6}  {'profile':<15}{'#paid':>6}{'avg late':>10}{'std':>7}")
    customers = db.get_customers()
    for c in customers:
        avg = "—" if c["avg_days_late"] is None else f"{c['avg_days_late']:.1f}"
        std = "—" if c["std_days_late"] is None else f"{c['std_days_late']:.1f}"
        print(f"  {c['name']:<30}{c['segment']:<17}{c['payment_terms_days']:>6}  {c['payment_profile']:<15}"
              f"{n_paid.get(c['id'], 0):>6}{avg:>10}{std:>7}")

    h("OPEN INVOICES")
    unpaid = db.get_unpaid_invoices(include_drafts=True)
    open_inv = [i for i in unpaid if i["status"] != "draft"]
    print(f"  {'invoice':<10}{'customer':<30}{'PO':<16}{'outstanding':>13}  {'due':<12}{'overdue':>8}  status")
    for i in open_inv:
        over = (today - date.fromisoformat(i["due_date"])).days
        print(f"  {i['invoice_number']:<10}{i['customer_name']:<30}{i['po_number']:<16}"
              f"{money(i['amount_outstanding']):>13}  {i['due_date']:<12}{max(over, 0):>8}  {i['status']}")
    print(f"  → {len(open_inv)} open invoices, {money(sum(i['amount_outstanding'] for i in open_inv))} outstanding; "
          f"{len(unpaid) - len(open_inv)} draft invoices (order book)")

    h("DETERMINISTIC 13-WEEK PROJECTION")
    late = {c["id"]: c["avg_days_late"] for c in customers}
    bills = db.get_upcoming_bills()
    base = project(today, bal["balance"], unpaid, bills, late)
    fixed = project(today, bal["balance"], unpaid, bills, late, free_fixes=True)
    print(f"  {'week':>4}  {'starts':<12}{'inflows':>12}{'outflows':>12}{'end balance':>14}   {'after free fixes':>16}")
    for r, f in zip(base, fixed):
        flag = "  ◀ negative" if r["end_balance"] < 0 else ""
        print(f"  {r['week']:>4}  {str(r['start']):<12}{money(r['inflows']):>12}{money(r['outflows']):>12}"
              f"{money(r['end_balance']):>14}   {money(f['end_balance']):>16}{flag}")
    mode = db.get_seed_meta().get("mode", "story")
    if mode != "story":
        healthy_check(today)
    else:
        story_check(base, fixed, bills)
    emails_section()


def healthy_check(today: date) -> None:
    from forecast import api
    incidents = db.get_incident_ground_truth()
    h("HEALTHY BASELINE (Monte Carlo, purchases estimated)")
    r = api.run_forecast(today, n=3000, seed=42)
    print(f"  P(below zero on any of 91 days) .. {r.p_shortfall_91d:.1%}  (threshold {r.risk_threshold:.0%})")
    print(f"  action ........................... {r.action.upper()}   gaps: {len(r.gaps)}")
    print(f"  lowest daily median balance ...... {money(min(d['p50'] for d in r.daily))}")
    print(f"  spare cash ....................... {money(r.spare_cash['best_amount'])} on {r.spare_cash['best_date']}")
    if incidents:
        print(f"  NOTE: {len(incidents)} injected incident(s) present: the check below applies to the clean baseline "
              f"(python -m scripts.inject_incidents --clear)")
        for i in incidents:
            print(f"     {i['id']}: {i['title']}")
    ok = r.p_shortfall_91d <= r.risk_threshold
    if incidents:
        print("  HEALTHY BASELINE: SKIPPED (incidents present; clear them to check the baseline)")
    else:
        print(f"  HEALTHY BASELINE: {'ALL OK' if ok else 'FAILED: risk above threshold before any incident'}")


def story_check(base, fixed, bills) -> None:
    ev = evaluate_gap(base, fixed)
    early = [b for b in bills if b["is_movable"] and b["scheduled_pay_date"] < b["due_date"]]
    print(f"\n  free fixes = {len(early)} bills scheduled before their due date, total "
          f"{money(sum(b['amount'] for b in early))}:")
    for b in early:
        print(f"     {b['supplier_name']:<36}{b['reference']:<14}{money(b['amount']):>10}  scheduled {b['scheduled_pay_date']}"
              f" → due {b['due_date']}")
    print(f"\n  first negative week ........ {ev['first_negative_week']}  (want {S.GAP_FIRST_NEGATIVE_WEEKS})")
    print(f"  worst week / balance ....... week {ev['worst_week']}: {money(ev['worst_balance'])}  (want {S.GAP_DEPTH_RANGE})")
    print(f"  after free fixes ........... week {ev['fixed_worst_week']}: {money(ev['fixed_worst_balance'])}  "
          f"(shrinks by {money(ev['free_fix_improvement'])}, still negative: {ev['fixed_worst_balance'] < 0})")
    print(f"  recovery week .............. {ev['recovery_week']}  (want {S.RECOVERY_WEEK_RANGE})")
    print(f"  surplus weeks 10–13 ........ min {money(ev['surplus_min'])}, week 13 {money(ev['end_balance'])}")
    print(f"  STORY CONDITIONS: {'ALL OK' if ev['ok'] else 'FAILED: ' + '; '.join(ev['problems'])}")


def emails_section() -> None:
    customers = db.get_customers()
    emails = db.get_emails_for_scoring()
    h("EMAILS")
    cats = Counter(e["gt_category"] for e in emails)
    for k, v in cats.most_common():
        print(f"  {k:<18}{v:>5}  {v / len(emails):6.1%}")
    per_day = Counter(e["received_at"][:10] for e in emails)
    print(f"\n  {len(per_day)} days, {min(per_day.values())}–{max(per_day.values())} per day; per day:")
    days = sorted(per_day)
    for i in range(0, len(days), 6):
        print("   " + "   ".join(f"{d[5:]} {date.fromisoformat(d):%a} {per_day[d]:>2}" for d in days[i:i + 6]))
    print(f"\n  threads with replies: {sum(1 for e in emails if e['in_reply_to'])}, with attachments: "
          f"{sum(1 for e in emails if e['has_attachment'])}, held back: {sum(1 for e in emails if e['held_back'])}")

    h("FREE FILTER PREVIEW (naive; preview only)")
    known = {a.lower() for c in customers for a in (c["email"], c["ap_email"]) if a}
    domains = {c["email_domain"].lower() for c in customers if c["email_domain"]}
    pos = set(db.get_all_purchase_order_numbers())

    def passes(e: dict) -> bool:
        addr = (e["from_address"] or "").lower()
        text = f"{e['subject'] or ''}\n{e['body_text'] or ''}"
        if addr in known or addr.split("@")[-1] in domains:
            return True
        if INVOICE_RE.search(text) or any(p in text for p in pos):
            return True
        return bool(KEYWORDS.search(text))

    passed = [e for e in emails if passes(e)]
    print(f"  passed {len(passed)} / {len(emails)} emails ({len(passed) / len(emails):.0%}); "
          f"{len(emails) - len(passed)} dropped for free")
    for cat in SIGNAL:
        tot = [e for e in emails if e["gt_category"] == cat]
        caught = [e for e in tot if passes(e)]
        print(f"  recall {cat:<16} {len(caught):>3}/{len(tot):<3}")
        for e in tot:
            if not passes(e):
                print(f"      MISSED {e['message_id']}  {e['from_address']}  {e['subject']}")
    noise_pass = sum(1 for e in passed if e["gt_category"] == "noise")
    print(f"  noise that still passes (cost leak): {noise_pass}")

    h("STORY EMAILS")
    for e in sorted((e for e in emails if e["gt_story"]), key=lambda e: (e["gt_story"].rjust(3), e["received_at"])):
        state = "HELD BACK (visible=false)" if e["held_back"] and not e["visible"] else (
            "held back, released" if e["held_back"] else "visible")
        print(f"\n--- story {e['gt_story']} · {state} · {e['message_id']} · {e['received_at']}")
        print(f"From: {e['from_name']} <{e['from_address']}>   To: {e['to_address']}" +
              (f"   Cc: {e['cc']}" if e["cc"] else ""))
        print(f"Subject: {e['subject']}")
        if e["attachment_names"]:
            print(f"Attachments: {', '.join(e['attachment_names'])}")
        print(f"[gt] category={e['gt_category']} invoice_id={e['gt_invoice_id']} promised={e['gt_promised_date']} "
              f"disputed={e['gt_disputed_amount']}")
        print(e["body_text"])


if __name__ == "__main__":
    main()
