"""One full, real agent run ("mission"), from trigger to result, written step by step to the audit trail.

    from app.mission import run_mission
    run_mission(scenario="demo")            # inject the scripted demo problems, then let the agent work
    run_mission(random_n=3, seed=7)         # random problems
    run_mission()                            # no injection: a daily check on whatever the books show now

    python -m app.mission --scenario demo --pace 0.6

Steps (each one is an audited event with run_id = mission id, so Mission Control can stream it):
  1. mission.incident   problems arrive as ordinary data (emails, bills, orders), if a scenario is given
  2. email.*            the real email pipeline (filter -> DeepSeek -> validator) reads the new emails
  3. mission.forecast   5,000 simulated futures, 91-day risk, cash gaps and their causes
  4. agent.*            above the risk limit: the cash-risk analyst (DeepSeek via Adaption) investigates;
                        every model turn, tool call and tool result is logged as it happens
  5. mission.plan       the tested plan it chose (or "unresolved: talk to the bank"), re-simulated
  6. guardrail.decision each action through the policy: automatic, or waits for the owner
  7. mission.done       before/after risk, actions, model usage
Artifacts for the UI (forecast bands, sample paths, gaps, plan, after-plan bands) are kept in memory and
in out/missions/<id>.json. `pace` adds a short pause between major steps so a live screen is readable; it
is recorded in the mission and never changes what the agent does.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from app import audit, control, db, guardrails
from app.audit import excerpt

OUT = Path("out/missions")
MISSIONS: dict[str, dict] = {}
_LOCK = threading.Lock()
N_PATHS = 160
MISSION_GUIDANCE = (
    "Keep this live run moving. Inspect the main gap and the evidence that could change the plan. "
    "Use test_free_shortlist for initial free comparisons and test_plans for relevant alternatives. Use size_overdraft=true instead of "
    "guessing several limits. When the evidence and comparisons support a winner, hand it over in the next turn."
)





def _adaption_call(client, key: str | None, model: str, messages: list[dict]) -> tuple[int, dict | None, float, str]:
    """One analyst turn against Adaption: (status, response, seconds to wait if limited, provider's reason).

    Same request as the analyst's own client (same compaction and output cap), but it reads the rate-limit headers so a limited run waits exactly
    until the provider's window resets instead of failing.
    """
    from app.cash_risk_analyst import (AdaptionRateLimitError, INSTRUCTIONS, MODEL_TURN_OUTPUT_TOKENS,
                                       RESPONSES_URL, TOOLS, compact_model_input)
    if not key:
        raise RuntimeError("Set ADAPTION_API_KEY to investigate a forecast above the threshold.")
    r = client.post(RESPONSES_URL, headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "instructions": INSTRUCTIONS + "\n\n" + MISSION_GUIDANCE,
                          "input": compact_model_input(messages),
                          "tools": TOOLS, "store": False,
                          # DeepSeek's hidden reasoning counts toward this cap, so a planning turn needs more room
                          # than the analyst's default; configurable, never below the analyst's own value
                          "max_output_tokens": max(MODEL_TURN_OUTPUT_TOKENS,
                                                   int(os.getenv("CASH_RISK_MAX_OUTPUT_TOKENS") or 8192))})
    if r.status_code == 200:
        out = r.json()
        if not isinstance(out, dict) or not isinstance(out.get("output"), list):
            raise RuntimeError("Adaption returned an unexpected response format.")
        return 200, out, 0.0, ""
    wait = 10.0
    h = r.headers
    retry_delay = AdaptionRateLimitError.from_response(model, r).retry_after_seconds if r.status_code == 429 else None
    try:
        if retry_delay is not None:
            wait = retry_delay
        elif h.get("x-ratelimit-reset"):
            wait = float(h["x-ratelimit-reset"]) - time.time()
    except ValueError:
        pass
    wait = min(max(wait, 2.0) + 1.0, 65.0)
    try:
        body = r.json()
        msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error") or body.get("detail") or body.get("message")
    except ValueError:
        msg = None
    note = "; ".join(x for x in (excerpt(str(msg), 140) if msg else None,
                                 f"{h.get('x-ratelimit-remaining')}/{h.get('x-ratelimit-limit')} requests left"
                                 if h.get("x-ratelimit-limit") else None) if x) or "too many requests"
    return r.status_code, None, wait, note


def _test_summaries(tool: str | None, result, arguments=None) -> list[dict]:
    """Every simulated plan in one tool result: test_fixes returns one, test_plans up to four."""
    if tool == "test_fixes":
        one = _test_summary(tool, result, arguments)
        return [one] if one else []
    if tool not in ("test_plans", "test_free_shortlist"):
        return []
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return []
    plans = (result or {}).get("plans") if isinstance(result, dict) else None
    args = arguments
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = None
    specs = (args or {}).get("plans") or [] if isinstance(args, dict) else []
    return [x for i, r in enumerate(plans or [])
            for x in [_test_summary("test_fixes", r, specs[i] if i < len(specs) else None)] if x]


def _compact_action(a: dict) -> dict:
    """What a plan step does, small enough to log: type, target, and the one number or date that matters."""
    keep = {"type": a.get("type"), "id": a.get("target_id")}
    if a.get("type") == "reschedule_bill":
        keep["to"] = a.get("new_pay_date")
        keep["supplier_must_agree"] = bool(a.get("verification_needed"))
    for k in ("limit", "invoice_ids", "pay_by", "discount_pct"):
        if a.get(k) is not None:
            keep[k] = a[k]
    return keep


def _test_summary(tool: str | None, result, arguments=None) -> dict | None:
    """Compact, complete record of one simulated fix (the raw tool output is too long to log whole)."""
    if tool != "test_fixes":
        return None
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    r = result if isinstance(result, dict) else {}
    if "error" in r:
        return {"error": r["error"], "arguments": excerpt(json.dumps(arguments) if arguments is not None else None, 300)}
    if "test_id" not in r:
        return None
    return {"test_id": r["test_id"], "free": r.get("free"), "needs_approval": r.get("needs_approval"),
            "changes": r.get("changes"), "actions": [_compact_action(a) for a in r.get("actions") or []],
            "p_before": r.get("p_shortfall_91d_before"), "p_after": r.get("p_shortfall_91d_after"),
            "gap_after": r.get("expected_gap_after"), "days_below_after": r.get("expected_days_below_after"),
            "cost": r.get("comparison_cost", r.get("expected_cost")), "meets_target": r.get("meets_target"),
            # free comparisons the analyst ran inside this same call (each is a real, recommendable test)
            "individual": [{"test_id": p.get("test_id"),
                            "action": (p.get("actions") or [{}])[0].get("type") if len(p.get("actions") or []) == 1
                            else "bundle",
                            "id": (p.get("actions") or [{}])[0].get("target_id") if len(p.get("actions") or []) == 1
                            else len(p.get("actions") or []),
                            "p_after": p.get("p_shortfall_91d_after")}
                           for p in r.get("prerequisite_tests") or []]}

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _event(m: dict, step: str, **details) -> dict:
    m["step"] = step
    m["updated_at"] = _now()
    return audit.audit(step, mission_id=m["id"], **details)


def _paths(sim, n: int = N_PATHS) -> list[list[float]]:
    """A representative sample of simulated futures: evenly spread over the range of lowest balances."""
    order = np.argsort(sim.min_balance)
    idx = order[np.linspace(0, len(order) - 1, min(n, len(order))).astype(int)]
    return [[round(float(x), 0) for x in sim.balance[i]] for i in idx]


def _forecast_artifact(result, sim) -> dict:
    return {"risk_91d": result.p_shortfall_91d, "needs_action": result.needs_action,
            "risk_threshold": result.risk_threshold, "start_balance": result.start_balance,
            "balance_date": result.balance_date, "riskiest_day": result.riskiest_day,
            "first_risky_day": result.first_risky_day, "expected_gap": result.expected_gap,
            "facility_needed": result.facility_needed, "spare_cash": result.spare_cash,
            "daily": [{k: d[k] for k in ("day", "date", "weekday", "p5", "p10", "p25", "p50", "p75", "p90", "p95",
                                         "p_negative", "p_shortfall", "expected_inflow", "expected_outflow", "events")}
                      for d in result.daily],
            "gaps": result.gaps, "paths": _paths(sim), "n_sims": result.n_sims,
            "drivers": result.drivers[:5], "summary": result.summary_text()}


def _plan_levers(actions: list[dict]):
    """Rebuild the plan's main scenario (no assumed customer response), as the analyst measured it."""
    from forecast import changes as C
    levers, skipped = [], []
    for a in actions:
        t = a.get("type")
        if t == "reschedule_bill" and not a.get("verification_needed"):
            levers.append(C.MoveBillToDueDate(a["target_id"]))
        elif t == "overdraft":
            levers.append(C.Overdraft(limit=a.get("limit")))
        elif t == "invoice_finance":
            levers.append(C.InvoiceFinance(list(a.get("invoice_ids") or []), fee_pct=a.get("fee_pct_per_30_days")))
        elif t in ("reminder", "discount_offer") or (t == "reschedule_bill" and a.get("verification_needed")):
            continue            # main result assumes no customer/supplier response, as in the analyst's test
        else:
            skipped.append(t)
    return levers, skipped


def _guard(action: dict, snapshot: dict, customers: dict, history: list[dict]) -> dict:
    t = action.get("type")
    inv = next((i for i in snapshot.get("unpaid_invoices") or [] if i["id"] == action.get("target_id")), None)
    bill = next((b for b in snapshot.get("upcoming_bills") or [] if b.get("id") == action.get("target_id")), None)
    customer = customers.get(inv["customer_id"]) if inv else None
    recipient = (customer or {}).get("ap_email") or (customer or {}).get("email")
    if t == "reminder":
        d = guardrails.authorize("reminder", target_id=action.get("target_id"), recipient=recipient,
                                 customer=customer, history=history)
    elif t == "discount_offer":
        d = guardrails.authorize("discount_offer", target_id=action.get("target_id"), pct=action.get("discount_pct"),
                                 amount=action.get("cost"), recipient=recipient, customer=customer, history=history)
    elif t == "reschedule_bill":
        d = guardrails.authorize("reschedule_bill", target_id=action.get("target_id"),
                                 new_date=action.get("new_pay_date"), due_date=(bill or {}).get("due_date"))
        if action.get("verification_needed") and d.allowed:
            d.allowed, d.needs_approval, d.reason = False, True, "needs the supplier's agreement"
    else:
        d = guardrails.authorize(t or "unknown", target_id=action.get("target_id"))
    who = (customer or {}).get("name") or (bill or {}).get("supplier_name") or (bill or {}).get("description")
    label = {"reminder": f"Remind {who}", "discount_offer": f"Offer {who} {float(action.get('discount_pct') or 0):.0%} off",
             "reschedule_bill": f"Pay {who} on {action.get('new_pay_date')}",
             "overdraft": f"Use overdraft up to ${float(action.get('limit') or 0):,.0f}",
             "invoice_finance": f"Invoice finance (${float(action.get('advance_amount') or 0):,.0f} advance)",
             "split_supplier_payment": f"Split {who} into instalments"}.get(t, t)
    return {**action, "label": label, "invoice_number": (inv or {}).get("invoice_number"),
            "decision": "automatic" if d.allowed else "needs_owner", "reason": d.reason}


def run_mission(*, scenario: str | None = None, random_n: int | None = None, seed: int = 7, inject: bool = True,
                trigger: str | None = None, risk_limit: float = 0.10, pace: float = 0.0,
                mission_id: str | None = None, extractor=None) -> dict:
    """Run one mission synchronously. Returns the mission record (also kept in MISSIONS and on disk)."""
    from app.cash_risk_analyst import DEFAULT_MODEL, run_case
    from forecast import run_forecast
    from forecast.config import DEFAULT
    from forecast.inputs import build_inputs, load_snapshot, normalise_signals

    mid = mission_id or f"m-{datetime.now().strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    m = {"id": mid, "status": "running", "step": "start", "started_at": _now(), "scenario": scenario,
         "random_n": random_n, "seed": seed, "pace": pace, "risk_limit": risk_limit, "incidents": [], "emails": [],
         "forecast": None, "plan": None, "after": None, "actions": [], "usage": {"llm_calls": 0, "tokens_in": 0,
         "tokens_out": 0, "credits": 0.0}, "error": None}
    MISSIONS[mid] = m
    prev_run = audit.RUN_ID
    injected = False                                         # set once this run has added demo problems
    audit.RUN_ID = mid
    t0 = time.monotonic()

    def pause():
        if pace:
            time.sleep(pace)
        control.check()

    try:
        with _LOCK:
            control.check()
            as_of = date.fromisoformat(db.get_current_balance()["date"])
            m["business_date"] = as_of.isoformat()
            _event(m, "mission.start", business_date=as_of.isoformat(), scenario=scenario, random_n=random_n,
                   pace=pace, risk_limit=risk_limit)
            from zoneinfo import ZoneInfo
            today = datetime.now(ZoneInfo("America/Toronto")).date()
            if as_of < today:
                _event(m, "mission.warning", reason=f"the books end on {as_of} but today is {today}: signals read today "
                                                    "count from tomorrow's forecast. Reseed (python -m seed.seed --reset) "
                                                    "for a same-day demo.")
            pause()

            # 1. problems arrive as ordinary data
            new_emails: list[str] = []
            if inject and (scenario or random_n):
                from seed import incidents as I
                # each demo starts from the healthy books: drop problems injected by earlier runs
                # (only the injected rows; the audit trail of earlier runs stays)
                from db.connection import get_connection
                from db.reset import remove_incidents
                with get_connection() as conn:
                    cleared = remove_incidents(conn)
                if cleared:
                    _event(m, "mission.warning", reason=f"Cleared {cleared} problem(s) injected by an earlier run, "
                                                        "so this run starts from the healthy books.")
                injected = True                                  # before the call: a half-finished injection is cleaned too
                incs = (I.inject(I.SCENARIOS[scenario], seed=seed) if scenario else I.inject_random(random_n, seed))
                for inc in incs:
                    arrives = ([{"kind": "email", "from": e["from_address"], "subject": e["subject"]} for e in inc.emails]
                               + [{"kind": "bill", "description": b["description"], "amount": b["amount"],
                                   "due": str(b["due_date"])} for b in inc.bills]
                               + [{"kind": "order", "invoice": i["invoice_number"], "amount": i["amount"],
                                   "ships": str(i["issued_date"])} for i in inc.invoices])
                    m["incidents"].append({"id": inc.id, "kind": inc.kind, "title": inc.title, "arrives_as": arrives})
                    new_emails += [e["message_id"] for e in inc.emails]
                    _event(m, "mission.incident", kind=inc.kind, title=inc.title, arrives_as=arrives)
                    pause()

            # 2. the email pipeline reads what arrived
            if new_emails:
                from app.email_pipeline.service import process_batch
                try:
                    if extractor is None:
                        from app.email_pipeline.extractor import DeepSeekExtractor
                        extractor = DeepSeekExtractor()
                    counts = process_batch(extractor, as_of, limit=len(new_emails), only_ids=new_emails)
                except control.Killed:
                    raise
                except Exception as exc:                               # e.g. no Adaption key: the forecast still runs
                    counts = {"error": type(exc).__name__}
                    _event(m, "mission.warning", reason=f"email pipeline unavailable ({type(exc).__name__}); "
                                                        "continuing with bills and orders only")
                c = db.client()
                for mid_e in new_emails:
                    pe = (c.table("processed_emails").select("status, classification").eq("message_id", mid_e)
                          .execute().data or [{}])[0]
                    sig = c.table("payment_signals").select("type, promised_date, disputed_amount, validation_status, "
                                                            "invoices(invoice_number)").eq("source_email_id", mid_e).execute().data or []
                    em = c.table("emails").select("from_address, subject").eq("message_id", mid_e).execute().data or [{}]
                    m["emails"].append({"message_id": mid_e, **em[0], **pe, "signals": [
                        {**{k: s.get(k) for k in ("type", "promised_date", "disputed_amount", "validation_status")},
                         "invoice_number": (s.get("invoices") or {}).get("invoice_number")} for s in sig]})
                _event(m, "mission.emails_read", counts=counts, emails=m["emails"])
                pause()

            # 3. simulate the next 91 days, exactly as the analyst will see them
            config = DEFAULT.replace(risk_threshold=risk_limit, shortfall_target=risk_limit)
            snapshot = load_snapshot(as_of, DEFAULT.horizon_weeks)
            signals = db.get_payment_signals(as_of)
            validated = normalise_signals([s for s in signals if s.get("validation_status") == "validated"], as_of)
            inputs = build_inputs(as_of, snapshot=snapshot, signals=validated, config=config)
            _event(m, "mission.simulating", n_sims=config.n_sims, days=inputs.horizon_days)
            result, sim, _ = run_forecast(inputs=inputs, seed=42, return_sim=True)
            m["forecast"] = _forecast_artifact(result, sim)
            _event(m, "mission.forecast", risk_91d=result.p_shortfall_91d, needs_action=result.needs_action,
                   threshold=result.risk_threshold, n_gaps=len(result.gaps),
                   gaps=[{k: g[k] for k in ("id", "start", "end", "length_days", "p_negative", "lowest_p50", "description")}
                         for g in result.gaps], riskiest_day=result.riskiest_day, runtime_ms=result.runtime_ms)
            pause()

            if not result.needs_action:
                m["status"] = "monitor"
                _event(m, "mission.monitor", risk_91d=result.p_shortfall_91d,
                       reason=f"risk {result.p_shortfall_91d:.1%} is under the {result.risk_threshold:.0%} limit: keep watching")
            else:
                # 4. the analyst investigates (DeepSeek via Adaption), every turn logged live
                import os

                import httpx
                from dotenv import load_dotenv

                from app.llm import credits_for
                load_dotenv()
                model = os.getenv("CASH_RISK_MODEL") or DEFAULT_MODEL
                key = os.getenv("ADAPTION_API_KEY")
                names: dict[str, str] = {}
                seen: set[str] = set()
                recent: list[float] = []
                rpm = max(0, int(os.getenv("ADAPTION_CALLS_PER_MINUTE", "0")))
                max_rate_wait = max(0, int(os.getenv("CASH_RISK_MAX_RATE_LIMIT_WAIT_SECONDS", "10")))
                import app.cash_risk_analyst as analyst
                with httpx.Client(timeout=90) as client:
                    def respond(messages: list[dict]) -> dict:
                        for item in messages:
                            if isinstance(item, dict) and item.get("type") == "function_call_output" \
                                    and item.get("call_id") not in seen:
                                seen.add(item["call_id"])
                                tool = names.get(item["call_id"])
                                found = _test_summaries(tool, item.get("output"))
                                extra = ({"test": found[0]} if tool == "test_fixes" and found
                                         else {"tests": found} if found else {})
                                _event(m, "agent.tool_result", tool=tool, output=excerpt(item.get("output"), 600), **extra)
                        m["usage"]["llm_calls"] += 1
                        _event(m, "agent.thinking", turn=m["usage"]["llm_calls"], model=model)
                        recent[:] = [t for t in recent if time.monotonic() - t < 60]
                        if rpm and len(recent) >= rpm:
                            pause = 60 - (time.monotonic() - recent[0]) + 0.5
                            _event(m, "agent.waiting", reason=f"Pacing model calls to stay within the provider's limit "
                                                              f"({rpm}/min): next call in {pause:.0f}s")
                            for _ in range(int(pause * 4)):
                                time.sleep(0.25)
                                control.check()
                        waited = 0.0
                        while True:
                            recent.append(time.monotonic())
                            status, out, wait, note = control.run_with_kill_switch(_adaption_call, client, key, model,
                                                                                    messages)
                            if status == 200:
                                break
                            if status == 429 and waited + wait > max_rate_wait:
                                raise analyst.AdaptionRateLimitError(model, int(wait))
                            if status != 429:
                                raise RuntimeError(f"Adaption returned HTTP {status} for {model}.")
                            _event(m, "agent.waiting", reason=f"Adaption rate limit ({note}): retrying in {wait:.0f}s")
                            waited += wait
                            for _ in range(int(wait * 4)):
                                time.sleep(0.25)
                                control.check()
                        u = out.get("usage") or {}
                        tin, tout = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
                        cr = credits_for(model, tin, 0, tout)
                        m["usage"].update(tokens_in=m["usage"]["tokens_in"] + tin,
                                          tokens_out=m["usage"]["tokens_out"] + tout,
                                          credits=round(m["usage"]["credits"] + cr, 8))
                        audit.audit("llm.call", mission_id=mid, provider="adaption", model=model,
                                    purpose="cash-risk analyst", tokens_in=tin, tokens_out=tout, credits=cr)
                        for item in out.get("output") or []:
                            if item.get("type") == "function_call":
                                names[item.get("call_id")] = item.get("name")
                                _event(m, "agent.tool_call", tool=item.get("name"),
                                       arguments=excerpt(item.get("arguments"), 500))
                            elif item.get("type") == "message":
                                text = " ".join(c.get("text", "") for c in item.get("content") or [] if isinstance(c, dict))
                                if text.strip():
                                    _event(m, "agent.message", text=excerpt(text, 600))
                        return out

                    # tool-call budget per mission (the analyst's own default unless overridden)
                    budget = int(os.getenv("CASH_RISK_MAX_TOOL_CALLS") or analyst.MAX_TOOL_CALLS)
                    _event(m, "agent.start", model=model, provider="adaption", max_tool_calls=budget,
                           reason=f"risk {result.p_shortfall_91d:.1%} is above the {result.risk_threshold:.0%} limit")
                    report = run_case(as_of, trigger or ("email" if new_emails else "bill" if m["incidents"] else "daily"),
                                      respond, event_id=mid, model=model, risk_limit=risk_limit, save=True,
                                      max_tool_calls=budget, snapshot=snapshot, signals=signals,
                                      prepared_forecast=(result, sim, inputs))
                control.check()
                m["tests"] = [x for t in report.get("trace", [])
                              for x in _test_summaries(t.get("tool"), t.get("result"), t.get("arguments"))]
                m["usage"]["tool_calls"] = len(report.get("trace", []))
                rec = report.get("recommendation")
                if not rec:
                    m["status"] = "incomplete"
                    _event(m, "mission.incomplete", summary=report.get("summary") or report.get("investigation_status"))
                else:
                    test = rec.get("test") or {}
                    plan = {"status": rec.get("status"), "rationale": rec.get("rationale"),
                            "follow_up": rec.get("follow_up"), "remaining_funding": rec.get("remaining_funding"),
                            "risk_before": test.get("p_shortfall_91d_before", result.p_shortfall_91d),
                            "risk_after": test.get("p_shortfall_91d_after"), "meets_target": test.get("meets_target"),
                            "expected_gap_before": test.get("expected_gap_before"),
                            "expected_gap_after": test.get("expected_gap_after"),
                            "expected_cost": test.get("comparison_cost", test.get("expected_cost")),
                            "customer_outcomes": {k: {kk: v.get(kk) for kk in ("p_shortfall_91d_after", "expected_gap_after")}
                                                  for k, v in (test.get("customer_outcomes") or {}).items()},
                            "tests_run": sum(1 for t in m["tests"] if "error" not in t),
                            "tool_calls": len(report.get("trace", [])),
                            "selection_source": rec.get("selection_source") or "agent"}
                    m["plan"] = plan
                    _event(m, "mission.plan", **{k: plan[k] for k in ("status", "risk_before", "risk_after",
                                                                       "meets_target", "expected_cost", "tests_run")},
                           rationale=excerpt(plan["rationale"], 500), follow_up=plan.get("follow_up"),
                           selection_source=plan["selection_source"])
                    pause()
                    # 5. re-simulate the chosen plan for the before/after picture
                    levers, skipped = _plan_levers(rec.get("actions") or [])
                    if levers:
                        after, asim, _ = run_forecast(inputs=inputs, seed=42, changes=levers, return_sim=True)
                        m["after"] = _forecast_artifact(after, asim)
                        _event(m, "mission.after", risk_91d=after.p_shortfall_91d, skipped=skipped)
                    # 6. every action through the guardrail policy
                    customers = {c["id"]: c for c in db.get_customers()}
                    history = db.get_recent_actions(7)
                    for a in rec.get("actions") or []:
                        g = _guard(a, snapshot, customers, history)
                        m["actions"].append(g)
                        _event(m, "mission.action", label=g["label"], type=g.get("type"), decision=g["decision"],
                               reason=g["reason"], cost=g.get("cost"))
                        pause()
                    m["status"] = "resolved" if plan["status"] != "unresolved" else "unresolved"
            m["finished_at"] = _now()
            m["duration_s"] = round(time.monotonic() - t0, 1)
            _event(m, "mission.done", status=m["status"], duration_s=m["duration_s"], usage=m["usage"],
                   risk_before=(m["forecast"] or {}).get("risk_91d"),
                   risk_after=(m["plan"] or {}).get("risk_after"),
                   automatic=sum(1 for a in m["actions"] if a["decision"] == "automatic"),
                   needs_owner=sum(1 for a in m["actions"] if a["decision"] == "needs_owner"))
    except control.Killed as exc:
        m["status"] = "killed"
        _event(m, "mission.killed", reason=str(exc))
    except Exception as exc:
        m["status"] = "failed"
        m["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        _event(m, "mission.failed", error=m["error"])
    finally:
        if injected:
            _clean_up(m)
        audit.RUN_ID = prev_run
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{mid}.json").write_text(json.dumps(m, default=str))
    return m


def _clean_up(m: dict) -> None:
    """Remove this demo's injected problems so the shared books are healthy again for everyone.

    Runs whatever the outcome (resolved, killed, failed). The mission record and the audit trail keep
    the full story; only the fake emails, bills, orders and their derived signals are deleted.
    """
    from db.connection import get_connection
    from db.reset import remove_incidents
    try:
        with get_connection() as conn:
            n = remove_incidents(conn)
        m["cleaned_up"] = n
        audit.audit("mission.cleanup", mission_id=m["id"], removed=n,
                    reason="Demo problems removed: the shared books are back to normal.")
    except Exception as exc:                                 # never hide the run's own outcome
        m["cleanup_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        audit.audit("mission.warning", mission_id=m["id"],
                    reason=f"Could not remove this demo's problems ({m['cleanup_error']}). "
                           "Run: python -m db.reset --agent-only --yes, or press Reset.")


def start_mission(**kwargs) -> str:
    """Start a mission in a background thread (one at a time). Returns its id."""
    if _LOCK.locked():
        raise RuntimeError("a mission is already running")
    mid = f"m-{datetime.now().strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    MISSIONS[mid] = {"id": mid, "status": "starting", "step": "queued", "started_at": _now()}
    threading.Thread(target=run_mission, kwargs={**kwargs, "mission_id": mid}, daemon=True).start()
    return mid


def get_mission(mid: str) -> dict | None:
    if mid in MISSIONS:
        return MISSIONS[mid]
    p = OUT / f"{mid}.json"
    return json.loads(p.read_text()) if p.exists() else None


def list_missions(limit: int = 20) -> list[dict]:
    rows = {m["id"]: m for m in MISSIONS.values()}
    if OUT.exists():
        for p in sorted(OUT.glob("m-*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
            if p.stem not in rows:
                try:
                    rows[p.stem] = json.loads(p.read_text())
                except ValueError:
                    pass
    keep = ("id", "status", "scenario", "random_n", "started_at", "finished_at", "duration_s", "business_date")
    out = [{k: m.get(k) for k in keep} | {"risk_before": (m.get("forecast") or {}).get("risk_91d"),
                                          "risk_after": (m.get("plan") or {}).get("risk_after")} for m in rows.values()]
    return sorted(out, key=lambda r: r.get("started_at") or "", reverse=True)[:limit]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario")
    ap.add_argument("--random", type=int)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-inject", action="store_true")
    ap.add_argument("--risk-limit", type=float, default=0.10)
    ap.add_argument("--pace", type=float, default=0.0)
    a = ap.parse_args()
    m = run_mission(scenario=a.scenario, random_n=a.random, seed=a.seed, inject=not a.no_inject,
                    risk_limit=a.risk_limit, pace=a.pace)
    slim = {k: v for k, v in m.items() if k not in ("forecast", "after")}
    print(json.dumps(slim, indent=1, default=str))


if __name__ == "__main__":
    main()
