"""Mission Control API: live agent runs, events, kill switch, demo controls, simulation data.

All routes need the dashboard token (Authorization: Bearer ...). Demo controls (inject problems, reset)
also need DEMO_CONTROLS=1 in the server environment, so they can't be used on a real deployment.
"""
import hmac
import json
import os
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel

from app import control, db, mission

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
    pace: float = 0.6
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
    origins = [x.strip() for x in os.getenv('DASHBOARD_CORS_ORIGINS', 'http://localhost:5173').split(',') if x.strip()]
    if request.headers.get('origin') and request.headers['origin'] not in origins:
        raise HTTPException(403, 'Origin is not allowed')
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


@router.get("/events", dependencies=[Depends(auth)])
def events(after_id: int = Query(0, ge=0), run_id: str | None = None, limit: int = Query(300, ge=1, le=1000)):
    q = db.client().table("event_log").select("id, ts, step, details").gt("id", after_id).order("id").limit(limit)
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
