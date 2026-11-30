"""Process durable forecast requests created after validated email extraction."""
from datetime import date
from uuid import uuid4

from app import control, db
from app.cash_risk_analyst import run_configured_case


def process_one() -> str:
    control.check()
    token = str(uuid4())
    job = db.claim_email_forecast(token)
    if not job:
        return 'idle'
    try:
        report = run_configured_case(date.fromisoformat(job['business_date']), 'email', event_id=job['message_id'])
        if report.get('investigation_status') in ('incomplete', 'provider_error'):
            raise RuntimeError('Analyst investigation incomplete')
        control.check()
        if not db.finish_email_forecast(job['message_id'], token, True):
            raise RuntimeError('Forecast claim expired')
        return 'completed'
    except Exception:
        db.finish_email_forecast(job['message_id'], token, False)
        raise
