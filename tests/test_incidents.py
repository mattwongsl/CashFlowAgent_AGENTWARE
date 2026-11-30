"""Healthy baseline + incident injector (seeded database, healthy mode; skipped otherwise).

Every test starts and ends with no injected incidents.
"""
import os
import unittest

from dotenv import load_dotenv

load_dotenv()
HAVE_DB = bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_KEY") and os.getenv("SUPABASE_DB_URL"))


def _mode() -> str:
    if not HAVE_DB:
        return ""
    try:
        from app import db
        return db.get_seed_meta().get("mode", "story")
    except Exception:
        return ""


@unittest.skipUnless(_mode() == "healthy", "needs a healthy-mode seed (python -m seed.seed --reset)")
class IncidentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import db
        cls.db = db
        cls.today = db.get_current_balance()["date"]

    def setUp(self):
        self.clear()

    def tearDown(self):
        self.clear()

    def clear(self):
        from db.connection import get_connection
        from db.reset import remove_incidents
        with get_connection() as conn:
            remove_incidents(conn)

    def counts(self):
        from db.connection import get_connection
        with get_connection() as conn:
            return conn.execute("select (select count(*) from emails), (select count(*) from bills), "
                                "(select count(*) from invoices), (select count(*) from purchase_orders)").fetchone()

    def oracle(self):
        return [{**s, "created_at": i["as_of"]} for i in self.db.get_incident_ground_truth(self.today)
                for s in i.get("expected_signals") or []]

    def test_healthy_baseline_says_monitor(self):
        from forecast import api
        r = api.run_forecast(self.today, n=3000, seed=42)
        self.assertFalse(r.needs_action, r.p_shortfall_91d)
        self.assertEqual(r.gaps, [])
        self.assertGreater(min(d["p50"] for d in r.daily), 0)

    def test_demo_scenario_needs_action_and_is_fixable_without_borrowing(self):
        from forecast import api, changes as C
        from forecast.engine import simulate
        from forecast.inputs import build_inputs
        from seed import incidents as I
        I.inject(I.SCENARIOS["demo"])
        bills_only = api.run_forecast(self.today, n=3000, seed=42)           # the repair alone is absorbed
        inp = build_inputs(self.today, extra_signals=self.oracle())          # + the late-payment email understood
        full = api.run_forecast(inputs=inp, n=3000, seed=42)
        self.assertTrue(full.needs_action)
        self.assertGreater(full.p_shortfall_91d, bills_only.p_shortfall_91d)
        self.assertTrue(full.gaps)
        late = next(i for i in self.db.get_incident_ground_truth() if i["kind"] == "late_payment")
        causes = {c.get("invoice_number") for g in full.gaps for c in g["causes"]}
        self.assertIn(late["params"]["invoice"], causes)
        free, paid = api.candidate_fixes(inp, simulate(inp, 3000, 42))
        no_bank = [lv for lv in free + paid if not C.borrows(lv)]
        ev = api.evaluate_changes(changes=no_bank, inputs=inp, n=3000, seed=42)
        self.assertLessEqual(ev.p_shortfall_after, inp.config.risk_threshold)   # back to "monitor" without the bank

    def test_demo3_is_the_hard_case(self):
        from forecast import api
        from forecast.inputs import build_inputs
        from seed import incidents as I
        I.inject(I.SCENARIOS["demo3"])
        inp = build_inputs(self.today, extra_signals=self.oracle())          # bills + the late-payment email understood
        full = api.run_forecast(inputs=inp, n=3000, seed=42)
        self.assertTrue(full.needs_action)
        self.assertGreater(full.p_shortfall_91d, 0.15)                       # clearly worse than the demo case

    def test_random_mode_is_reproducible(self):
        from seed import incidents as I
        a = [i.title for i in I.inject_random(3, 11, dry_run=True)]
        b = [i.title for i in I.inject_random(3, 11, dry_run=True)]
        c = [i.title for i in I.inject_random(3, 12, dry_run=True)]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_every_kind_injects_and_clear_removes_every_row(self):
        from seed import incidents as I
        before = self.counts()
        incs = I.inject([(k, {}) for k in I.BUILDERS], seed=3)
        self.assertEqual(len(incs), len(I.BUILDERS))
        after = self.counts()
        self.assertGreater(after[0], before[0])                                 # emails
        self.assertGreater(after[1], before[1])                                 # bills
        self.clear()
        self.assertEqual(self.counts(), before)

    def test_injected_emails_look_like_normal_mail_to_the_agent(self):
        from seed import incidents as I
        incs = I.inject(I.SCENARIOS["demo"], seed=5)
        ids = {m for i in self.db.get_incident_ground_truth() for m in i["affected"]["email_message_ids"]}
        inbox = [e for e in self.db.get_unprocessed_emails() if e["message_id"] in ids]
        self.assertEqual(len(inbox), len([e for i in incs for e in i.emails]))
        for e in inbox:
            self.assertFalse(any(k.startswith("gt_") for k in e))
            self.assertEqual(e["source"], "seed")
            self.assertNotIn("inc", e["message_id"].split("@")[0])


if __name__ == "__main__":
    unittest.main()
