"""Offline tests of the Monte Carlo engine on a hand-made snapshot (no database, no network)."""
import json
import time
import unittest
from datetime import date

import numpy as np

from forecast import api, changes as C
from forecast.config import DEFAULT, zero_variance_config
from forecast.engine import simulate
from forecast.inputs import build_inputs
from seed.projection import project
from tests.forecast_fixtures import AS_OF, d, make_snapshot

QUIET = DEFAULT.replace(include_future_sales=False, estimate_purchases=False, include_misc_outflows=False,
                        project_recurring=False)


def inputs(snap=None, cfg=QUIET, **kw):
    return build_inputs(AS_OF, snapshot=snap or make_snapshot(), signals=kw.pop("signals", []), config=cfg, **kw)


class ZeroVarianceTests(unittest.TestCase):
    def test_every_path_equals_the_deterministic_projection(self):
        snap = make_snapshot()
        inp = inputs(snap, zero_variance_config())
        sim = simulate(inp, 200, seed=3)
        self.assertTrue((sim.balance == sim.balance[0]).all(), "zero variance: all futures identical")
        late = {c: s["avg_days_late"] for c, s in snap["customer_stats"].items()}
        ref = project(AS_OF, snap["balance"]["balance"], snap["unpaid_invoices"] + snap["order_book"],
                      snap["upcoming_bills"], late, weeks=13)
        np.testing.assert_allclose(sim.balance[0, 6::7], [r["end_balance"] for r in ref], atol=1e-6)


class CashflowRuleTests(unittest.TestCase):
    def test_due_date_counted_once_and_missing_due_date_uses_terms(self):
        snap = make_snapshot()
        snap["unpaid_invoices"].append({"id": 105, "invoice_number": "NB-105", "customer_id": 1, "issued_date": d(5),
                                        "due_date": None, "amount": 1000.0, "amount_paid": 0.0, "status": "sent",
                                        "payment_terms_days": 30})
        inp = inputs(snap, zero_variance_config())
        sim = simulate(inp, 10, 1)
        self.assertEqual(inp.invoice(101).due_day, 10)            # due date used as is, no terms added
        self.assertTrue((sim.invoice_days["inv:101"] == 10 + 2).all())   # due + round(avg lateness 2)
        self.assertEqual(inp.invoice(105).due_day, 35)            # issued (day 5) + 30-day terms
        self.assertTrue((sim.invoice_days["inv:105"] == 37).all())

    def test_overdue_invoice_is_never_paid_before_day_one_and_sampling_is_conditional(self):
        inp = inputs()
        sim = simulate(inp, 5000, 7)
        days = sim.invoice_days["inv:102"]                         # Bravo, 20 days overdue, ~30 days late
        self.assertGreaterEqual(days.min(), 1)
        paid = days[days <= inp.horizon_days]
        # remaining lateness given > 20: Bravo pays ~27-33 days late, so about 10 days from now
        self.assertTrue(5 <= np.median(paid) <= 16, np.median(paid))

    def test_exhausted_history_falls_back_to_a_tail(self):
        snap = make_snapshot()
        snap["unpaid_invoices"][1]["due_date"] = d(-150)          # later than anything Bravo ever did
        sim = simulate(inputs(snap), 5000, 7)
        days = sim.invoice_days["inv:102"]
        self.assertGreaterEqual(days.min(), 1)
        self.assertGreater(np.std(days[days <= 91]), 3)            # spread out, not a spike on day 1

    def test_partially_paid_simulates_outstanding_only(self):
        inp = inputs()
        self.assertEqual(inp.invoice(104).amount, 8000.0)

    def test_bill_past_its_scheduled_date_is_paid_on_day_one(self):
        inp = inputs(snap=None, cfg=zero_variance_config())
        sim = simulate(inp, 1, 1)
        rent = next(b for b in inp.bills if b.bill_id == 305)
        self.assertLessEqual(rent.day, 0)
        self.assertAlmostEqual(sim.outflow_mean[0], 5000.0)

    def test_money_is_conserved_per_path(self):
        inp = inputs(cfg=QUIET.replace(variable_cv_default=0.0))
        sim = simulate(inp, 3000, 11)
        received = sum(sim.invoice_received[k] for k in sim.invoice_received)
        bills = sum(b.amount for b in inp.bills if max(b.day, 1) <= inp.horizon_days)
        np.testing.assert_allclose(sim.balance[:, -1] - inp.start_balance + bills, received, atol=1e-6)

    def test_future_dated_payment_does_not_leak_into_the_forecast(self):
        a = make_snapshot()
        b = make_snapshot()
        b["paid_invoice_history"].append({"invoice_number": "LEAK", "customer_id": 2, "due_date": d(-5),
                                          "paid_date": d(5), "days_late": 10})   # paid AFTER as_of
        ra = simulate(inputs(a), 2000, 5)
        rb = simulate(inputs(b), 2000, 5)
        np.testing.assert_array_equal(ra.balance, rb.balance)

    def test_determinism_and_seed_sensitivity(self):
        inp = inputs(cfg=DEFAULT)
        s1, s2, s3 = simulate(inp, 4000, 42), simulate(inp, 4000, 42), simulate(inp, 4000, 43)
        np.testing.assert_array_equal(s1.balance, s2.balance)
        self.assertFalse(np.array_equal(s1.balance, s3.balance))
        self.assertLess(abs(s1.shortfall.mean() - s3.shortfall.mean()), 0.03)
        self.assertLess(abs(np.median(s1.balance[:, -1]) - np.median(s3.balance[:, -1])), 2500)

    def test_common_random_numbers_leave_paths_identical_before_the_change(self):
        inp = inputs(cfg=DEFAULT)
        base = simulate(inp, 2000, 9)
        moved = simulate(C.MoveBillToDueDate(304).apply(inp), 2000, 9)
        old_day = 5
        np.testing.assert_array_equal(base.balance[:, :old_day - 1], moved.balance[:, :old_day - 1])
        self.assertFalse(np.array_equal(base.balance[:, old_day - 1], moved.balance[:, old_day - 1]))

    def test_future_sales_add_inflows_only_when_enabled(self):
        on = simulate(inputs(cfg=QUIET.replace(include_future_sales=True)), 2000, 1)
        off = simulate(inputs(), 2000, 1)
        self.assertGreater(on.inflow_mean.sum(), off.inflow_mean.sum())

    def test_variable_bill_noise_only_on_estimates(self):
        snap = make_snapshot()
        inp = inputs(snap, cfg=QUIET)
        noisy = {b.bill_id: b.cv for b in inp.bills}
        self.assertGreater(noisy[302], 0)         # future-dated wages: an estimate
        self.assertEqual(noisy[304], 0)           # received supplier bill: known amount
        self.assertEqual(noisy[305], 0)           # rent: fixed by contract


class SignalTests(unittest.TestCase):
    def p(self, signals):
        return simulate(inputs(signals=signals, cfg=DEFAULT), 4000, 21).shortfall.mean()

    def test_promise_after_the_gap_raises_risk_and_before_lowers_it(self):
        base = self.p([])
        # The dip is the day-35 payroll. NB-102 normally lands ~day 10 (before it); NB-103 ~day 51 (after it).
        late = self.p([{"type": "promise", "invoice_number": "NB-102", "promised_date": d(60), "created_at": AS_OF.isoformat()}])
        early = self.p([{"type": "promise", "invoice_number": "NB-103", "promised_date": d(30), "created_at": AS_OF.isoformat()}])
        self.assertGreater(late, base)
        self.assertLess(early, base)

    def test_signal_created_after_as_of_is_ignored(self):
        inp = inputs(signals=[{"type": "promise", "invoice_number": "NB-102", "promised_date": d(3), "created_at": d(1)}])
        self.assertEqual(inp.signals_applied, [])

    def test_dispute_removes_the_disputed_amount(self):
        inp = inputs(signals=[{"type": "dispute", "invoice_number": "NB-103", "disputed_amount": 10000, "created_at": d(0)}])
        self.assertEqual(inp.invoice(103).amount, 30000.0)

    def test_remittance_lands_on_its_date(self):
        inp = inputs(signals=[{"type": "remittance", "invoice_number": "NB-102", "promised_date": d(2), "created_at": d(0)}])
        sim = simulate(inp, 500, 1)
        self.assertTrue((sim.invoice_days["inv:102"] == 2).all())

    def test_missed_payment_evidence_does_not_carry_forward_as_fresh_cash(self):
        inp = inputs(signals=[
            {"type": "promise", "invoice_number": "NB-102", "promised_date": d(-1), "created_at": d(-3)},
            {"type": "remittance", "invoice_number": "NB-103", "promised_date": d(-1), "created_at": d(-1)},
        ])
        self.assertEqual(inp.signals_applied, [])
        self.assertIsNone(inp.invoice(103).forced_day)
        self.assertTrue(any("promised date passed" in msg for msg in inp.warnings))

    def test_stated_terms_move_the_due_date(self):
        inp = inputs(signals=[{"type": "terms", "customer_id": 3, "terms_days": 75, "created_at": d(0)}])
        self.assertEqual(inp.invoice(103).due_day, -5 + 75)

    def test_most_recent_signal_wins(self):
        inp = inputs(signals=[
            {"type": "promise", "invoice_number": "NB-102", "promised_date": d(3), "created_at": d(-3)},
            {"type": "promise", "invoice_number": "NB-102", "promised_date": d(60), "created_at": d(-1)}])
        self.assertEqual(next(s for s in inp.signals_applied if s.get("type") == "promise")["promised_date"], d(60))


class LeverTests(unittest.TestCase):
    def setUp(self):
        self.inp = inputs(cfg=DEFAULT)

    def ev(self, levers):
        return api.evaluate_changes(changes=levers, inputs=self.inp, n=3000, seed=4)

    def test_move_bill_never_increases_risk(self):
        e = self.ev([C.MoveBillToDueDate(304)])
        self.assertLessEqual(e.p_shortfall_after, e.p_shortfall_before)
        self.assertTrue(e.free)
        self.assertEqual(e.expected_cost, 0)

    def test_overdraft_monotone_and_huge_overdraft_removes_risk(self):
        small, big, huge = (self.ev([C.Overdraft(limit=x)]) for x in (5000, 30000, 1e9))
        self.assertLessEqual(big.p_shortfall_after, small.p_shortfall_after)
        self.assertEqual(huge.p_shortfall_after, 0.0)
        self.assertGreater(huge.expected_cost, 0)
        self.assertTrue(huge.needs_approval)

    def test_reminder_never_increases_risk(self):
        e = self.ev([C.SendReminder(102)])
        self.assertLessEqual(e.p_shortfall_after, e.p_shortfall_before)

    def test_invoice_finance_and_discount_have_costs(self):
        fin = self.ev([C.InvoiceFinance([103])])
        disc = self.ev([C.EarlyPaymentDiscount(103, pct=0.02, accept_prob=1.0)])
        self.assertGreater(fin.expected_cost, 0)
        self.assertAlmostEqual(disc.expected_cost, 800.0, delta=1)          # always accepted: 2% of $40k
        self.assertLessEqual(fin.p_shortfall_after, fin.p_shortfall_before)

    def test_rank_fixes_has_baseline_plan_and_ranking(self):
        evals = api.rank_fixes(inputs=self.inp, n=2000, seed=4)
        plan = next(e for e in evals if e.is_plan)
        base = next(e for e in evals if e.is_baseline)
        self.assertTrue(plan.meets_target)
        self.assertEqual(base.p_shortfall_after, base.p_shortfall_before)
        self.assertEqual([e.rank for e in evals], list(range(1, len(evals) + 1)))
        keys = [(round(e.p_shortfall_after, 2), round(e.expected_cost, 2)) for e in evals]
        self.assertEqual(keys, sorted(keys))
        self.assertTrue(any(e.free and not e.is_baseline for e in evals))

    def test_size_facility_hits_target(self):
        out = api.size_facility(inputs=self.inp, kind="overdraft", n=3000, seed=4)
        self.assertLessEqual(out["p_shortfall_after"], 0.05 + 1e-9)


class ResultTests(unittest.TestCase):
    def test_result_is_json_serialisable_and_complete(self):
        r = api.run_forecast(inputs=inputs(cfg=DEFAULT), n=2000, seed=1)
        json.dumps(r.to_dict())
        self.assertEqual(len(r.weekly), 13)
        w = r.weekly[0]
        self.assertLessEqual(w["low_p5"], w["low_p50"])
        self.assertLessEqual(w["low_p50"], w["end_p50"] + 1e-6)     # the week's low can't exceed its end
        self.assertIn("customer", r.drivers[0])
        self.assertTrue(r.summary_text().startswith("Forecast as of"))
        self.assertEqual(r.as_of, AS_OF.isoformat())

    def test_performance_5000_sims(self):
        inp = inputs(cfg=DEFAULT)
        t = time.perf_counter()
        simulate(inp, 5000, 1)
        self.assertLess(time.perf_counter() - t, 2.0)


if __name__ == "__main__":
    unittest.main()
