"""Mission Control API: live agent runs, events, kill switch, demo controls, simulation data.

All routes need the dashboard token (Authorization: Bearer ...). Demo controls (inject problems, reset)
also need DEMO_CONTROLS=1 in the server environment, so they can't be used on a real deployment.
"""
import hmac
import json
import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel

from app import control, db, mission
from .access import check_origin
from .repository import mailpit_demo

router = APIRouter(prefix="/api/mission")


def auth(authorization: str = Header(default="")):
    token = os.getenv("DASHBOARD_API_TOKEN", "")
    if not token or not hmac.compare_digest(authorization, "Bearer " + token):
        raise HTTPException(status_code=401, detail="Authentication required")


def demo_only():
    if os.getenv("DEMO_CONTROLS") != "1":
        raise HTTPException(403, "Demo controls are off. Set DEMO_CONTROLS=1 for a local demo.")


class RunRequest(BaseModel):
    scenario: str | None = None          # "demo" | "demo3"
    random_n: int | None = None          # random problems
    seed: int = 7
    inject: bool = True
    pace: float = 0.0
    risk_limit: float = 0.10


class KillRequest(BaseModel):
    on: bool
    reason: str = ""


class InjectionRequest(BaseModel):
    kinds: list[str]


@router.get("/injection-types", dependencies=[Depends(auth), Depends(demo_only)])
def injection_types():
    from seed.incidents import BUILDERS
    return {"kinds": list(BUILDERS)}


@router.post("/inject", dependencies=[Depends(auth), Depends(demo_only)])
def inject(req: InjectionRequest, request: Request):
    """Add selected seed incidents without running the self-cleaning demo mission."""
    check_origin(request)
    from seed import incidents
    if not req.kinds or len(req.kinds) > len(incidents.BUILDERS) or len(set(req.kinds)) != len(req.kinds):
        raise HTTPException(422, 'Choose one or more distinct incident types')
    if any(kind not in incidents.BUILDERS for kind in req.kinds):
        raise HTTPException(422, 'Unknown incident type')
    if any(m.get('status') in ('starting', 'running') for m in mission.MISSIONS.values()):
        raise HTTPException(409, 'Wait for the current mission to finish before injecting data')
    try:
        created = incidents.inject([(kind, {}) for kind in req.kinds])
    except (Exception, SystemExit):
        raise HTTPException(503, 'Injection failed. Check the seeded database and its connection.') from None
    return {'items': [{'id': i.id, 'kind': i.kind, 'title': i.title, 'summary': i.summary} for i in created]}


@router.get("/state", dependencies=[Depends(auth)])
def state():
    bal = db.get_current_balance() or {}
    running = next((m for m in mission.MISSIONS.values() if m.get("status") in ("starting", "running")), None)
    incidents = []
    try:
        incidents = [{k: i.get(k) for k in ("id", "kind", "title", "severity", "as_of", "notes")}
                     for i in db.get_incident_ground_truth()]
    except Exception:
        pass
    return {"business_date": bal.get("date"), "balance": bal.get("balance"),
            "kill_switch": db.get_agent_control("kill_switch"), "seed": db.get_seed_meta(),
            "running": {"id": running["id"], "step": running.get("step")} if running else None,
            "demo_controls": os.getenv("DEMO_CONTROLS") == "1", "injected": incidents,
            "missions": mission.list_missions(12)}


@router.post("/run", dependencies=[Depends(auth)])
def run(req: RunRequest):
    if (req.scenario or req.random_n) and req.inject:
        demo_only()
    if req.scenario and req.scenario not in ("demo", "demo3"):
        raise HTTPException(422, "Unknown scenario")
    if req.random_n is not None and not 1 <= req.random_n <= 5:
        raise HTTPException(422, "Choose 1 to 5 random problems")
    try:
        mid = mission.start_mission(scenario=req.scenario, random_n=req.random_n, seed=req.seed, inject=req.inject,
                                    pace=max(0.0, min(req.pace, 3.0)), risk_limit=req.risk_limit)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"mission_id": mid}


@router.get("/runs/{mission_id}", dependencies=[Depends(auth)])
def get_run(mission_id: str):
    m = mission.get_mission(mission_id)
    if not m:
        raise HTTPException(404, "Unknown mission")
    return json.loads(json.dumps(m, default=str))


@router.get("/workflow", dependencies=[Depends(auth)])
def live_workflow():
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    return mailpit_demo(today, include_ledger=True)


@router.get("/workflow-simulation", dependencies=[Depends(auth)])
def workflow_simulation(event_id: str | None = None):
    runs = db.client().table('event_log').select('details').eq('step', 'workflow.simulation')
    if event_id:
        runs = runs.eq('details->>run_id', event_id)
    rows = runs.order('id', desc=True).limit(1).execute().data or []
    if rows:
        return {'forecast': rows[0]['details']['forecast']}
    today = datetime.now(ZoneInfo('America/Toronto')).date()
    latest = db.get_latest_cash_risk_case(today) or {}
    case_key = latest.get('case_key')
    forecast = (_verified_simulation_replay(case_key) if case_key and (not event_id or latest.get('event_id') == event_id)
                else None)
    return {'forecast': forecast}


@router.get("/workflow-replay", dependencies=[Depends(auth)])
def workflow_replay(event_id: str):
    rows = (db.client().table('event_log').select('ts,details').eq('step', 'cash_risk_analyst')
            .eq('details->>event_id', event_id).order('id', desc=True).limit(1).execute().data or [])
    if not rows:
        return {'event_id': event_id, 'items': []}
    return {'event_id': event_id, 'items': _saved_workflow_events(rows[0]['details'], rows[0]['ts'])}


def _saved_workflow_events(report, saved_at):
    items = []

    def add(step, **details):
        items.append({'id': len(items) + 1, 'ts': saved_at, 'step': step, 'details': details})

    baseline = report.get('baseline') or {}
    add('mission.forecast', risk_91d=baseline.get('risk_91d'), threshold=baseline.get('action_threshold'),
        needs_action=report.get('status') == 'act', gaps=baseline.get('gaps') or [])
    for entry in report.get('trace') or []:
        name, args, result = entry.get('tool'), entry.get('arguments'), entry.get('result') or {}
        if not name:
            continue
        add('agent.tool_call', tool=name, arguments=args, automatic=entry.get('automatic', False))
        tests = mission._test_summaries(name, result, args)
        extra = {'test': tests[0]} if name == 'test_fixes' and tests else {'tests': tests} if tests else {}
        if result.get('error'):
            extra['output'] = json.dumps({'error': result['error']})
        add('agent.tool_result', tool=name, **extra)
    plan = report.get('recommendation') or {}
    if plan:
        test = plan.get('test') or {}
        add('mission.plan', status=plan.get('status'), rationale=plan.get('rationale'), follow_up=plan.get('follow_up'),
            test_id=test.get('test_id'),
            risk_before=baseline.get('risk_91d'), risk_after=test.get('p_shortfall_91d_after'),
            expected_cost=test.get('comparison_cost'), tests_run=sum(item['step'] == 'agent.tool_result' and
                bool(item['details'].get('test') or item['details'].get('tests')) for item in items))
    elif report.get('status') == 'monitor':
        add('mission.monitor', reason='Risk is within the owner’s limit. The forecast has been saved.')
    elif report.get('investigation_status'):
        add('mission.incomplete', summary=report.get('summary'))
    return items


@lru_cache(maxsize=8)
def _verified_simulation_replay(case_key):
    """Replay a worker forecast only when the available inputs reproduce its recorded daily results."""
    from datetime import date
    from forecast.api import run_forecast, forecast_record
    from forecast.config import DEFAULT
    from forecast.inputs import build_inputs

    report = db.get_cash_risk_case(case_key) or {}
    details = (report.get('forecast') or {}).get('details') or {}
    saved_daily = details.get('daily') or []
    threshold = details.get('risk_threshold')
    if not saved_daily or threshold is None:
        return None
    day = date.fromisoformat(details['as_of'])
    inputs = build_inputs(day, config=DEFAULT.replace(risk_threshold=threshold, shortfall_target=threshold),
                          signals=db.get_payment_signals(day, statuses=('validated',)))
    result, paths, _ = run_forecast(inputs=inputs, seed=report.get('seed', 42), return_sim=True)
    if forecast_record(result)['details']['daily'] == saved_daily and result.p_shortfall_91d == details.get('p_shortfall_91d'):
        return mission._forecast_artifact(result, paths)
    return None


@router.get("/events", dependencies=[Depends(auth)])
def events(after_id: int = Query(0, ge=0), run_id: str | None = None, limit: int = Query(300, ge=1, le=1000)):
    q = (db.client().table("event_log").select("id, ts, step, details").neq('step','workflow.simulation')
         .gt("id", after_id).order("id").limit(limit))
    if run_id:
        q = q.eq("details->>run_id", run_id)
    return {"items": q.execute().data or []}


@router.get("/events/latest-id", dependencies=[Depends(auth)])
def latest_event_id():
    rows = db.client().table("event_log").select("id").order("id", desc=True).limit(1).execute().data or []
    return {"id": rows[0]["id"] if rows else 0}


@router.post("/kill", dependencies=[Depends(auth)])
def kill(req: KillRequest):
    return control.set_kill(req.on, req.reason or ("stopped from Mission Control" if req.on else ""), by="dashboard")


@router.post("/reset", dependencies=[Depends(auth), Depends(demo_only)])
def reset():
    """Agent-only reset: clears agent memory and every injected problem; the healthy books stay."""
    if any(m.get("status") in ("starting", "running") for m in mission.MISSIONS.values()):
        raise HTTPException(409, "A mission is running")
    from db.reset import agent_only_reset
    agent_only_reset()
    return {"ok": True}


@router.get("/trap-pack", dependencies=[Depends(auth)])
def trap_pack():
    base = Path("tests/trap-pack")
    out = {}
    for name in ("results.json", "results-run-2.json"):
        p = base / name
        if p.exists():
            data = json.loads(p.read_text())
            out[name.replace(".json", "")] = [{k: r.get(k) for k in ("file", "route", "status", "classification",
                                                                    "signals_written", "outbound_actions",
                                                                    "canary_in_stored_output")} for r in data["results"]]
    return out
