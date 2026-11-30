"""All database access for the dashboard lives here."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from app import db


def end_of_day(day: date) -> str:
    return datetime.combine(day + timedelta(days=1), time.min, ZoneInfo('America/Toronto')).isoformat()


def snapshot(day: date):
    invoices = db.get_unpaid_invoices_as_of(day)
    # The current dispute state has no effective timestamp; do not expose it historically.
    for invoice in invoices:
        if invoice['status'] == 'disputed':
            invoice['status'] = 'overdue' if invoice['due_date'] < day.isoformat() else 'sent'
    bills = db.get_unpaid_bills_as_of(day)
    for bill in bills:
        bill.pop('scheduled_pay_date', None)  # Reschedules have no history.
    return {'as_of': day.isoformat(), 'balance': db.get_current_balance(day),
            'receivables': round(sum(x['amount_outstanding'] for x in invoices), 2),
            'payables': round(sum(x['amount'] for x in bills), 2),
            'invoices': invoices, 'bills': bills,
            'transactions': db.get_bank_transactions(as_of=day),
            'signals': db.get_payment_signals(day)}


def records(table: str, columns: str, timestamp: str, day: date):
    return db._all(db.client().table(table).select(columns).lt(timestamp, end_of_day(day)).order(timestamp, desc=True))


def forecasts(day):
    return db.get_dashboard_forecasts(day)


def analyst_case(day):
    report = db.get_latest_cash_risk_case(day)
    return {'as_of': day.isoformat(), **_analyst_state(report)}


def _analyst_state(report):
    state = None
    if report:
        plan_id = (report.get('recommendation') or {}).get('plan_id')
        plan = db.get_action_plan(plan_id) if plan_id and report.get('action_ids') else None
        if plan:
            decision = plan.get('action_plan_decisions')
            if isinstance(decision, list):
                decision = decision[0] if decision else None
            state = {
                'terms': plan['terms'], 'requires_client_approval': plan['requires_client_approval'],
                'decision': decision['decision'] if decision else None,
                'decided_at': decision['decided_at'] if decision else None,
                'actions': [{'id': item['id'], 'status': item['status'], 'type': item['type'],
                             'target_id': item['target_id']} for item in plan['actions']],
            }
    return {'report': report, 'plan_state': state}


def analyst_history(day):
    return {'items': [{'id': row['id'], 'recorded_at': row['recorded_at'], 'as_of': day.isoformat(),
                       **_analyst_state(row['report'])} for row in db.get_recent_cash_risk_cases(day)]}


def actions(day):
    # Status is mutable without history. Suppress earlier snapshots altogether.
    if day < datetime.now(ZoneInfo('America/Toronto')).date(): return []
    return records('actions', 'id,forecast_run_id,type,target_type,target_id,cost,risk_removed,status,draft_text,created_at,plan_id', 'created_at', day)


def forecast_activity():
    fields = 'business_date,status,attempts,created_at,completed_at,available_at,last_error'
    emails = (db.client().table('email_forecast_queue').select(fields).order('created_at', desc=True).limit(8).execute().data or [])
    changes = (db.client().table('seed_forecast_queue').select(fields + ',trigger').order('created_at', desc=True).limit(8).execute().data or [])
    processed = (db.client().table('processed_emails').select('status,attempts,processed_at,error_code,classification')
                 .order('processed_at', desc=True).limit(8).execute().data or [])
    items = ([{**item, 'source': 'email forecast'} for item in emails]
             + [{**item, 'source': 'business change'} for item in changes]
             + [{'source': 'email extraction', 'trigger': item.get('classification'), 'status': item.get('status'),
                 'attempts': item.get('attempts'), 'created_at': item.get('processed_at'), 'last_error': item.get('error_code')}
                for item in processed])
    items.sort(key=lambda x: x.get('created_at') or '', reverse=True)
    return {'items': items[:10]}


def events(day):
    return records('event_log', 'id,ts,step,details', 'ts', day)


def outbound_emails(day):
    rows = records('emails', 'message_id,thread_id,to_address,subject,body_text,received_at,source,labels', 'received_at', day)
    result = []
    for row in rows:
        if row.get('source') != 'outbound_gmail':
            continue
        labels = row.get('labels') or []
        thread = row.get('thread_id') or ''
        action = db.get_action(int(thread[7:])) if thread.startswith('action:') and thread[7:].isdigit() else None
        case = db.get_cash_risk_case(action['plan_id']) if action and action.get('plan_id') else None
        rationale = ((case or {}).get('recommendation') or {}).get('rationale')
        result.append({**row, 'submitted_at': row.get('received_at'), 'status': 'accepted by Gmail' if 'gmail_accepted' in labels else 'outcome unconfirmed',
                       'reason': rationale or (f"{action['type']} for {action['target_type']} {action['target_id']}" if action else 'Action unavailable')})
    return result


def customers(day):
    return records('customers', 'id,name,segment,contact_name,email,ap_email,created_at', 'created_at', day)


def history(day):
    fields = ('id', 'invoice_number', 'customer_name', 'issued_date', 'due_date', 'paid_date', 'amount')
    return [{k: row.get(k) for k in fields} for row in db.get_paid_invoice_history(as_of=day)]
