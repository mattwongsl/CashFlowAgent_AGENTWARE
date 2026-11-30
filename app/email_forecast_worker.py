"""Process durable forecast requests created after validated email extraction."""
from datetime import date
from uuid import uuid4

from app import control, db
from app.cash_risk_analyst import run_configured_case


def process_one() -> str:
    control.check()
    token = str(uuid4())
    job = db.claim_email_forecast(token)
    kind = 'email'
    if not job:
        job = db.claim_seed_forecast(token)
        kind = 'seed'
    if not job:
        return 'idle'
    job_id = job['message_id'] if kind == 'email' else job['event_id']
    trigger = 'email' if kind == 'email' else job['trigger']
    try:
        report = run_configured_case(date.fromisoformat(job['business_date']), trigger, event_id=job_id)
        if report.get('investigation_status') in ('incomplete', 'provider_error'):
            raise RuntimeError('Analyst investigation incomplete')
        control.check()
        if not db.finish_forecast_job(kind, job_id, token, True):
            raise RuntimeError('Forecast claim expired')
        return 'completed'
    except Exception:
        db.finish_forecast_job(kind, job_id, token, False)
        raise
