"""Score filter recall against seeded ground truth without changing the database.

Run: python -m scripts.evaluate_email_filter [--as-of YYYY-MM-DD]
Only visible emails received by the Toronto business date are evaluated. This
includes already-processed emails, unlike the operational inbox preview. The
filter receives only agent-safe fields; ground truth is used solely for scoring.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import db
from app.email_filter import build_context, filter_email

TORONTO = ZoneInfo("America/Toronto")
SIGNAL_CATEGORIES = ("payment_promise", "dispute", "remittance")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(TORONTO).date())
    args = parser.parse_args()
    context = build_context(db.get_customers(), db.get_all_purchase_order_numbers())
    allowed = {name.strip() for name in db.EMAIL_AGENT_COLUMNS.split(",")}
    totals: Counter[str] = Counter()
    passed: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    missed: list[tuple[str, str, str]] = []
    for row in db.get_emails_for_scoring():
        if not row.get("visible"):
            continue
        received = datetime.fromisoformat(row["received_at"].replace("Z", "+00:00"))
        if received.tzinfo is None:
            raise ValueError("Email received_at must include a timezone")
        if received.astimezone(TORONTO).date() > args.as_of:
            continue
        decision = filter_email({k: row[k] for k in allowed if k in row}, context)
        category = row.get("gt_category") or "unlabeled"
        totals[category] += 1
        reasons[decision.reason] += 1
        if decision.passed_filter:
            passed[category] += 1
        elif category in SIGNAL_CATEGORIES:
            missed.append((row["message_id"], category, decision.reason))

    total = sum(totals.values())
    kept = sum(passed.values())
    print(f"Business date: {args.as_of}; visible emails evaluated: {total}")
    print(f"Candidates: {kept}; excluded without LLM: {total - kept}")
    print("Includes already-processed emails; labels are used only for scoring.")
    for category in sorted(totals):
        print(f"  {category}: {passed[category]}/{totals[category]} passed")
    for category in SIGNAL_CATEGORIES:
        n = totals[category]
        print(f"  {category} recall: {passed[category] / n:.1%} ({passed[category]}/{n})" if n
              else f"  {category} recall: no labeled examples")
    print("Reasons:", ", ".join(f"{k}={v}" for k, v in sorted(reasons.items())))
    print(f"Missed labeled financial emails: {len(missed)}")
    for message_id, category, reason in missed:
        print(f"  {message_id}: {category}; {reason}")
    print("No changes saved; held-back emails are not included.")


if __name__ == "__main__":
    main()
