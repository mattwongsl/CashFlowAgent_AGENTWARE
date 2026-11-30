"""Submit approved plan emails once through Gmail or the local Mailpit inbox."""
import os
import smtplib
from contextlib import nullcontext
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP
from email.message import EmailMessage
from email.utils import make_msgid
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from app import control, db, gmail_sender, guardrails
from app.outbound_email import _address, _open_invoice


def execute(action_id: int, *, transport: str = "gmail") -> str:
    if transport not in ("gmail", "mailpit"):
        raise ValueError("Choose Gmail or Mailpit for outbound email")
    load_dotenv()
    control.check()
    action = db.get_action(action_id)
    if not action or action.get('status') != 'approved' or not action.get('plan_id') or action.get('type') not in ('reminder', 'discount_offer') or action.get('target_type') != 'invoice':
        raise ValueError('Action is not an approved plan email')
    plan = db.get_action_plan(action['plan_id'])
    decisions = (plan or {}).get('action_plan_decisions') or []
    decision = decisions[0] if isinstance(decisions, list) and decisions else decisions
    terms = (plan or {}).get('terms')
    details = action.get('details') or {}
    exact_terms = {k: v for k, v in details.items() if k != 'plan_id'} in (terms or [])
    if (plan or {}).get('requires_client_approval') is False:
        allowed = (transport == 'mailpit' and action['type'] == 'reminder' and action.get('cost') == 0
                   and action['plan_id'].endswith(':mailpit-reminders'))
    else:
        allowed = isinstance(decision, dict) and decision.get('decision') == 'approved' and decision.get('terms') == terms
    if not exact_terms or not allowed:
        raise ValueError('Plan approval or terms do not match')
    invoice = _open_invoice(action['target_id'])
    customer = db.get_customer(invoice['customer_id']) or {}
    recipient = _address(customer.get('ap_email') or customer.get('email'))
    sender = _address(os.getenv('BUSINESS_EMAIL') or ('northboundbox@gmail.com' if transport == 'mailpit' else ''))
    deadline = date.fromisoformat(details['pay_by'])
    if deadline < datetime.now(ZoneInfo('America/Toronto')).date():
        raise ValueError('The requested payment deadline has passed')
    number = invoice['invoice_number']
    subject = f'Payment for invoice {number}'
    if action['type'] == 'reminder':
        body = f'Hello, could you confirm whether payment for invoice {number} can reach us by {deadline}? Thank you.'
        history = [a for a in db.get_recent_actions(7) if a.get('id') != action_id
                   and a.get('status') in ('sent', 'done', 'captured_mailpit')]
        policy = guardrails.authorize('reminder', target_id=action['target_id'], recipient=recipient, customer=customer, history=history)
        if not policy.allowed:
            raise ValueError('Reminder is outside the configured policy')
    else:
        pct = Decimal(str(details['discount_pct']))
        amount = Decimal(str(details['discounted_amount']))
        current = Decimal(str(invoice['amount_outstanding']))
        if not Decimal('0') < pct < Decimal('1') or amount != (current * (1 - pct)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP):
            raise ValueError('Invoice no longer matches the approved discount')
        body = (f'Hello, we can offer a {pct:.2%} discount on invoice {number} if payment of CAD '
                f'{amount:,.2f} reaches us by {deadline}. Please confirm if you can meet that date. Thank you.')
    creds = gmail_sender.authorized_sender(sender) if transport == 'gmail' else None
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender, recipient, subject
    message_id = make_msgid(domain='agentware.local')
    message['Message-ID'] = message_id
    message.set_content(body)
    control.check()
    snapshot = {k: invoice[k] for k in ('customer_id', 'invoice_number', 'due_date', 'amount_outstanding')}
    connection = smtplib.SMTP('127.0.0.1', 1025, timeout=10) if transport == 'mailpit' else nullcontext()
    with connection as smtp:
        if not db.claim_plan_email(action_id, details, snapshot, recipient, sender, subject, body, message_id,
                                  transport=transport):
            raise ValueError('Plan, invoice, or recipient changed; no email submitted')
        # A timeout after submission can mean the provider already accepted the email.
        control.check()
        gmail_id = None
        if smtp is not None:
            if smtp.send_message(message):
                raise RuntimeError('Mailpit rejected a recipient')
        else:
            gmail_id = gmail_sender.send(creds, message)
    if not db.complete_plan_email(action_id, message_id, gmail_id):
        raise RuntimeError('Email accepted but the database outcome is unconfirmed')
    return message_id


def process_approved(limit: int = 25, *, transport: str = 'gmail') -> dict:
    counts = {'sent': 0, 'blocked': 0}
    cursor = 0
    while True:
        page = db.approved_plan_email_actions(limit, after_id=cursor)
        if not page:
            break
        for action in page:
            cursor = action['id']
            if transport != 'mailpit' and (action.get('plan_id') or '').endswith(':mailpit-reminders'):
                continue
            try:
                execute(action['id'], transport=transport)
                counts['sent'] += 1
            except Exception:
                counts['blocked'] += 1
    return counts
