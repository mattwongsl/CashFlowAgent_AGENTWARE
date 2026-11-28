"""Integration tests for get_snapshot's forecast inputs (upcoming_bills, order_book, credit_facilities).

Needs a seeded database (.env with Supabase + SUPABASE_DB_URL); skipped otherwise. Inserts one
temporary bill and always deletes it again.
"""
import os
import unittest
from datetime import date, timedelta

from dotenv import load_dotenv

load_dotenv()
HAVE_DB = bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_KEY") and os.getenv("SUPABASE_DB_URL"))


def seed_mode() -> str:
    """'healthy' | 'story' | '' (no database)."""
    if not HAVE_DB:
        return ""
    try:
        from app import db
        return db.get_seed_meta().get("mode", "story")
    except Exception:
        return ""


STORY_ONLY = unittest.skipUnless(seed_mode() == "story", "needs a story-mode seed (SEED_MODE=story)")


@unittest.skipUnless(HAVE_DB, "needs a seeded Supabase database")
class SnapshotUpcomingBillsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import db
        cls.db = db
        balance = db.get_current_balance()
        if not balance:
            raise unittest.SkipTest("database is not seeded")
        cls.as_of = date.fromisoformat(balance["date"])      # seed day
        cls.snap = db.get_snapshot(cls.as_of)

    def test_existing_keys_kept_and_new_keys_added(self):
        for key in ("as_of", "balance", "unpaid_invoices", "unpaid_bills", "paid_invoice_history",
                    "customer_stats", "bank_transactions", "upcoming_bills", "order_book", "credit_facilities"):
            self.assertIn(key, self.snap)
        self.assertEqual(self.snap["horizon_weeks"], 13)
        self.assertTrue(self.snap["order_book"])
        self.assertTrue(all("customer_name" in r and "payment_terms_days" in r for r in self.snap["order_book"]))
        self.assertEqual({f["type"] for f in self.snap["credit_facilities"]},
                         {"overdraft", "invoice_finance", "early_payment_discount"})

    def test_upcoming_bills_include_future_payroll_within_horizon(self):
        up = self.snap["upcoming_bills"]
        end = (self.as_of + timedelta(weeks=13)).isoformat()
        self.assertTrue(all((b["scheduled_pay_date"] or b["due_date"]) <= end for b in up))
        wages = [b for b in up if b["category"] == "wages"]
        self.assertGreaterEqual(len(wages), 6)                         # fortnightly over 13 weeks
        self.assertTrue(any(b["bill_date"] > self.as_of.isoformat() for b in wages))
        self.assertTrue(all("is_recurring" in b and "description" in b for b in up))
        self.assertGreater(sum(b["amount"] for b in up), sum(b["amount"] for b in self.snap["unpaid_bills"]))

    def test_shorter_horizon_returns_fewer_bills(self):
        short = self.db.get_snapshot(self.as_of, horizon_weeks=4)["upcoming_bills"]
        self.assertLess(len(short), len(self.snap["upcoming_bills"]))

    @STORY_ONLY
    def test_snapshot_projection_matches_seeded_story(self):
        from seed.projection import evaluate_gap, project
        late = {cid: st["avg_days_late"] for cid, st in self.snap["customer_stats"].items()}
        invoices = self.snap["unpaid_invoices"] + self.snap["order_book"]
        args = (self.as_of, self.snap["balance"]["balance"], invoices, self.snap["upcoming_bills"], late)
        gap = evaluate_gap(project(*args), project(*args, free_fixes=True))
        self.assertTrue(gap["ok"], gap["problems"])

    def test_future_dated_non_recurring_bill_is_excluded(self):
        from db.connection import get_connection
        bill_date = self.as_of + timedelta(days=3)
        with get_connection() as conn:
            bill_id = conn.execute(
                """insert into bills(category, description, amount, bill_date, due_date, scheduled_pay_date,
                                     is_recurring, is_movable)
                   values ('raw_materials', 'TEST future one-off', 1.00, %s, %s, %s, false, true) returning id""",
                (bill_date, bill_date + timedelta(days=30), bill_date + timedelta(days=30))).fetchone()[0]
        try:
            ids = {b["id"] for b in self.db.get_upcoming_bills(self.as_of + timedelta(weeks=13), as_of=self.as_of)}
            self.assertNotIn(bill_id, ids)
            later = bill_date + timedelta(days=1)
            ids = {b["id"] for b in self.db.get_upcoming_bills(later + timedelta(weeks=13), as_of=later)}
            self.assertIn(bill_id, ids)                                # known once it has arrived
        finally:
            with get_connection() as conn:
                conn.execute("delete from bills where id = %s", (bill_id,))

    def test_original_get_upcoming_bills_signature_still_works(self):
        rows = self.db.get_upcoming_bills()
        self.assertTrue(rows and "supplier_name" in rows[0] and "supplier_email" in rows[0])
        self.assertLessEqual(len(self.db.get_upcoming_bills(self.as_of + timedelta(weeks=4))), len(rows))


if __name__ == "__main__":
    unittest.main()
