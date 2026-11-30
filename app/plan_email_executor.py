"""Execute approved plan emails once; ambiguous Gmail results require reconciliation."""
import os
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP
from email.message import EmailMessage
from email.utils import make_msgid
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from app import control, db, gmail_sender, guardrails
from app.outbound_email import _address, _open_invoice


def execute(action_id: int) -> str:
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
    if not isinstance(decision, dict) or decision.get('decision') != 'approved' or decision.get('terms') != terms or {k: v for k, v in details.items() if k != 'plan_id'} not in (terms or []):
        raise ValueError('Plan approval or terms do not match')
    invoice = _open_invoice(action['target_id'])
    customer = db.get_customer(invoice['customer_id']) or {}
    recipient = _address(customer.get('ap_email') or customer.get('email'))
    sender = _address(os.getenv('BUSINESS_EMAIL', ''))
    deadline = date.fromisoformat(details['pay_by'])
    if deadline < datetime.now(ZoneInfo('America/Toronto')).date():
        raise ValueError('The requested payment deadline has passed')
    number = invoice['invoice_number']
    subject = f'Payment for invoice {number}'
    if action['type'] == 'reminder':
        body = f'Hello, could you confirm whether payment for invoice {number} can reach us by {deadline}? Thank you.'
        history = [a for a in db.get_recent_actions(7) if a.get('id') != action_id and a.get('status') in ('sent', 'done')]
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
    creds = gmail_sender.authorized_sender(sender)
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender, recipient, subject
    message_id = make_msgid(domain='agentware.local')
    message['Message-ID'] = message_id
    message.set_content(body)
    control.check()
    snapshot = {k: invoice[k] for k in ('customer_id', 'invoice_number', 'due_date', 'amount_outstanding')}
    if not db.claim_plan_email(action_id, details, snapshot, recipient, sender, subject, body, message_id):
        raise ValueError('Plan, invoice, or recipient changed; no email sent')
    # Never retry after the claim: any error can mean Gmail accepted the mail.
    control.check()
    gmail_id = gmail_sender.send(creds, message)
    if not db.complete_plan_email(action_id, message_id, gmail_id):
        raise RuntimeError('Gmail accepted the email but the database outcome is unconfirmed')
    return message_id


def process_approved(limit: int = 25) -> dict:
    counts = {'sent': 0, 'blocked': 0}
    cursor = 0
    while True:
        page = db.approved_plan_email_actions(limit, after_id=cursor)
        if not page:
            break
        for action in page:
            cursor = action['id']
            try:
                execute(action['id'])
                counts['sent'] += 1
            except Exception:
                counts['blocked'] += 1
    return counts
