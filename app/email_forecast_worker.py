"""Process durable forecast requests created after validated email extraction."""
from datetime import date
from uuid import uuid4

from app import control, db
from app.cash_risk_analyst import run_configured_case


def _approved_plan_in_progress(event_id: str) -> str | None:
    prefix, _, key = event_id.partition(':')
    plan_id = key if prefix == 'demo-overdraft' else db.get_bill_action_plan_id(event_id)
    if not plan_id:
        return None
    plan = db.get_action_plan(plan_id) or {}
    decision = plan.get('action_plan_decisions')
    if isinstance(decision, list):
        decision = decision[0] if decision else None
    approved = (decision or {}).get('decision') == 'approved'
    if approved and any(action['status'] in ('approved', 'sending') for action in plan.get('actions') or []):
        return plan_id
    return None


def process_one(*, mailpit_workflow: bool = False) -> str:
    control.check()
    token = str(uuid4())
    job = db.claim_email_forecast(token, mailpit_workflow=mailpit_workflow)
    kind = 'email'
    if not job:
        job = db.claim_seed_forecast(token)
        kind = 'seed'
    if not job:
        return 'idle'
    job_id = job['message_id'] if kind == 'email' else job['event_id']
    trigger = 'email' if kind == 'email' else job['trigger']
    try:
        plan_id = _approved_plan_in_progress(job_id) if job_id.startswith(('bill-action:', 'demo-overdraft:')) else None
        report = run_configured_case(date.fromisoformat(job['business_date']), trigger, event_id=job_id,
                                     follow_up_plan_id=plan_id)
        if report.get('investigation_status') in ('incomplete', 'provider_error'):
            raise RuntimeError('Analyst investigation incomplete')
        control.check()
        if not db.finish_forecast_job(kind, job_id, token, True):
            raise RuntimeError('Forecast claim expired')
        return 'completed'
    except Exception:
        db.finish_forecast_job(kind, job_id, token, False)
        raise
