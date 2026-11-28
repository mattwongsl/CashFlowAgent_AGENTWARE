"""Preview or record conservative filtering of the current agent inbox.

Run ``python -m scripts.filter_emails`` for a read-only preview. Add
``--save-exclusions`` to mark only clearly irrelevant emails as processed;
passing emails remain in agent_inbox for the future extraction pipeline.
Run again for future arrivals. ``--as-of YYYY-MM-DD`` selects a Toronto
business date; default is today. The database's visible flag is also respected.

``run`` reads through app.db, filters each eligible message and prints counts.
It does not call an LLM or read ground-truth labels. Do not run multiple saving
workers simultaneously: the current database schema has no claim mechanism.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import db
from app.email_filter import build_context, filter_email

TORONTO = ZoneInfo("America/Toronto")


def run(as_of: date, save_exclusions: bool = False) -> None:
    """Filter visible, unprocessed messages received on or before as_of."""
    context = build_context(db.get_customers(), db.get_all_purchase_order_numbers())
    counts: Counter[str] = Counter()
    for email in db.get_unprocessed_emails():
        received = datetime.fromisoformat(email["received_at"].replace("Z", "+00:00"))
        if received.tzinfo is None:
            raise ValueError("Email received_at must include a timezone")
        if received.astimezone(TORONTO).date() > as_of:
            counts["future"] += 1
            continue
        decision = filter_email(email, context)
        counts["considered"] += 1
        counts[decision.reason] += 1
        if decision.passed_filter:
            counts["candidates"] += 1
        else:
            counts["excluded"] += 1
            if save_exclusions:
                db.mark_email_processed(email["message_id"], False, classification=decision.reason)
                counts["saved"] += 1
    print(f"Business date: {as_of}")
    print(f"Eligible: {counts['considered']}; candidates: {counts['candidates']}; "
          f"excluded without LLM: {counts['excluded']}; future: {counts['future']}")
    print("Reasons:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())
                                if k not in {'considered', 'candidates', 'excluded', 'future', 'saved'}))
    print(f"Saved exclusions: {counts['saved']}" if save_exclusions else "Preview only; no changes saved.")


def main() -> None:
    """Parse command-line options and run one filtering pass."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(TORONTO).date(),
                        help="Toronto business date (YYYY-MM-DD; default today)")
    parser.add_argument("--save-exclusions", action="store_true", help="persist excluded messages")
    args = parser.parse_args()
    run(args.as_of, args.save_exclusions)


if __name__ == "__main__":
    main()
