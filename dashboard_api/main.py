"""Local dashboard API. Set DASHBOARD_API_TOKEN before starting."""
import hmac
import os
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from . import repository as repo
from app import outbound_email

app = FastAPI(title='Agentware dashboard API', docs_url=None, redoc_url=None, openapi_url=None)
from .mission_api import router as mission_router  # noqa: E402
app.include_router(mission_router)
origins = [x.strip() for x in os.getenv('DASHBOARD_CORS_ORIGINS', 'http://localhost:5173').split(',') if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=['GET', 'POST'], allow_headers=['Authorization', 'Content-Type'])

class Page(BaseModel):
    items: list[dict[str, Any]]
    total: int
    offset: int
    limit: int

class Dashboard(BaseModel):
    as_of: str
    balance: dict[str, Any] | None
    receivables: float
    payables: float
    invoices: list[dict[str, Any]]
    bills: list[dict[str, Any]]
    transactions: list[dict[str, Any]]
    signals: list[dict[str, Any]]

class SendReminder(BaseModel):
    review_digest: str

class PlanDecision(BaseModel):
    decision: str
    terms: list[dict[str, Any]]


def auth(authorization: str = Header(default='')):
    token = os.getenv('DASHBOARD_API_TOKEN', '')
    if not token or not hmac.compare_digest(authorization, 'Bearer ' + token):
        raise HTTPException(status_code=401, detail='Authentication required')


def day(as_of: date | None = None):
    selected = as_of or datetime.now(ZoneInfo('America/Toronto')).date()
    if selected > datetime.now(ZoneInfo('America/Toronto')).date():
        raise HTTPException(422, 'Future business dates are not available')
    return selected


def safe(fn, *args):
    try: return fn(*args)
    except HTTPException: raise
    except Exception: raise HTTPException(503, 'Business data is unavailable') from None


def paginate(rows, offset, limit, q=''):
    if q:
        rows = [r for r in rows if q.casefold() in ' '.join(str(v) for v in r.values() if v is not None).casefold()]
    return {'items': rows[offset:offset+limit], 'total': len(rows), 'offset': offset, 'limit': limit}

@app.get('/api/health')
def health(): return {'status': 'ok'}


def business_email():
    value = os.getenv('BUSINESS_EMAIL', '')
    if not value: raise HTTPException(503, 'BUSINESS_EMAIL must be configured')
    return value


@app.get('/api/email-drafts/{action_id}/preview', dependencies=[Depends(auth)])
def preview_draft(action_id: int):
    try: return outbound_email.preview(action_id, business_email())
    except HTTPException: raise
    except ValueError: raise HTTPException(409, 'This draft is no longer eligible. Refresh and review it again.') from None
    except Exception: raise HTTPException(503, 'Draft is unavailable.') from None


@app.post('/api/email-drafts/{action_id}/send', dependencies=[Depends(auth)])
def send_draft(action_id: int, body: SendReminder, request: Request):
    origin = request.headers.get('origin')
    if origin and origin not in origins:
        raise HTTPException(403, 'Origin is not allowed')
    try: return outbound_email.send_via_gmail(action_id, business_email(), body.review_digest)
    except HTTPException: raise
    except ValueError: raise HTTPException(409, 'Draft or Gmail account changed. Review the draft and Gmail account again.') from None
    except Exception:
        raise HTTPException(503, 'Send could not be confirmed. Check the action and Gmail Sent before trying again.') from None

@app.get('/api/dashboard', response_model=Dashboard, dependencies=[Depends(auth)])
def dashboard(as_of: date = Depends(day)):
    return safe(repo.snapshot, as_of)

@app.get('/api/analyst', dependencies=[Depends(auth)])
def analyst(as_of: date = Depends(day)):
    return safe(repo.analyst_case, as_of)

@app.get('/api/analyst-history', dependencies=[Depends(auth)])
def analyst_history(as_of: date = Depends(day)):
    return safe(repo.analyst_history, as_of)

@app.get('/api/forecast-activity', dependencies=[Depends(auth)])
def forecast_activity():
    return safe(repo.forecast_activity)

@app.post('/api/action-plans/{plan_id}/decision', dependencies=[Depends(auth)])
def decide_plan(plan_id: str, body: PlanDecision, request: Request):
    if request.headers.get('origin') and request.headers['origin'] not in origins:
        raise HTTPException(403, 'Origin is not allowed')
    if body.decision not in ('approved', 'rejected'):
        raise HTTPException(422, 'Invalid decision')
    try:
        return repo.db.decide_action_plan(plan_id, body.decision, 'dashboard-token-holder', body.terms)
    except Exception:
        raise HTTPException(409, 'The plan changed or a decision was already recorded. Refresh the plan.') from None

@app.get('/api/{kind}', response_model=Page, dependencies=[Depends(auth)])
def list_records(kind: str, as_of: date = Depends(day), offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100), q: str = Query('', max_length=100)):
    if kind in ('invoices', 'bills', 'transactions', 'payment-signals'):
        data = safe(repo.snapshot, as_of)
        rows = data[{'payment-signals':'signals'}.get(kind, kind)]
    elif kind == 'forecast': rows = safe(repo.forecasts, as_of)
    elif kind == 'actions': rows = safe(repo.actions, as_of)
    elif kind == 'email-drafts': rows = [x for x in safe(repo.actions, as_of) if x.get('draft_text')]
    elif kind == 'events': rows = safe(repo.events, as_of)
    elif kind == 'outbound-emails': rows = safe(repo.outbound_emails, as_of)
    elif kind == 'customers': rows = safe(repo.customers, as_of)
    elif kind == 'payment-history': rows = safe(repo.history, as_of)
    else: raise HTTPException(404, 'Not found')
    return paginate(rows, offset, limit, q)
