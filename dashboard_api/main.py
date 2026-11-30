"""Local dashboard API. Set DASHBOARD_API_TOKEN before starting."""
import hmac
import os
from datetime import date, datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from . import repository as repo
from .access import ORIGINS, check_origin
from app import bank_statement, outbound_email, supplier_actions
from app.email_sources.mailpit_source import normalize as normalize_mailpit
from scripts.simulate_incoming_email import DemoEmailScenario, build_message

app = FastAPI(title='Agentware dashboard API', docs_url=None, redoc_url=None, openapi_url=None)
from .mission_api import router as mission_router  # noqa: E402
app.include_router(mission_router)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=['GET', 'POST'], allow_headers=['Authorization', 'Content-Type'])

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


class ApplyBillChange(BaseModel):
    review_digest: str
    confirmation: str | None = None


class BankStatement(BaseModel):
    source: str = Field(min_length=1, max_length=80)
    as_of: date
    closing_balance: str = Field(min_length=1, max_length=30)
    csv: str = Field(max_length=500_000)


class MailpitDemoMessage(BaseModel):
    as_of: date
    invoice_number: str = Field(min_length=1, max_length=64)
    scenario: DemoEmailScenario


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


@app.get('/api/session', dependencies=[Depends(auth)])
def dashboard_session():
    return {'connected': True}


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
    check_origin(request)
    try: return outbound_email.send_via_gmail(action_id, business_email(), body.review_digest)
    except HTTPException: raise
    except ValueError: raise HTTPException(409, 'Draft or Gmail account changed. Review the draft and Gmail account again.') from None
    except Exception:
        raise HTTPException(503, 'Send could not be confirmed. Check the action and Gmail Sent before trying again.') from None

@app.get('/api/dashboard', response_model=Dashboard, dependencies=[Depends(auth)])
def dashboard(as_of: date = Depends(day)):
    return safe(repo.snapshot, as_of)


@app.get('/api/cash-overview', dependencies=[Depends(auth)])
def cash_overview(as_of: date = Depends(day)):
    return safe(repo.cash_overview, as_of)


@app.get('/api/cash-overview/{case_key}', dependencies=[Depends(auth)])
def overview_investigation(case_key: str, as_of: date = Depends(day)):
    return safe(repo.overview_investigation, case_key, as_of)

@app.get('/api/analyst', dependencies=[Depends(auth)])
def analyst(as_of: date = Depends(day)):
    return safe(repo.analyst_case, as_of)

@app.get('/api/analyst-history', dependencies=[Depends(auth)])
def analyst_history(as_of: date = Depends(day)):
    return safe(repo.analyst_history, as_of)

@app.get('/api/forecast-activity', dependencies=[Depends(auth)])
def forecast_activity():
    return safe(repo.forecast_activity)


@app.get('/api/mailpit-demo', dependencies=[Depends(auth)])
def mailpit_demo(as_of: date = Depends(day)):
    return safe(repo.mailpit_demo, as_of)


@app.get('/api/mailpit-demo/{message_id}/case', dependencies=[Depends(auth)])
def mailpit_case(message_id: str, as_of: date = Depends(day)):
    return safe(repo.mailpit_case, message_id, as_of)


@app.get('/api/workflow', dependencies=[Depends(auth)])
def workflow(as_of: date = Depends(day)):
    return safe(repo.mailpit_demo, as_of, True)


@app.get('/api/workflow/{event_id}/case', dependencies=[Depends(auth)])
def workflow_case(event_id: str, as_of: date = Depends(day)):
    return safe(repo.workflow_case, event_id, as_of)


@app.post('/api/workflow/cash-check', dependencies=[Depends(auth)])
def workflow_cash_check(request: Request):
    check_origin(request)
    event_id = f'cash-check:{uuid4()}'
    safe(repo.db.queue_manual_forecast, event_id, day())
    return {'event_id': event_id, 'received_at': datetime.now(ZoneInfo('UTC')).isoformat()}


@app.post('/api/workflow/{event_id}/retry', dependencies=[Depends(auth)])
def retry_workflow(event_id: str, request: Request):
    check_origin(request)
    if not safe(repo.retry_workflow, event_id):
        raise HTTPException(409, 'This investigation is already running or no longer needs a retry.')
    return {'queued': True}


@app.post('/api/mailpit-demo', dependencies=[Depends(auth)])
def send_demo_message(body: MailpitDemoMessage, request: Request):
    check_origin(request)
    today = day()
    if today != body.as_of:
        raise HTTPException(422, 'Select today’s business date to send a demo email.')
    invoice = safe(repo.db.get_invoice_by_number, body.invoice_number)
    if (not invoice or invoice['status'] == 'draft' or not invoice.get('customer_id')
        or invoice['amount_outstanding'] <= 0):
        raise HTTPException(422, 'Choose an issued, open customer invoice.')
    customer = safe(repo.db.get_customer, invoice['customer_id']) or {}
    inbox = os.getenv('BUSINESS_EMAIL') or 'northboundbox@gmail.com'
    try:
        message = build_message(invoice, customer, inbox, today, body.scenario)
        message.replace_header('Subject', f"{message['Subject']} ({body.scenario})")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    sender = message['From'].addresses[0]
    recipient = message['To'].addresses[0]
    mail = {'Subject': str(message['Subject']), 'Text': message.get_content(),
            'From': {'Address': sender.addr_spec, 'Name': sender.display_name},
            'To': [{'Address': recipient.addr_spec, 'Name': recipient.display_name}]}
    received_at = datetime.now(ZoneInfo('UTC')).isoformat()
    row = normalize_mailpit(mail, {'ID': '', 'Created': received_at}, recipient.addr_spec)
    if row is None:
        raise HTTPException(422, 'Choose an invoice with a customer email outside the business inbox.')
    try:
        response = httpx.post('http://127.0.0.1:8025/api/v1/send', timeout=5, trust_env=False, json={
            'From': {'Email': sender.addr_spec, 'Name': sender.display_name},
            'To': [{'Email': recipient.addr_spec, 'Name': recipient.display_name}],
            'Subject': mail['Subject'], 'Text': mail['Text'],
        })
        response.raise_for_status()
        receipt = response.json()['ID']
        if not isinstance(receipt, str) or not receipt:
            raise ValueError('Missing Mailpit receipt')
    except httpx.ConnectError:
        raise HTTPException(503, 'Start the local Mailpit service and try again.') from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(503, 'Mailpit receipt could not be confirmed. Check the Mailpit inbox before resending.') from None
    row['message_id'] = f'mailpit:{receipt}'
    try:
        repo.db.upsert_emails([row])
    except Exception:
        # Mailpit already accepted this exact ID. The watcher retries the idempotent import.
        pass
    return {key: row[key] for key in ('message_id', 'subject', 'received_at', 'from_address', 'body_text')}


@app.get('/api/bill-actions/{action_id}/preview', dependencies=[Depends(auth)])
def preview_bill_action(action_id: int):
    try:
        return supplier_actions.preview(action_id, day())
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        raise HTTPException(503, 'The schedule preview is unavailable.') from None


@app.post('/api/bank-statements', dependencies=[Depends(auth)])
def post_statement(body: BankStatement, request: Request):
    check_origin(request)
    day(body.as_of)
    try:
        return bank_statement.post_csv(body.csv, body.source, body.as_of, body.closing_balance)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except Exception:
        raise HTTPException(409, 'The import could not be posted. Check the closing balance, transaction IDs and invoice references.') from None


@app.post('/api/bill-actions/{action_id}/apply', dependencies=[Depends(auth)])
def apply_bill_action(action_id: int, body: ApplyBillChange, request: Request):
    check_origin(request)
    try:
        return supplier_actions.apply(action_id, day(), body.confirmation, body.review_digest)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        raise HTTPException(409, 'The schedule could not be applied. Check the recorded terms and kill switch.') from None

@app.post('/api/action-plans/{plan_id}/decision', dependencies=[Depends(auth)])
def decide_plan(plan_id: str, body: PlanDecision, request: Request):
    check_origin(request)
    if body.decision not in ('approved', 'rejected'):
        raise HTTPException(422, 'Invalid decision')
    try:
        if body.decision == 'approved' and os.getenv('DEMO_AUTO_ACCEPT_OVERDRAFT') == '1':
            return repo.db.approve_demo_overdraft_plan(plan_id, 'dashboard-token-holder', body.terms)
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
    elif kind == 'follow-ups': rows = safe(repo.db.get_cash_followups, as_of)
    elif kind == 'customers': rows = safe(repo.customers, as_of)
    elif kind == 'payment-history': rows = safe(repo.history, as_of)
    else: raise HTTPException(404, 'Not found')
    return paginate(rows, offset, limit, q)
