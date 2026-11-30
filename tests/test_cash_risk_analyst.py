import json
import unittest
from unittest.mock import patch

import httpx

from app import cash_risk_analyst as analyst
from forecast import DEFAULT
from forecast_fixtures import AS_OF, d, make_snapshot


CONFIG = DEFAULT.replace(include_future_sales=False, estimate_purchases=False, project_recurring=False,
                         include_misc_outflows=False, shortfall_target=0.10)


def payroll_snapshot():
    snapshot = make_snapshot(balance={"date": d(0), "balance": 41000}, order_book=[])
    major, backup = snapshot["unpaid_invoices"][:2]
    major.update(amount=30000, amount_outstanding=30000, due_date=d(8))
    backup.update(amount=38000, amount_outstanding=38000, due_date=d(-17))
    snapshot["unpaid_invoices"] = [major, backup]
    payroll = dict(snapshot["upcoming_bills"][0], amount=40000)
    early = dict(snapshot["upcoming_bills"][3], amount=18000, scheduled_pay_date=d(5), due_date=d(22))
    late = dict(early, id=306, amount=10000, scheduled_pay_date=d(6), due_date=d(24), description="ink")
    snapshot["upcoming_bills"] = [payroll, early, late]
    snapshot["credit_facilities"][0]["id"] = 401
    return snapshot


def run_payroll_case(evidence_type):
    signal = {"invoice_id": 101, "type": evidence_type, "created_at": d(0), "validation_status": "validated",
              "source_email_id": "message-1", "gt_story": "forbidden"}
    if evidence_type == "promise":
        signal.update(promised_date=d(4), evidence=f"We will pay NB-101 on {d(4)}.")
    else:
        signal.update(disputed_amount=16000, evidence="We dispute $16000.00 on NB-101.")
    future = dict(signal, created_at=d(2), evidence="future evidence")
    unvalidated = dict(signal, validation_status="legacy", evidence="unvalidated evidence")

    def respond(messages):
        outputs = [json.loads(row["output"]) for row in messages if row.get("type") == "function_call_output"]
        turn = len(outputs)

        def call(name, **arguments):
            return {"output": [{"type": "function_call", "name": name, "call_id": f"call-{turn}",
                                "arguments": json.dumps(arguments)}]}

        if turn == 0:
            context = json.loads(messages[0]["content"])
            return call("inspect_gap", gap_id=context["forecast"]["gaps"][0]["id"])
        if turn == 1:
            return call("inspect_record", record_type="invoice", record_id=101)
        if turn == 2:
            observed, = outputs[-1]["validated_signals"]
            if observed["type"] == "promise":
                return call("inspect_record", record_type="bill", record_id=304)
            return call("inspect_record", record_type="invoice", record_id=102)
        disputed = "invoice" in outputs[2]
        if turn == 3:
            return call("test_fixes", bill_ids=[306] if disputed else [304])
        if turn == 4:
            return call("test_fixes", bill_ids=[304] if disputed else [306])
        if turn == 5:
            return call("test_fixes", bill_ids=[304, 306])
        if not outputs[-1]["meets_target"] and turn == 6:
            return call("test_fixes", bill_ids=[304, 306], overdraft_limit=10000)
        if disputed and turn == 7:
            return call("test_fixes", bill_ids=[304, 306], overdraft_limit=20000)
        return call("recommend_tested_plan", test_id=outputs[-1]["best_test_id"], rationale=(
            "The dispute makes the receipt uncertain. The free moves leave excess risk, so use the lowest-cost "
            "tested overdraft that meets the limit. Owner approval is required." if disputed else
            "The dated promise is uncertain. Moving both bills covers payroll in enough simulated paths to "
            "meet the risk limit without borrowing."
        ))

    return analyst.investigate(AS_OF, payroll_snapshot(), [signal, future, unvalidated], respond, config=CONFIG)


class CashRiskAnalystTest(unittest.TestCase):
    def test_same_payroll_case_branches_on_the_email_and_hands_off_a_tested_bundle(self):
        promise, dispute = (run_payroll_case(kind) for kind in ("promise", "dispute"))
        for report in (promise, dispute):
            self.assertEqual(report["model"], "deepseek-v4-flash")
            self.assertEqual(report["status"], "act")
            self.assertEqual(len(report["forecast"]["details"]["daily"]), 91)
            self.assertEqual(len(report["forecast"]["weekly_summary"]), 13)
            self.assertEqual(report["recommendation"]["evidence_trace_indices"], [1, 2, 3])
            signals = report["trace"][1]["result"]["validated_signals"]
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0]["source_email_id"], "message-1")
            self.assertNotIn("forbidden", json.dumps(report))
            plans = [entry["result"] for entry in report["trace"] if entry["tool"] == "test_fixes"]
            self.assertEqual({tuple(bill["bill_id"] for bill in row["bill_moves"]) for row in plans[:3]},
                             {(304,), (306,), (304, 306)})
            self.assertTrue(report["recommendation"]["test"]["meets_target"])
        self.assertEqual(promise["trace"][2]["result"]["bill_id"], 304)
        self.assertEqual(dispute["trace"][2]["result"]["invoice"]["id"], 102)
        self.assertEqual(promise["recommendation"]["status"], "awaiting_approval")
        self.assertEqual(dispute["recommendation"]["status"], "awaiting_approval")
        self.assertEqual([a["target_id"] for a in promise["recommendation"]["actions"]], [304, 306])
        self.assertEqual(dispute["recommendation"]["actions"][-1]["target_id"], 401)
        self.assertEqual(dispute["recommendation"]["actions"][-1]["limit"], 10000)

    def test_review_tool_preserves_multiple_invoice_candidates(self):
        review = {"message_id": "review-1", "classification": "needs_review", "subject": "Payment update",
                  "received_at": d(0), "candidates": [{"invoice_number": "NB-101"}, {"invoice_number": "NB-102"}]}

        def respond(messages):
            if messages[-1].get("type") == "function_call_output":
                return {"output": [{"type": "message", "content": [
                    {"type": "output_text", "text": "Confirm which invoice the message refers to."},
                ]}]}
            return {"output": [{"type": "function_call", "name": "inspect_review_email", "call_id": "review",
                                "arguments": json.dumps({"message_id": review["message_id"]})}]}

        report = analyst.investigate(AS_OF, payroll_snapshot(), [], respond, config=CONFIG, review_emails=(review,))
        self.assertEqual(report["trace"][0]["result"]["candidates"], review["candidates"])
        self.assertNotIn("recommendation", report)

    def test_payment_and_cash_flow_hypotheses_are_measured_without_creating_actions(self):
        calls = [
            ("test_invoice_payment", {"invoice_id": 101, "pay_by": d(7), "late_payment_on": d(12), "bill_ids": [304]}),
            ("test_invoice_payment", {"invoice_id": 101, "pay_by": d(7), "bill_ids": [304]}),
            ("test_cash_flow_idea", {
                "bill_ids": [304], "verification_needed": "Confirm the owner can advance cash and agree repayment.",
                "cash_flows": [
                    {"date": d(6), "amount": 20000, "description": "Temporary cash advance from owner"},
                    {"date": d(25), "amount": -20000, "description": "Repay the advance"},
                ],
            }),
            ("recommend_tested_plan", {"test_id": 1, "rationale": "Use the temporary cash advance."}),
        ]

        def respond(messages):
            turn = sum(row.get("type") == "function_call_output" for row in messages)
            if turn == len(calls):
                return {"output": [{"type": "message", "content": [
                    {"type": "output_text", "text": "Ask whether the proposed cash advance is available."},
                ]}]}
            name, arguments = calls[turn]
            return {"output": [{"type": "function_call", "name": name, "call_id": f"call-{turn}",
                                "arguments": json.dumps(arguments)}]}

        report = analyst.investigate(AS_OF, payroll_snapshot(), [], respond, config=CONFIG)
        payment, stress, creative, rejected = [entry["result"] for entry in report["trace"]]
        on_time = payment["pays_on_deadline"]["deadline"]
        late = payment["misses_deadline"]["deadline"]
        self.assertEqual(on_time["date"], d(7))
        self.assertEqual(on_time["p50"] - late["p50"], 30000)
        self.assertLess(on_time["p_shortfall"], late["p_shortfall"])
        self.assertEqual(stress["misses_deadline"]["deadline"], late)
        self.assertGreater(stress["misses_deadline"]["expected_days_below_after"],
                           payment["misses_deadline"]["expected_days_below_after"])
        self.assertEqual([row["trace_index"] for row in report["hypotheses"]], [1, 2, 3])
        self.assertIsNone(creative["with_idea"]["expected_cost"])
        self.assertLess(creative["with_idea"]["p_shortfall_91d_after"], creative["without_idea"]["p_shortfall_91d_after"])
        self.assertEqual([change["amount"] for change in creative["with_idea"]["changes"] if "amount" in change],
                         [20000, -20000])
        self.assertIn("error", rejected)
        self.assertNotIn("recommendation", report)

    def test_model_can_test_collections_and_finance_with_free_actions(self):
        snapshot = payroll_snapshot()
        snapshot["credit_facilities"][1]["id"] = 402
        payment = {"invoice_id": 101, "pay_by": d(7)}
        calls = [
            ("list_cash_options", {"area": "receivables"}),
            ("inspect_record", {"record_type": "invoice", "record_id": 102}),
            ("test_fixes", {"bill_ids": [], "reminders": [payment]}),
            ("test_fixes", {"bill_ids": [304]}),
            ("test_fixes", {"bill_ids": [304], "reminders": [payment]}),
            ("test_fixes", {"bill_ids": [304], "discounts": [payment]}),
            ("test_fixes", {"bill_ids": [], "supplier_extensions": [{"bill_id": 304, "pay_on": d(31)}]}),
            ("test_fixes", {"bill_ids": [304], "reminders": [payment], "finance_invoice_ids": [102]}),
        ]

        def respond(messages):
            outputs = [json.loads(row["output"]) for row in messages if row.get("type") == "function_call_output"]
            turn = len(outputs)
            if turn == len(calls):
                name, arguments = "recommend_tested_plan", {"test_id": outputs[-1]["best_test_id"],
                                                               "rationale": "Use the lender-confirmed facility if approved."}
            else:
                name, arguments = calls[turn]
            return {"output": [{"type": "function_call", "name": name, "call_id": f"fix-{turn}",
                                "arguments": json.dumps(arguments)}]}

        report = analyst.investigate(AS_OF, snapshot, [], respond, config=CONFIG)
        options, _, reminder, bill, free, discount, extension, finance, recommendation = [
            row["result"] for row in report["trace"]]
        self.assertEqual(len(options["receivables"]), 2)
        self.assertEqual(reminder["actions"][0]["type"], "reminder")
        self.assertFalse(reminder["needs_approval"])
        self.assertTrue(free["free_comparison_complete"])
        self.assertEqual(free["p_shortfall_91d_after"], bill["p_shortfall_91d_after"])
        self.assertLess(free["customer_outcomes"]["pays_by_deadline"]["p_shortfall_91d_after"],
                        free["customer_outcomes"]["misses_deadline_and_remains_unpaid"]["p_shortfall_91d_after"])
        self.assertTrue(discount["needs_approval"])
        self.assertEqual(discount["expected_cost"], 0)
        self.assertEqual(discount["comparison_cost"], 600)
        self.assertEqual(discount["customer_outcomes"]["pays_by_deadline"]["expected_cost"], 600)
        self.assertEqual(discount["actions"][-1]["discounted_amount"], 29400)
        self.assertEqual(extension["actions"][0]["new_pay_date"], d(31))
        self.assertIn("supplier agrees", extension["actions"][0]["verification_needed"])
        self.assertTrue(extension["needs_approval"])
        self.assertEqual(extension["p_shortfall_91d_after"], report["baseline"]["risk_91d"])
        self.assertLess(extension["supplier_outcomes"]["agrees"]["p_shortfall_91d_after"],
                        extension["p_shortfall_91d_after"])
        finance_action = next(action for action in finance["actions"] if action["type"] == "invoice_finance")
        self.assertEqual(finance_action["advance_amount"], 32300)
        self.assertTrue(finance["needs_approval"])
        self.assertEqual(recommendation["status"], "awaiting_approval")
        self.assertEqual({action["type"] for action in recommendation["actions"]},
                         {"reschedule_bill", "reminder", "invoice_finance"})
        reminder_action = next(action for action in recommendation["actions"] if action["type"] == "reminder")
        self.assertEqual(payment["pay_by"], reminder_action["pay_by"])
        self.assertNotIn("draft_text", reminder_action)

    def test_adaption_retries_once_and_returns_the_tool_response(self):
        status_codes = iter((429, 200))

        def handler(request):
            code = next(status_codes)
            return httpx.Response(code, headers={"Retry-After": "0"}, json={"output": []})

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            self.assertEqual(analyst.request_adaption(client, "test-key", analyst.DEFAULT_MODEL, []), {"output": []})

    def test_adaption_preserves_inference_cooldown_from_the_body(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(429, headers={"x-ratelimit-remaining": "23"},
                                  json={"message": "Inference rate limit reached for this user; retry after 60 seconds"})

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(analyst.AdaptionRateLimitError) as caught:
                analyst.request_adaption(client, "test-key", analyst.DEFAULT_MODEL, [])
        self.assertEqual(caught.exception.retry_after_seconds, 60)
        self.assertEqual(len(requests), 1)

    def test_model_context_summarizes_risky_days_and_keeps_tool_result_pairing(self):
        days = [{"date": d(day), "p_shortfall": day / 10, "p50": 0, "expected_inflow": 0,
                 "expected_outflow": 0, "event_items": ["detail"]} for day in range(1, 10)]
        original = [
            {"role": "user", "content": '{"forecast":{"risk_91d":0.95}}'},
            {"type": "reasoning", "summary": [{"text": "internal work"}]},
            {"type": "function_call", "call_id": "gap-1", "name": "inspect_gap", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "gap-1", "output": json.dumps({"days": days})},
        ]
        compact = analyst.compact_model_input(original)
        self.assertEqual([item.get("type") for item in compact], [None, "function_call", "function_call_output"])
        self.assertEqual(compact[1]["call_id"], compact[2]["call_id"])
        summary = json.loads(compact[2]["output"])
        self.assertEqual(summary["days_in_gap"], 9)
        self.assertEqual([row["date"] for row in summary["highest_risk_days"]], [d(day) for day in range(9, 4, -1)])
        self.assertNotIn("event_items", compact[2]["output"])
        self.assertEqual(json.loads(original[3]["output"])["days"], days)

    def test_older_model_results_keep_decision_metrics_and_conditional_outcomes(self):
        planned = {"test_id": 12, "p_shortfall_91d_after": 0.08, "comparison_cost": 10,
                   "expected_gap_before": 10000,
                   "customer_outcomes": {"pays_by_deadline": {"p_shortfall_91d_after": 0.03,
                                                            "expected_gap_before": 10000}}}
        messages = [{"role": "user", "content": "{}"}]
        for index in range(analyst.MODEL_RECENT_RESULTS + 1):
            call_id = f"call-{index}"
            messages.extend([
                {"type": "function_call", "call_id": call_id, "name": "test_fixes", "arguments": "{}"},
                {"type": "function_call_output", "call_id": call_id, "output": json.dumps(planned)},
            ])

        compact = analyst.compact_model_input(messages)
        older = json.loads(compact[2]["output"])
        recent = json.loads(compact[-1]["output"])
        self.assertEqual((older["test_id"], older["comparison_cost"], older["p_shortfall_91d_after"]), (12, 10, 0.08))
        self.assertEqual(older["customer_outcomes"]["pays_by_deadline"], {"p_shortfall_91d_after": 0.03})
        self.assertNotIn("expected_gap_before", older)
        self.assertEqual(recent["expected_gap_before"], 10000)
        self.assertEqual(json.loads(messages[2]["output"]), planned)

    def test_monitor_saves_forecast_once_and_skips_the_model(self):
        snapshot = make_snapshot(balance={"date": d(0), "balance": 1000000.0})

        def respond(_):
            self.fail("Forecast at monitor status called the model")

        stored = {}

        def save(report):
            result = dict(report, forecast_run_id=81, action_ids=[])
            stored[report["case_key"]] = result
            return result

        with (patch.object(analyst, "load_snapshot", return_value=snapshot),
              patch.object(analyst.db, "get_payment_signals", return_value=[]),
              patch.object(analyst.db, "get_payment_review_emails", return_value=[]),
              patch.object(analyst.db, "get_cash_risk_case", side_effect=stored.get),
              patch.object(analyst.db, "save_cash_risk_case", side_effect=save) as publish):
            result = analyst.run_case(AS_OF, "daily", respond)
            repeat = analyst.run_case(AS_OF, "daily", respond)
        self.assertEqual(result, repeat)
        publish.assert_called_once()
        self.assertEqual(result["status"], "monitor")
        self.assertEqual(result["forecast"]["trigger"], "daily")
        self.assertEqual(result["trace"], [])
        self.assertEqual(result["usage"]["total_tokens"], 0)

    def test_above_limit_bill_verification_saves_risk_without_a_new_recommendation(self):
        snapshot = make_snapshot(balance={"date": d(0), "balance": -1000000.0})
        stored = {}

        def respond(_):
            self.fail("A bill verification called the model before its approved plan finished")

        def save(report):
            stored[report["case_key"]] = report
            return report

        with (patch.object(analyst.db, "get_cash_risk_case", side_effect=stored.get),
              patch.object(analyst.db, "save_cash_risk_case", side_effect=save) as publish):
            params = dict(event_id="bill-action:17", snapshot=snapshot, signals=[], follow_up_plan_id="approved-plan")
            result = analyst.run_case(AS_OF, "bill", respond, **params)
            repeat = analyst.run_case(AS_OF, "bill", respond, **params)
        self.assertEqual(result, repeat)
        self.assertEqual(result["status"], "act")
        self.assertEqual(result["follow_up_plan_id"], "approved-plan")
        self.assertNotIn("recommendation", result)
        self.assertEqual(result["usage"]["total_tokens"], 0)
        publish.assert_called_once()

    def test_worker_publishes_the_actual_tool_sequence_under_its_event_id(self):
        snapshot = payroll_snapshot()
        snapshot['balance']['balance'] = -1000000.0
        replies = [{'output': [{'type': 'function_call', 'call_id': 'c1', 'name': 'inspect_record',
                    'arguments': json.dumps({'record_type': 'invoice', 'record_id': 101})}]}, {'output': []}]
        with (patch.object(analyst, 'load_snapshot', return_value=snapshot),
              patch.object(analyst.db, 'get_payment_signals', return_value=[]),
              patch.object(analyst.db, 'get_payment_review_emails', return_value=[]),
              patch.object(analyst.db, 'get_agent_control', return_value={}),
              patch.object(analyst.db, 'get_cash_risk_case', return_value=None),
              patch.object(analyst.db, 'save_cash_risk_case', side_effect=lambda report: report),
              patch.object(analyst, 'request_adaption', side_effect=replies),
              patch('app.audit.audit') as audit):
            report = analyst.run_configured_case(AS_OF, 'email', event_id='mailpit:live')
        stream = [call for call in audit.call_args_list if call.kwargs.get('run_id') == 'mailpit:live']
        self.assertEqual([call.args[0] for call in stream], ['mission.simulating', 'mission.forecast', 'workflow.simulation', 'agent.thinking',
                          'agent.tool_call', 'agent.tool_result', 'agent.thinking', 'mission.incomplete', 'mission.done'])
        self.assertEqual(len(stream[2].kwargs['forecast']['paths'][0]), 91)
        self.assertEqual(stream[4].kwargs['tool'], report['trace'][0]['tool'])
