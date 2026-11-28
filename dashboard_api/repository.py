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
    # run_at is the creation time; the schema does not store the forecast's as_of date.
    return records('forecast_runs', 'id,run_at,trigger,n_simulations,shortfall_probability,worst_week,weekly_summary', 'run_at', day)


def actions(day):
    # Status is mutable without history. Suppress earlier snapshots altogether.
    if day < datetime.now(ZoneInfo('America/Toronto')).date(): return []
    return records('actions', 'id,forecast_run_id,type,target_type,target_id,cost,risk_removed,status,draft_text,created_at', 'created_at', day)


def events(day):
    return records('event_log', 'id,ts,step,details', 'ts', day)


def customers(day):
    return records('customers', 'id,name,segment,contact_name,email,ap_email,created_at', 'created_at', day)


def history(day):
    fields = ('id', 'invoice_number', 'customer_name', 'issued_date', 'due_date', 'paid_date', 'amount')
    return [{k: row.get(k) for k in fields} for row in db.get_paid_invoice_history(as_of=day)]
