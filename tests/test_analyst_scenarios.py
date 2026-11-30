"""Repeatable payroll scenarios using local incident fixtures and the real forecast."""
import json
import unittest
from unittest.mock import patch

from app import cash_risk_analyst as analyst, db
from forecast import run_forecast
from forecast.changes import Overdraft
from forecast.inputs import build_inputs
from test_cash_risk_analyst import AS_OF, CONFIG, d, payroll_snapshot


def run_scenario(case, model_responder=None):
    snapshot = payroll_snapshot()
    payroll, linerboard, ink = snapshot["upcoming_bills"]
    healthy = dict(snapshot, upcoming_bills=[payroll])
    promise = {"invoice_id": 101, "type": "promise", "created_at": d(0), "validation_status": "validated",
               "promised_date": d(4), "evidence": f"NB-101 will be paid on {d(4)}.", "source_email_id": "promise-1"}
    before = run_forecast(inputs=build_inputs(AS_OF, snapshot=healthy, signals=[promise], config=CONFIG))
    snapshot["upcoming_bills"] = [payroll, dict(linerboard, bill_date=d(0)), dict(ink, bill_date=d(0))]
    snapshot["credit_facilities"][1]["id"] = 402
    dispute = {"invoice_id": 101, "type": "dispute", "created_at": d(0), "validation_status": "validated",
               "disputed_amount": 16000, "evidence": "We dispute $16000 of NB-101.", "source_email_id": "dispute-1"}
    incidents = ["Two supplier bills for $18,000 and $10,000 enter the ledger scheduled before their due dates."]
    if case != "free":
        incidents.append("The customer disputes $16,000 of NB-101 and the forecast uses the newer evidence.")
    if case == "unresolved":
        snapshot["upcoming_bills"].append(dict(payroll, id=310, amount=150000, category="hst", bill_date=d(0), is_recurring=False,
                                             description="Unexpected CRA reassessment"))
        incidents.append("An unexpected $150,000 CRA reassessment falls on payroll day and cannot be moved.")

    def respond(messages):
        first = json.loads(messages[0]["content"])
        outputs = [json.loads(row["output"]) for row in messages if row.get("type") == "function_call_output"]
        choices = [
            ("inspect_gap", {"gap_id": first["forecast"]["gaps"][0]["id"]}),
            ("inspect_record", {"record_type": "invoice", "record_id": 101}),
            ("inspect_record", {"record_type": "invoice" if case == "mixed" else "bill",
                                "record_id": {"free": 304, "mixed": 102, "unresolved": 310}[case]}),
            ("test_fixes", {"bill_ids": [304]}),
            ("test_fixes", {"bill_ids": [306]}),
            ("test_fixes", {"bill_ids": [304, 306]}),
        ]
        if case == "mixed":
            choices += [
                ("test_fixes", {"bill_ids": [304, 306], "finance_invoice_ids": [102]}),
                ("test_fixes", {"bill_ids": [304, 306], "overdraft_limit": 3000}),
            ]
        elif case == "unresolved":
            choices += [
                ("test_supplier_split", {"bill_id": 304, "bill_ids": [306], "installments": [
                    {"pay_on": d(25), "amount": 3000}, {"pay_on": d(42), "amount": 15000},
                ]}),
                ("test_fixes", {"bill_ids": [304, 306], "overdraft_limit": 50000, "finance_invoice_ids": [102]}),
                ("report_unresolved", {"rationale": "The tax reassessment and payroll land together. The supplier split "
                  "helps cash timing if agreed, and using both recorded facilities still leaves an uncovered gap. "
                  "Ask the owner for additional committed funds by payroll and confirm whether the CRA offers a payment arrangement."}),
            ]
        turn = len(outputs)
        if turn < len(choices):
            name, args = choices[turn]
        else:
            name, args = "recommend_tested_plan", {
                "test_id": outputs[-1]["best_test_id"],
                "rationale": ("Move both scheduled payments to their due dates. The free bundle meets the limit."
                              if case == "free" else "The two moves plus the $3,000 overdraft meet the limit at the lowest "
                              "tested cost. Ask the client to approve the bundle."),
            }
        return {"output": [{"type": "function_call", "name": name, "call_id": f"scenario-{turn}",
                            "arguments": json.dumps(args)}]}

    signals = [promise if case == "free" else dispute]
    report = analyst.investigate(AS_OF, snapshot, signals, model_responder or respond, config=CONFIG,
                                 trigger="bill" if case != "mixed" else "email")
    report.update(case_key=f"local-payroll-{case}", before_incident_risk=before.p_shortfall_91d, incidents=incidents)
    recommendation = report.get("recommendation")
    if recommendation:
        recommendation["plan_id"] = report["case_key"]
        actions = recommendation["actions"]
        dates = {action["target_id"]: action["new_pay_date"] for action in actions
                 if action["type"] == "reschedule_bill" and "verification_needed" not in action}
        if all(action["type"] == "overdraft" or action["target_id"] in dates for action in actions):
            applied = dict(snapshot, upcoming_bills=[dict(row, scheduled_pay_date=dates[row["id"]])
                           if row["id"] in dates else row for row in snapshot["upcoming_bills"]])
            inputs = build_inputs(AS_OF, snapshot=applied, signals=signals, config=CONFIG)
            line = [Overdraft(limit=action["limit"]) for action in actions if action["type"] == "overdraft"]
            after = run_forecast(inputs=inputs, changes=line)
            report["simulated_execution"] = {
                "status": "applied_in_fixture" if actions else "no_actions",
                "assumed_client_approval": recommendation["status"] == "awaiting_approval",
                "bill_dates": dates, "risk_after": after.p_shortfall_91d,
            }
    return report


class AnalystScenarioTest(unittest.TestCase):
    def test_bounded_shortlist_against_scripted_free_plan(self):
        def choose_shortlist(messages):
            tool_outputs = [json.loads(row["output"]) for row in messages if row.get("type") == "function_call_output"]
            if not tool_outputs:
                gap_id = json.loads(messages[0]["content"])["forecast"]["gaps"][0]["id"]
                name, arguments = "inspect_gap", {"gap_id": gap_id}
            elif len(tool_outputs) == 1:
                name, arguments = "test_free_shortlist", {}
            else:
                name = "recommend_tested_plan"
                arguments = {"test_id": tool_outputs[-1]["best_test_id"], "rationale": "Use the lowest-cost fit."}
            return {"output": [{"type": "function_call", "name": name, "arguments": json.dumps(arguments),
                                "call_id": f"shortlist-{len(tool_outputs)}"}]}

        scripted = run_scenario("free")
        shortlist = run_scenario("free", model_responder=choose_shortlist)
        batch = shortlist["trace"][1]["result"]
        self.assertLessEqual(len(batch["plans"]), 3)
        self.assertTrue(batch["free_comparison_complete"])
        self.assertTrue(batch["plans"][0]["prerequisite_tests"])
        self.assertEqual(shortlist["recommendation"]["test"]["p_shortfall_91d_after"],
                         scripted["recommendation"]["test"]["p_shortfall_91d_after"])
        self.assertLess(len(shortlist["trace"]), len(scripted["trace"]))

    def test_issues_exercise_free_paid_and_unresolved_paths(self):
        free, mixed, hard = (run_scenario(case) for case in ("free", "mixed", "unresolved"))
        for report in (free, mixed, hard):
            self.assertLessEqual(report["before_incident_risk"], CONFIG.risk_threshold)
            self.assertGreater(report["baseline"]["risk_91d"], CONFIG.risk_threshold)
        self.assertEqual(free["recommendation"]["status"], "awaiting_approval")
        self.assertEqual(len(free["recommendation"]["actions"]), 2)
        self.assertEqual(free["simulated_execution"]["risk_after"], free["recommendation"]["test"]["p_shortfall_91d_after"])
        self.assertEqual(mixed["recommendation"]["status"], "awaiting_approval")
        self.assertEqual(mixed["recommendation"]["actions"][-1]["type"], "overdraft")
        self.assertTrue(mixed["simulated_execution"]["assumed_client_approval"])
        self.assertEqual(mixed["simulated_execution"]["risk_after"], mixed["recommendation"]["test"]["p_shortfall_91d_after"])
        split = next(row["result"] for row in hard["trace"] if row["tool"] == "test_supplier_split")
        self.assertLess(split["supplier_outcomes"]["agrees"]["expected_gap_after"], split["expected_gap_after"])
        self.assertEqual(hard["recommendation"]["status"], "unresolved")
        self.assertGreater(hard["recommendation"]["remaining_funding"], 0)
        self.assertEqual(hard["recommendation"]["actions"], [])
        self.assertEqual(hard["simulated_execution"]["status"], "no_actions")

    def test_forecast_replaces_original_bill_with_only_remaining_installments(self):
        snapshot = payroll_snapshot()
        original = snapshot["upcoming_bills"][1]
        snapshot["upcoming_bills"] = db._expand_bill_payments([original], {original["id"]: [
            {"installment_id": 1, "pay_on": d(3), "remaining_amount": 0.0},
            {"installment_id": 2, "pay_on": d(10), "remaining_amount": 2000.0},
            {"installment_id": 3, "pay_on": d(15), "remaining_amount": 6000.0},
        ]}, d(91), planned_cutoff=True)
        inputs = build_inputs(AS_OF, snapshot=snapshot, signals=[], config=CONFIG)
        result = run_forecast(inputs=inputs)
        self.assertEqual([(bill.installment_id, bill.is_movable) for bill in inputs.bills], [(2, False), (3, False)])
        self.assertEqual(len({bill.key for bill in inputs.bills}), 2)
        self.assertEqual([(row["day"], row["expected_outflow"]) for row in result.daily
                          if row["expected_outflow"]], [(10, 2000.0), (15, 6000.0)])

    def test_tool_limit_hands_off_the_tested_result_without_another_model_turn(self):
        with patch.object(analyst, "MAX_TOOL_CALLS", 6):
            free = run_scenario("free")
        self.assertEqual(free["recommendation"]["selection_source"], "simulator_at_tool_limit")
        self.assertEqual(free["recommendation"]["status"], "awaiting_approval")
        with patch.object(analyst, "MAX_TOOL_CALLS", 8):
            hard = run_scenario("unresolved")
        self.assertEqual(hard["recommendation"]["selection_source"], "simulator_at_tool_limit")
        self.assertEqual(hard["recommendation"]["actions"], [])
        self.assertIn("additional liquidity", hard["recommendation"]["follow_up"])

    def test_bundle_runs_missing_free_comparisons_inside_the_tool_call(self):
        def respond(messages):
            context = json.loads(messages[0]["content"])
            if len(messages) == 1:
                name = "inspect_gap"
                arguments = {"gap_id": context["forecast"]["gaps"][0]["id"]}
            else:
                name = "test_fixes"
                arguments = {"bill_ids": [304, 306], "overdraft_limit": 3000}
            return {"output": [{"type": "function_call", "name": name, "call_id": name,
                                "arguments": json.dumps(arguments)}]}

        with patch.object(analyst, "MAX_TOOL_CALLS", 2):
            result = run_scenario("mixed", respond)
        self.assertNotIn("investigation_status", result)
        self.assertEqual(len(result["trace"]), 2)
        plan = result["recommendation"]
        self.assertEqual(plan["status"], "awaiting_approval")
        tests = plan["test"]["prerequisite_tests"]
        self.assertEqual([[action["target_id"] for action in test["actions"]] for test in tests],
                         [[304], [306], [304, 306]])
        self.assertEqual([test["comparison_cost"] for test in tests], [0, 0, 0])
        self.assertLessEqual(plan["test"]["p_shortfall_91d_after"], CONFIG.shortfall_target)

    def test_exhaustion_reports_progress_and_keeps_unchecked_plans_out_of_the_queue(self):
        def respond(_):
            return {"output": [{"type": "function_call", "name": "test_fixes", "call_id": "first-test",
                                "arguments": '{"bill_ids":[304]}'}]}

        with patch.object(analyst, "MAX_TOOL_CALLS", 1):
            result = run_scenario("free", respond)
        self.assertEqual(result["investigation_status"], "incomplete")
        self.assertNotIn("recommendation", result)
        self.assertEqual(result["investigation_progress"], {
            "tool_calls_used": 1, "tool_call_limit": 1, "valid_plan_tests": 1,
            "free_comparison_complete": False, "evidence_checks": 0,
        })

    def test_one_model_call_compares_plans_and_preserves_handoff_after_a_429(self):
        def respond(messages):
            outputs = [message for message in messages if message.get("type") == "function_call_output"]
            if not outputs:
                gap = json.loads(messages[0]["content"])["forecast"]["gaps"][0]
                name, arguments = "inspect_gap", {"gap_id": gap["id"]}
            elif len(outputs) == 1:
                name, arguments = "test_plans", {"plans": [
                    {"bill_ids": [304]},
                    {"bill_ids": [306]},
                    {"bill_ids": [304, 306]},
                    {"bill_ids": [304, 306], "overdraft_limit": 3000},
                ]}
            else:
                raise analyst.AdaptionRateLimitError(analyst.DEFAULT_MODEL, 60)
            return {"output": [{"type": "function_call", "name": name, "call_id": name,
                                "arguments": json.dumps(arguments)}]}

        result = run_scenario("mixed", respond)
        self.assertEqual(len(result["trace"]), 2)
        tests = result["trace"][1]["result"]["plans"]
        self.assertEqual(len(tests), 4)
        self.assertEqual([test["test_id"] for test in tests], [1, 2, 3, 4])
        self.assertEqual(result["provider_limit"]["retry_after_seconds"], 60)
        self.assertNotIn("investigation_status", result)
        self.assertEqual(result["recommendation"]["status"], "awaiting_approval")
        self.assertEqual(result["recommendation"]["selection_source"], "simulator_at_provider_limit")

    def test_overdraft_sizing_finds_the_smallest_limit_on_the_tested_paths(self):
        def respond(messages):
            outputs = [json.loads(item["output"]) for item in messages if item.get("type") == "function_call_output"]
            if not outputs:
                gap = json.loads(messages[0]["content"])["forecast"]["gaps"][0]
                name, args = "inspect_gap", {"gap_id": gap["id"]}
            elif len(outputs) == 1:
                name, args = "test_fixes", {"bill_ids": [304, 306], "size_overdraft": True}
            else:
                limit = outputs[-1]["overdraft_sizing"]["tested_limit"]
                name, args = "test_fixes", {"bill_ids": [304, 306], "overdraft_limit": round(limit - .01, 2)}
            return {"output": [{"type": "function_call", "name": name, "call_id": f"size-{len(outputs)}",
                                "arguments": json.dumps(args)}]}

        with patch.object(analyst, "MAX_TOOL_CALLS", 3):
            result = run_scenario("mixed", respond)
        _, automatic, smaller = [row["result"] for row in result["trace"]]
        self.assertTrue(automatic["meets_target"])
        self.assertTrue(automatic["needs_approval"])
        self.assertLess(automatic["overdraft_sizing"]["tested_limit"], 3000)
        self.assertFalse(smaller["meets_target"])
        self.assertEqual(result["recommendation"]["status"], "awaiting_approval")

    def test_provider_limit_without_a_verified_plan_keeps_the_case_retryable(self):
        def respond(_):
            raise analyst.AdaptionRateLimitError(analyst.DEFAULT_MODEL, 60)

        result = run_scenario("mixed", respond)
        self.assertEqual(result["investigation_status"], "provider_error")
        self.assertEqual(result["investigation_progress"]["valid_plan_tests"], 0)
        self.assertNotIn("recommendation", result)


if __name__ == "__main__":
    print(json.dumps({case: run_scenario(case) for case in ("free", "mixed", "unresolved")}, indent=2))
