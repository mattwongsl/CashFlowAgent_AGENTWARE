"""Daily risk, gap detection and per-gap fix evaluation (offline, fake snapshots)."""
import json
import unittest

from forecast import api, changes as C
from forecast.config import DEFAULT, zero_variance_config
from forecast.gaps import detect_windows
from forecast.inputs import build_inputs
from tests.forecast_fixtures import AS_OF, d, make_snapshot

QUIET = DEFAULT.replace(include_future_sales=False, estimate_purchases=False, include_misc_outflows=False,
                        project_recurring=False)


def run(snap=None, cfg=DEFAULT, **kw):
    inp = build_inputs(AS_OF, snapshot=snap or make_snapshot(), signals=[], config=cfg)
    return api.run_forecast(inputs=inp, n=kw.pop("n", 3000), seed=kw.pop("seed", 7), **kw)


def dips_snapshot(dips: list[tuple[int, int]]) -> dict:
    """Balance 10k; for each (bill_day, pay_day) a 20k bill on bill_day and a 20k invoice paid on pay_day
    (customer 3 has no history -> zero-variance lateness 0), so the balance is -10k on bill_day..pay_day-1."""
    snap = make_snapshot()
    snap["balance"]["balance"] = 10000.0
    snap["order_book"] = []
    snap["unpaid_invoices"] = [{"id": 500 + k, "invoice_number": f"NB-5{k:02d}", "customer_id": 3, "customer_name": "Gamma Inc",
                                "issued_date": d(pay - 45), "due_date": d(pay), "amount": 20000.0, "amount_paid": 0.0,
                                "amount_outstanding": 20000.0, "status": "sent", "payment_terms_days": 45}
                               for k, (_, pay) in enumerate(dips)]
    snap["upcoming_bills"] = [{"id": 600 + k, "supplier_id": 9, "category": "raw_materials", "amount": 20000.0,
                               "bill_date": d(-1), "due_date": d(bill), "scheduled_pay_date": d(bill), "is_movable": True,
                               "is_recurring": False, "description": "linerboard", "supplier_name": "Mill Co"}
                              for k, (bill, _) in enumerate(dips)]
    return snap


class DailyTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = run()

    def test_daily_rows_and_headline(self):
        r = self.r
        self.assertEqual(len(r.daily), 91)
        first = r.daily[0]
        for k in ("date", "weekday", "p5", "p10", "p25", "p50", "p75", "p90", "p95", "p_negative", "p_below_buffer",
                  "expected_inflow", "expected_outflow", "events"):
            self.assertIn(k, first)
        self.assertEqual(first["date"], d(1))
        self.assertEqual(r.p_shortfall_91d, r.p_shortfall)
        self.assertGreaterEqual(r.p_shortfall_91d, max(x["p_shortfall"] for x in r.daily))
        self.assertIsNotNone(r.riskiest_day)
        self.assertIn("Payroll $30.0k", r.daily[6]["events"])                 # day 7
        self.assertTrue(any("NB-101 due" in e for e in r.daily[9]["events"]))  # day 10

    def test_weekly_is_the_aggregation_of_daily(self):
        r = self.r
        for w in r.weekly:
            days = r.daily[7 * (w["week"] - 1):7 * w["week"]]
            self.assertAlmostEqual(w["expected_inflow"], round(sum(x["expected_inflow"] for x in days), 2), places=2)
            self.assertAlmostEqual(w["expected_outflow"], round(sum(x["expected_outflow"] for x in days), 2), places=2)
            for p in (5, 10, 25, 50, 75, 90, 95):
                self.assertEqual(w[f"end_p{p}"], days[-1][f"p{p}"])
            self.assertGreaterEqual(w["p_negative"] + 1e-9, max(x["p_negative"] for x in days))
            self.assertLessEqual(w["low_p50"], min(x["p50"] for x in days) + 1e-6)
            self.assertEqual(w["max_daily_p_negative"], max(x["p_negative"] for x in days))

    def test_to_dict_is_json_safe_and_complete(self):
        d_ = self.r.to_dict()
        json.dumps(d_)
        for k in ("daily", "weekly", "gaps", "needs_action", "p_shortfall_91d", "riskiest_day", "first_risky_day",
                  "action", "daily_bands", "p_shortfall", "riskiest_week"):
            self.assertIn(k, d_)

    def test_summary_text_names_gap_dates_and_causes(self):
        text = self.r.summary_text()
        if self.r.gaps:
            self.assertIn(self.r.gaps[0]["start"], text)
            self.assertIn("Top causes", text)


class GapDetectionTests(unittest.TestCase):
    def test_window_merging_rule(self):
        p = [0] * 20
        for k in (3, 4, 8, 9, 15):
            p[k - 1] = 0.5
        self.assertEqual(detect_windows(p, 0.1, 2), [(3, 4), (8, 9), (15, 15)])
        self.assertEqual(detect_windows(p, 0.1, 3), [(3, 9), (15, 15)])

    def test_two_separate_dips_give_two_gaps(self):
        r = run(dips_snapshot([(10, 12), (40, 43)]), zero_variance_config(), n=50)
        self.assertEqual([(g["start_day"], g["end_day"]) for g in r.gaps], [(10, 11), (40, 42)])
        g = r.gaps[0]
        self.assertEqual(g["p_negative"], 1.0)
        self.assertEqual(g["lowest_p50"], -10000.0)
        self.assertEqual(g["days_below_p50"], 2)
        kinds = {(c["type"], c.get("bill_id") or c.get("invoice_id")) for c in g["causes"]}
        self.assertIn(("outflow", 600), kinds)
        self.assertNotIn(("inflow", 500), kinds)      # paid exactly on its due date, after the dip: not a cause

    def test_dips_one_day_apart_merge(self):
        r = run(dips_snapshot([(10, 12), (13, 15)]), zero_variance_config(), n=50)
        self.assertEqual([(g["start_day"], g["end_day"]) for g in r.gaps], [(10, 14)])
        self.assertEqual(r.gaps[0]["days_below_p50"], 4)

    def test_healthy_business_is_monitor_only(self):
        snap = make_snapshot()
        snap["balance"]["balance"] = 500000.0
        r = run(snap)
        self.assertFalse(r.needs_action)
        self.assertEqual(r.action, "monitor")
        self.assertEqual(r.gaps, [])
        self.assertIn("monitor", r.summary_text())


class GapFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inp = build_inputs(AS_OF, snapshot=make_snapshot(), signals=[], config=DEFAULT)

    def test_same_seed_gives_identical_baseline(self):
        a = api.run_forecast(inputs=self.inp, n=2000, seed=9)
        b = api.run_forecast(inputs=self.inp, n=2000, seed=9)
        self.assertEqual(a.daily, b.daily)
        self.assertEqual(a.gaps, b.gaps)
        rows = api.rank_fixes(inputs=self.inp, n=2000, seed=9)
        base = next(e for e in rows if e.is_baseline)
        self.assertEqual(base.p_shortfall_91d_before, a.p_shortfall_91d)
        self.assertEqual(base.p_shortfall_91d_after, a.p_shortfall_91d)

    def test_evaluate_reports_each_gap_and_touched_ids(self):
        r = api.run_forecast(inputs=self.inp, n=3000, seed=4)
        ev = api.evaluate_changes(changes=[C.MoveBillToDueDate(304), C.SendReminder(102)], inputs=self.inp, n=3000, seed=4)
        self.assertEqual([g["id"] for g in ev.gaps], [g["id"] for g in r.gaps])
        for g in ev.gaps:
            for k in ("p_negative", "depth_p50", "days_below_p50", "expected_shortfall"):
                self.assertIn(k, g["before"])
                self.assertIn(k, g["after"])
            self.assertGreaterEqual(g["risk_removed"], 0)
        self.assertEqual(ev.touches["bill_ids"], [304])
        self.assertEqual(ev.touches["invoice_ids"], [102])
        self.assertIn("91-day risk", ev.expected_effect)

    def test_rank_fixes_rows_are_actionable(self):
        rows = api.rank_fixes(inputs=self.inp, n=2000, seed=4)
        self.assertTrue(any(e.label == "All free fixes" for e in rows))
        self.assertTrue(any(e.label.startswith("All free fixes + ") for e in rows))
        for e in rows:
            if not e.is_baseline:
                self.assertTrue(e.touches["levers"])
            self.assertIsInstance(e.needs_approval, bool)


if __name__ == "__main__":
    unittest.main()


class EntitySignalTests(unittest.TestCase):
    """Customer/supplier-level news from incidents: insolvency, lost customer, price change."""

    def sim(self, signals, cfg=DEFAULT):
        from forecast.engine import simulate
        inp = build_inputs(AS_OF, snapshot=make_snapshot(), signals=signals, config=cfg)
        return inp, simulate(inp, 3000, 3)

    def test_insolvency_raises_risk_and_drops_orders(self):
        _, base = self.sim([])
        inp, bust = self.sim([{"type": "insolvency", "customer_id": 3, "created_at": d(0)}])
        self.assertGreater(bust.shortfall.mean(), base.shortfall.mean())
        self.assertTrue(all(i.nonpay_prob >= 0.85 for i in inp.invoices if i.customer_id == 3 and i.kind == "open"))

    def test_lost_customer_stops_new_orders_but_keeps_confirmed_ones(self):
        inp0, base = self.sim([])
        inp, lost = self.sim([{"type": "customer_lost", "customer_id": 1, "created_at": d(0)}])
        self.assertIn(1, {m.customer_id for m in inp0.sales})
        self.assertNotIn(1, {m.customer_id for m in inp.sales})
        self.assertEqual(inp.invoice(201).amount, 15000.0)                    # confirmed order still ships
        self.assertLess(lost.inflow_mean.sum(), base.inflow_mean.sum())

    def test_price_change_increases_estimated_purchases(self):
        _, base = self.sim([])
        inp, hike = self.sim([{"type": "price_change", "category": "raw_materials", "pct": 0.5,
                               "effective_date": d(1), "created_at": d(0)}])
        self.assertGreater(inp.purchase_ratio, 0)
        self.assertGreater(hike.outflow_mean.sum(), base.outflow_mean.sum())
