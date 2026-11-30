"""Reset the database.

    python -m db.reset --yes               # FULL reset: truncate every table (then reseed)
    python -m db.reset --agent-only --yes  # clear agent memory only, keep seeded data

Agent-only reset strategy (snapshot restore):
  The seed writes a snapshot of the fields the agent is allowed to change:
    invoices.seed_status / seed_paid_date / seed_amount_paid
    bills.seed_scheduled_pay_date / seed_paid_date
    emails.held_back  (which story emails start hidden for the live drip)
  The agent may edit invoices.status / paid_date / amount_paid and bills.scheduled_pay_date /
  paid_date during a run. --agent-only copies the snapshot back, wipes the agent-memory tables,
  resets the seed sync cursor, re-hides the held-back emails, removes injected incidents (every row
  listed in incidents.affected) and deletes Mailpit test emails (local
  simulator mail, re-sent on demand). Gmail-sourced emails are kept: the Gmail cursor isn't reset,
  so deleting them would lose them.
"""
from __future__ import annotations

import argparse
import sys

from db.connection import get_connection

ALL_TABLES = [
    "email_forecast_queue", "seed_forecast_queue", "event_log", "actions", "action_plan_decisions", "action_plans", "forecast_runs", "payment_signals", "processed_emails", "sync_state",
    "emails", "bank_balance", "bank_transactions", "bills", "suppliers", "invoice_lines",
    "invoices", "purchase_orders", "products", "customers", "credit_facilities", "incidents", "seed_meta",
    "bill_payment_allocations", "bill_payment_installments", "bill_payment_schedules",
]
AGENT_TABLES = ["email_forecast_queue", "seed_forecast_queue", "event_log", "actions", "action_plan_decisions", "action_plans", "forecast_runs",
                "payment_signals", "processed_emails"]


def full_reset() -> None:
    """Truncate all tables and restart identities."""
    with get_connection() as conn:
        conn.execute(f"truncate {', '.join(ALL_TABLES)} restart identity cascade")
    print(f"Truncated {len(ALL_TABLES)} tables.")


def agent_only_reset() -> None:
    """Clear agent memory and restore seeded accounting state from the snapshot columns."""
    with get_connection() as conn:
        conn.execute(f"truncate {', '.join(AGENT_TABLES)} restart identity cascade")
        conn.execute("delete from sync_state where source = 'seed'")
        inv = conn.execute(
            """update invoices set status = seed_status, paid_date = seed_paid_date,
                      amount_paid = seed_amount_paid
               where seed_status is not null and import_opening_paid is null
                 and (status is distinct from seed_status or paid_date is distinct from seed_paid_date
                      or amount_paid is distinct from seed_amount_paid)""").rowcount
        bills = conn.execute(
            """update bills set scheduled_pay_date = seed_scheduled_pay_date, paid_date = seed_paid_date
               where (scheduled_pay_date is distinct from seed_scheduled_pay_date
                      or paid_date is distinct from seed_paid_date)
                 and xero_bill_id is null
                 and not exists (select 1 from bill_payment_schedules s where s.bill_id = bills.id)""").rowcount
        hidden = conn.execute(
            "update emails set visible = false where held_back and visible").rowcount
        mailpit = conn.execute("delete from emails where source = 'mailpit'").rowcount
        injected = remove_incidents(conn)
    print(f"Agent memory cleared ({', '.join(AGENT_TABLES)}); restored {inv} invoice(s), "
          f"{bills} bill(s); re-hid {hidden} held-back email(s); deleted {mailpit} Mailpit email(s); "
          f"removed {injected} injected incident(s).")


def remove_incidents(conn) -> int:
    """Delete every row the incident injector created (listed in incidents.affected), then the incidents."""
    rows = conn.execute("select affected from incidents").fetchall()
    for (aff,) in rows:
        aff = aff or {}
        if aff.get("email_message_ids"):
            ids = aff["email_message_ids"]
            conn.execute("delete from payment_signals where source_email_id = any(%s)", (ids,))
            conn.execute("delete from processed_emails where message_id = any(%s)", (ids,))
            conn.execute("delete from emails where message_id = any(%s)", (ids,))
        if aff.get("invoice_ids"):
            conn.execute("delete from invoice_lines where invoice_id = any(%s)", (aff["invoice_ids"],))
            conn.execute("delete from invoices where id = any(%s)", (aff["invoice_ids"],))
        if aff.get("purchase_order_ids"):
            conn.execute("delete from purchase_orders where id = any(%s)", (aff["purchase_order_ids"],))
        if aff.get("bill_ids"):
            conn.execute("delete from bills where id = any(%s)", (aff["bill_ids"],))
    conn.execute("delete from incidents")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent-only", action="store_true", help="only clear agent memory")
    parser.add_argument("--yes", action="store_true", help="required confirmation")
    args = parser.parse_args()
    if not args.yes:
        sys.exit("Refusing to reset without --yes.")
    agent_only_reset() if args.agent_only else full_reset()


if __name__ == "__main__":
    main()
