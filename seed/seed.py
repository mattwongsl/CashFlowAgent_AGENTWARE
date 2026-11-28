"""Seed the database with the Northbound Box & Print demo business.

    python -m seed.seed --reset      # wipe all tables, then load (deterministic: SEED = 42)
    python -m seed.seed --dry-run    # generate + check the story in memory, write nothing

Steps: products/customers/suppliers/credit facilities → POs, invoices, lines → bills → bank
transactions + daily balances → lateness stats (view → customers) → cash-gap check (done during
generation; fails loudly) → emails (batches of 200) → summary.

Bulk loading uses psycopg COPY directly (admin tooling, like db/*). Application code must use
app/db.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from typing import Any

from seed import scenario as S
from seed.generate_accounting import SeedError, generate_accounting
from seed.generate_emails import generate_emails

COLUMNS: dict[str, list[str]] = {
    "products": ["id", "sku", "name", "category", "unit_price"],
    "customers": ["id", "name", "segment", "contact_name", "contact_title", "email", "ap_email", "email_domain",
                  "vendor_number", "payment_terms_days", "payment_method", "company_number", "is_large_company",
                  "payment_profile"],
    "suppliers": ["id", "name", "contact_name", "email", "email_domain", "category", "payment_terms_days"],
    "credit_facilities": ["id", "type", "provider", "limit_amount", "annual_rate", "fee_pct", "notes"],
    "purchase_orders": ["id", "po_number", "customer_id", "order_date", "requested_ship_date", "status"],
    "invoices": ["id", "invoice_number", "customer_id", "purchase_order_id", "subtotal", "hst", "amount",
                 "issued_date", "due_date", "paid_date", "amount_paid", "status", "seed_status", "seed_paid_date",
                 "seed_amount_paid"],
    "invoice_lines": ["id", "invoice_id", "product_id", "description", "quantity", "unit_price", "line_total"],
    "bills": ["id", "supplier_id", "category", "description", "reference", "amount", "bill_date", "due_date",
              "scheduled_pay_date", "paid_date", "is_recurring", "is_movable", "seed_scheduled_pay_date",
              "seed_paid_date"],
    "bank_transactions": ["id", "date", "amount", "description", "invoice_id", "bill_id"],
    "bank_balance": ["date", "balance"],
    "emails": ["id", "message_id", "thread_id", "source", "from_name", "from_address", "to_address", "cc", "subject",
               "body_text", "has_attachment", "attachment_names", "received_at", "in_reply_to", "labels", "visible",
               "held_back", "gt_category", "gt_invoice_id", "gt_promised_date", "gt_disputed_amount", "gt_story"],
}
LOAD_ORDER = ["products", "customers", "suppliers", "credit_facilities", "purchase_orders", "invoices",
              "invoice_lines", "bills", "bank_transactions", "bank_balance"]
SERIAL_TABLES = [t for t in COLUMNS if t != "bank_balance"]
EMAIL_BATCH = 200


def copy_rows(cur: Any, table: str, rows: list[dict[str, Any]]) -> None:
    cols = COLUMNS[table]
    with cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as cp:
        for r in rows:
            cp.write_row([r.get(c) for c in cols])


def load(data: dict[str, Any], emails: list[dict[str, Any]], reset: bool) -> None:
    """Write everything in one transaction."""
    from db.connection import get_connection
    from db.reset import ALL_TABLES

    with get_connection() as conn, conn.cursor() as cur:
        if reset:
            cur.execute(f"truncate {', '.join(ALL_TABLES)} restart identity cascade")
        else:
            cur.execute("select count(*) from invoices")
            if cur.fetchone()[0]:
                sys.exit("Tables already contain data. Re-run with --reset to wipe and reseed.")
        for table in LOAD_ORDER:
            copy_rows(cur, table, data[table])
            print(f"  {table:<18} {len(data[table]):>6} rows")
        for i in range(0, len(emails), EMAIL_BATCH):
            copy_rows(cur, "emails", emails[i:i + EMAIL_BATCH])
        print(f"  {'emails':<18} {len(emails):>6} rows ({-(-len(emails) // EMAIL_BATCH)} batches)")
        for table in SERIAL_TABLES:
            cur.execute(f"select setval(pg_get_serial_sequence('{table}', 'id'), "
                        f"greatest((select coalesce(max(id), 0) from {table}), 1), "
                        f"(select count(*) > 0 from {table}))")
        cur.execute("""update customers c set avg_days_late = s.avg_days_late, std_days_late = s.std_days_late
                       from customer_payment_stats s where s.customer_id = c.id""")
        cur.execute("""insert into seed_meta(key, value) values ('seed', %s)
                       on conflict (key) do update set value = excluded.value, updated_at = now()""",
                    (json.dumps({"mode": S.MODE, "today": S.TODAY.isoformat(), "seed": S.SEED}),))
        cur.execute("notify pgrst, 'reload schema'")


def summary(data: dict[str, Any], emails: list[dict[str, Any]]) -> None:
    m = data["meta"]
    g = m["gap"]
    open_inv = [i for i in data["invoices"] if i["status"] not in ("paid", "draft")]
    print(f"\nNorthbound Box & Print — seeded for TODAY = {S.TODAY} (SEED = {S.SEED}, mode = {S.MODE})")
    print(f"  today's balance      ${m['today_balance']:,.2f}   (opening 12 months ago ${m['opening_balance']:,.0f}, "
          f"history low ${m['history_low']['balance']:,.0f} on {m['history_low']['date']})")
    print(f"  operating margin     {m['operating_margin']:.1%} of sales before dividends; owner dividends "
          f"${sum(a for _, a in m['owner_draws']):,.0f} in {len(m['owner_draws'])} draw(s)")
    print(f"  open invoices        {len(open_inv)}  (+{sum(1 for i in data['invoices'] if i['status'] == 'draft')} "
          f"draft invoices in the order book)")
    if S.MODE == "story":
        lo, hi = S.OPEN_INVOICE_RANGE
        if not lo <= len(open_inv) <= hi:
            print(f"  WARNING: {len(open_inv)} open invoices is outside the intended {lo}–{hi}")
        print(f"  gap anchor           {m['gap_anchor']}   knobs {m['knobs']}")
        print(f"  cash gap             first negative week {g['first_negative_week']}, worst week {g['worst_week']} "
              f"at ${g['worst_balance']:,.0f}")
        print(f"  after free fixes     worst ${g['fixed_worst_balance']:,.0f} (week {g['fixed_worst_week']}), "
              f"improvement ${g['free_fix_improvement']:,.0f}")
        print(f"  recovery             week {g['recovery_week']}; weeks 10–13 min ${g['surplus_min']:,.0f}, "
              f"week 13 ${g['end_balance']:,.0f}")
    else:
        print(f"  projection (bills only) lowest week-end ${g['lowest_week_end']:,.0f}, week 13 ${g['end_balance']:,.0f}"
              f"  -> run `python scripts/verify_seed.py` for the Monte Carlo health check")
    cats = Counter(e["gt_category"] for e in emails)
    print(f"  emails               {len(emails)}: " + ", ".join(f"{k} {v}" for k, v in cats.most_common()))
    print(f"  held back            {sum(1 for e in emails if e['held_back'])} story emails"
          + (" (release with python scripts/drip_email.py)" if S.MODE == "story" else ""))
    if S.MODE != "story":
        print("  next                 python -m scripts.inject_incidents --scenario demo   (or --random 3 --seed 7)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="truncate all tables before loading")
    parser.add_argument("--dry-run", action="store_true", help="generate and check only; write nothing")
    args = parser.parse_args()
    try:
        data = generate_accounting()
    except SeedError as exc:
        sys.exit(f"SEED FAILED: {exc}")
    emails = generate_emails(data)
    if not args.dry_run:
        print("Loading into Supabase Postgres ...")
        load(data, emails, args.reset)
    summary(data, emails)


if __name__ == "__main__":
    main()
