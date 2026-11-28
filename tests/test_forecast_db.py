"""Integration tests of the forecast against the seeded database (skipped without .env / data).

Includes the story check: as of seed day the risk is high, the gap starts in weeks 5-7, free fixes
shrink it without closing it, and the recommended plan reaches the target.
"""
import os
import time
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
class ForecastOnSeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import db
        from forecast.inputs import load_snapshot
        bal = db.get_current_balance()
        if not bal:
            raise unittest.SkipTest("database is not seeded")
        cls.db = db
        cls.seed_day = date.fromisoformat(bal["date"])
        cls.snap = load_snapshot(cls.seed_day, 13)

    def inputs(self, **cfg):
        from forecast.config import DEFAULT
        from forecast.inputs import build_inputs
        return build_inputs(self.seed_day, snapshot=self.snap, signals=[], config=DEFAULT.replace(**cfg))

    def test_zero_variance_reproduces_verify_seed_projection(self):
        import numpy as np
        from forecast import changes as C
        from forecast.config import zero_variance_config
        from forecast.engine import simulate
        from forecast.inputs import build_inputs
        from seed.projection import project
        s = self.snap
        late = {c: st["avg_days_late"] for c, st in s["customer_stats"].items()}
        unpaid = s["unpaid_invoices"] + s["order_book"]
        ref = project(self.seed_day, s["balance"]["balance"], unpaid, s["upcoming_bills"], late)
        ref_fix = project(self.seed_day, s["balance"]["balance"], unpaid, s["upcoming_bills"], late, free_fixes=True)
        inp = build_inputs(self.seed_day, snapshot=s, signals=[], config=zero_variance_config())
        sim = simulate(inp, 20, 1)
        np.testing.assert_allclose(sim.balance[0, 6::7], [r["end_balance"] for r in ref], atol=0.01)
        early = [b.bill_id for b in inp.bills if b.is_movable and 0 < b.day < b.due_day]
        fixed = simulate(C.apply_all(inp, [C.MoveBillToDueDate(i) for i in early]), 20, 1)
        np.testing.assert_allclose(fixed.balance[0, 6::7], [r["end_balance"] for r in ref_fix], atol=0.01)

    def test_performance_5000_sims_on_seeded_data(self):
        from forecast.engine import simulate
        inp = self.inputs()
        t = time.perf_counter()
        simulate(inp, 5000, 42)
        self.assertLess(time.perf_counter() - t, 2.0)

    @STORY_ONLY
    def test_story_check(self):
        from forecast import api
        default = api.run_forecast(inputs=self.inputs(), n=3000, seed=42)
        self.assertGreater(default.p_shortfall, 0.5)
        first_bad = next(w["week"] for w in default.weekly if w["p_shortfall"] > 0.5)
        self.assertIn(first_bad, (5, 6, 7))
        # The seed's own story (bills already received only): riskiest week 5-7, recovery later.
        known = self.inputs(estimate_purchases=False)
        r = api.run_forecast(inputs=known, n=3000, seed=42)
        self.assertIn(r.riskiest_week, (5, 6, 7))
        evals = api.rank_fixes(inputs=known, n=2000, seed=42)
        plan = next(e for e in evals if e.is_plan)
        self.assertTrue(plan.is_plan and plan.meets_target)
        free = [e for e in evals[1:] if e.free and e.kind == "MoveBillToDueDate"]
        from forecast import changes as C
        all_free = api.evaluate_changes(changes=[C.MoveBillToDueDate(c["bill_id"]) for e in free for c in e.changes],
                                        inputs=known, n=2000, seed=42)
        self.assertGreater(all_free.gap_reduction, 0)                 # free fixes shrink the gap ...
        self.assertGreater(all_free.p_shortfall_after, 0.05)          # ... but don't close it

    @STORY_ONLY
    def test_daily_gaps_seed_story_without_purchases(self):
        from forecast import api, changes as C
        known = self.inputs(estimate_purchases=False)
        r = api.run_forecast(inputs=known, n=3000, seed=42)
        self.assertTrue(r.needs_action)
        main = max(r.gaps, key=lambda g: g["expected_shortfall"])
        start = date.fromisoformat(main["start"])
        self.assertTrue(24 <= (start - self.seed_day).days <= 35, main["start"])     # Christmas week (week 5)
        cats = {c.get("category") for c in main["causes"] if c["type"] == "outflow"}
        self.assertTrue({"wages", "hst"} <= cats, cats)
        fresh = [c for c in main["causes"] if c["type"] == "inflow" and (c["customer"] or "").startswith("FreshMart")]
        self.assertTrue(fresh and max(c["amount"] for c in fresh) > 30000, main["causes"])
        early = [b.bill_id for b in known.bills if b.is_movable and 0 < b.day < b.due_day]
        ev = api.evaluate_changes(changes=[C.MoveBillToDueDate(i) for i in early], inputs=known, n=3000, seed=42)
        g = next(x for x in ev.gaps if x["id"] == main["id"])
        self.assertGreater(g["shortfall_removed"], 0)                                 # free fixes shrink it ...
        self.assertGreater(g["after"]["p_negative"], known.config.risk_threshold)     # ... but don't close it

    @STORY_ONLY
    def test_daily_gaps_with_purchases_report(self):
        from forecast import api
        r = api.run_forecast(inputs=self.inputs(), n=3000, seed=42)
        self.assertTrue(r.gaps)
        longest = max(r.gaps, key=lambda g: g["length_days"])
        print(f"\n  [with purchases] {len(r.gaps)} gap(s); longest {longest['start']}..{longest['end']} "
              f"({longest['length_days']} days, risk {longest['p_negative']:.0%}, low p50 {longest['lowest_p50']:,.0f})")
        self.assertTrue(24 <= (date.fromisoformat(longest["start"]) - self.seed_day).days <= 35)

    def test_order_book_for_a_past_date_has_no_future_drafts(self):
        past = self.seed_day - timedelta(days=120)
        rows = self.db.get_order_book_as_of(past)
        self.assertTrue(all(r["source"] == "in_production" and r["order_date"] <= past.isoformat() for r in rows))
        self.assertEqual(len(self.db.get_order_book_as_of(self.seed_day)), len(self.snap["order_book"]))

    def test_get_payment_signals_accepted_only_and_as_of(self):
        from db.connection import get_connection
        inv = self.snap["unpaid_invoices"][0]
        with get_connection() as conn:
            ids = [conn.execute(
                "insert into payment_signals(invoice_id, type, promised_date, validation_status, created_at, evidence) "
                "values (%s, 'promise', %s, %s, %s, 'TEST') returning id",
                (inv["id"], self.seed_day + timedelta(days=9), status, created)).fetchone()[0]
                for status, created in (("validated", "2026-01-05T12:00:00+00:00"),
                                        ("legacy", "2026-01-05T12:00:00+00:00"),
                                        ("validated", (self.seed_day + timedelta(days=2)).isoformat() + "T12:00:00+00:00"))]
        try:
            got = [s for s in self.db.get_payment_signals(self.seed_day) if s["evidence"] == "TEST"]
            self.assertEqual([s["id"] for s in got], [ids[0]])
            self.assertIsNone(got[0]["amount"])
            self.assertEqual(got[0]["invoice_number"], inv["invoice_number"])
        finally:
            with get_connection() as conn:
                conn.execute("delete from payment_signals where id = any(%s)", (ids,))

    def test_backtest_smoke(self):
        from forecast.backtest import backtest
        start = self.seed_day - timedelta(days=200)
        rep = backtest(start, start + timedelta(days=7), n=300)
        self.assertEqual(rep.periods["all"]["n_dates"], 2)
        self.assertEqual(len(rep.periods["all"]["mae_by_week"]), 13)


if __name__ == "__main__":
    unittest.main()
