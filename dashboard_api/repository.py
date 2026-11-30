"""All database access for the dashboard lives here."""
from datetime import date, datetime, time, timedelta
import os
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


def _overview_plans(report):
    """Summarize each completed comparison, including individual tests in bundles."""
    plans = {}
    hypotheses = []
    chosen = ((report.get('recommendation') or {}).get('test') or {}).get('test_id')
    for index, entry in enumerate(report.get('trace', [])):
        result = entry.get('result') or {}
        if entry.get('tool') in ('test_plans', 'test_free_shortlist'):
            comparisons = result.get('plans') or []
        elif entry.get('tool') in ('test_fixes', 'test_supplier_split'):
            comparisons = [result]
        elif entry.get('tool') in ('test_invoice_payment', 'test_cash_flow_idea') and result.get('assumption_only'):
            invoice_test = entry['tool'] == 'test_invoice_payment'
            base_key, alternative_key = ('misses_deadline', 'pays_on_deadline') if invoice_test else ('without_idea', 'with_idea')
            base, alternative = result[base_key], result[alternative_key]
            hypotheses.append({'test_id': f'hypothesis-{index}', 'recommended': False,
                               'actions': [{'type': 'invoice_timing' if invoice_test else 'cash_flow_idea',
                                            'target_id': result.get('invoice_id')}],
                               'risk_91d': alternative['p_shortfall_91d_after'],
                               'daily_shortfall': alternative.get('daily_shortfall'),
                               'after_gaps': alternative.get('after_gaps'),
                               'risk_basis': 'If the tested assumption holds',
                               'outcomes': [{'label': 'Missed deadline' if invoice_test else 'Without the idea',
                                             'risk': base['p_shortfall_91d_after']}]})
            continue
        else:
            continue
        for comparison in comparisons:
            for test in [*(comparison.get('prerequisite_tests') or []), comparison]:
                if test.get('test_id') is None or test.get('p_shortfall_91d_after') is None:
                    continue
                key = test['test_id']
                actions = [{field: action.get(field) for field in
                            ('type', 'target_type', 'target_id', 'new_pay_date', 'pay_by')}
                           for action in test.get('actions', [])]
                plans[key] = {**plans.get(key, {}), 'test_id': key, 'actions': actions,
                              'risk_91d': test['p_shortfall_91d_after'], 'cost': test.get('comparison_cost'),
                              'recommended': key == chosen}
                for field in ('daily_shortfall', 'after_gaps', 'risk_basis'):
                    if field in test:
                        plans[key][field] = test[field]
                supplier = test.get('supplier_outcomes') or {}
                customer = test.get('customer_outcomes') or {}
                outcomes = [(label, branch) for label, branch in (
                    ('Customer pays on time', customer.get('pays_by_deadline')),
                    ('Customer stays unpaid', customer.get('misses_deadline_and_remains_unpaid')),
                    ('Supplier agrees', supplier.get('agrees')),
                    ('Supplier agrees and customers pay', supplier.get('agrees_and_customers_pay')),
                ) if branch and branch.get('p_shortfall_91d_after') is not None]
                if outcomes:
                    plans[key]['outcomes'] = [{'label': label, 'risk': branch['p_shortfall_91d_after']}
                                               for label, branch in outcomes]
    return [*sorted(plans.values(), key=lambda plan: (not plan['recommended'], plan['test_id'])), *hypotheses]


WORKFLOW_TRIGGER_LABELS = {
    'bank_txn': 'Bank statement posted', 'bill': 'Supplier bill or schedule changed',
    'invoice_change': 'Invoice changed', 'daily': 'Daily cash check', 'manual': 'Cash check requested',
}


def _ledger_workflow_label(event_id, trigger):
    if (event_id or '').startswith('demo-overdraft:'):
        return 'Demo overdraft activated'
    return WORKFLOW_TRIGGER_LABELS.get(trigger, 'Ledger change')


def _overview_pending_change(client, day, forecast_at=None, event_id=None):
    """Surface queued work that can make the saved forecast stale."""
    candidates = []
    for table, key in (('email_forecast_queue', 'message_id'), ('seed_forecast_queue', 'event_id')):
        email = key == 'message_id'
        columns = key + ',status,created_at,last_error' + (',email:emails(subject)' if email else ',trigger')
        rows = (client.table(table).select(columns).lte('business_date', day.isoformat())
                .in_('status', ['pending', 'processing', 'failed']).lt('created_at', end_of_day(day))
                .order('created_at', desc=True).limit(5).execute().data or [])
        for row in rows:
            if (forecast_at and row[key] != event_id
                and datetime.fromisoformat(row['created_at']) <= datetime.fromisoformat(forecast_at)):
                continue
            label = ((row.get('email') or {}).get('subject') or 'Incoming customer email') if email else (
                _ledger_workflow_label(row[key], row['trigger']))
            candidates.append({'event_id': row[key], 'status': row['status'], 'label': label,
                               'received_at': row['created_at'], 'last_error': row.get('last_error')})
    current = max(candidates, key=lambda row: datetime.fromisoformat(row['received_at']), default=None)
    if current and current['status'] == 'processing':
        progress = (client.table('event_log').select('details').eq('step', 'analyst_progress')
                    .eq('details->>event_id', current['event_id']).order('id', desc=True).limit(1).execute().data or [])
        if progress:
            current['phase'] = progress[0]['details'].get('phase')
    return current


def _overview_investigation(client, report, trigger=None):
    plan = report.get('recommendation') or {}
    state = _analyst_state(report)['plan_state'] or {}
    terms = {(item.get('type'), item.get('target_id')): item for item in state.get('terms', [])}
    actions = []
    automatic = db.get_action_plan(report['automatic_plan_id']) if report.get('automatic_plan_id') else None
    automatic_actions = [{'id': item['id'], 'status': item['status'], 'type': item['type'],
                          'target_id': item['target_id'], 'automatic': True} for item in (automatic or {}).get('actions', [])]
    for action in [*state.get('actions', []), *automatic_actions]:
        term = terms.get((action['type'], action['target_id']), {})
        actions.append({**action, **{key: term[key] for key in ('old_pay_date', 'new_pay_date', 'pay_by') if key in term}})
    event_id = report.get('event_id')
    trigger = trigger or (report.get('forecast') or {}).get('trigger')
    cause = _ledger_workflow_label(event_id, trigger)
    if trigger == 'email' and event_id:
        mail = (client.table('emails').select('subject').eq('message_id', event_id).limit(1).execute().data or [])
        cause = (mail[0].get('subject') if mail else None) or 'Incoming customer email'
    baseline = report.get('baseline') or {}
    return {'case_key': report.get('case_key'), 'status': report['status'],
            'investigation_status': report.get('investigation_status'), 'summary': report.get('summary'),
            'plan_status': plan.get('status'), 'plan_risk': (plan.get('test') or {}).get('p_shortfall_91d_after'),
            'plan_cost': (plan.get('test') or {}).get('comparison_cost'),
            'remaining_funding': plan.get('remaining_funding'), 'funding_deadline': plan.get('first_risky_day'),
            'as_of': baseline.get('as_of'), 'baseline_risk': baseline.get('risk_91d'),
            'event_id': event_id, 'trigger_label': cause, 'decision': state.get('decision'), 'actions': actions,
            'evidence_checks': sum(entry.get('tool') in ('inspect_record', 'inspect_gap', 'inspect_review_email')
                                   and not (entry.get('result') or {}).get('error') for entry in report.get('trace', [])),
            'tests': _overview_plans(report)}


def _last_overview_intervention(client, day, event_id):
    prefix, _, key = (event_id or '').partition(':')
    plan_id = key if prefix == 'demo-overdraft' else db.get_bill_action_plan_id(event_id)
    if not plan_id:
        # A later monitoring forecast can replace the plan's own follow-up forecast.
        events = (client.table('event_log').select('details')
                  .in_('step', ['bill_due_date_move', 'bill_payment_schedule_confirmed',
                               'plan_email.captured_mailpit', 'plan_email.sent', 'demo.overdraft_activated'])
                  .lt('ts', end_of_day(day)).order('id', desc=True).limit(1).execute().data or [])
        details = events[0]['details'] if events else {}
        plan_id = details.get('plan_id')
        if not plan_id and details.get('action_id'):
            plan_id = (db.get_action(details['action_id']) or {}).get('plan_id')
    report = db.get_cash_risk_case(plan_id) if plan_id else None
    return _overview_investigation(client, report) if report else None


def cash_overview(day):
    """Latest dated forecast at the requested cutoff and its own investigation."""
    client = db.client()
    rows = (client.table('forecast_runs')
            .select('id,run_at,trigger,shortfall_probability,worst_week,weekly_summary,details')
            .lte('details->>as_of', day.isoformat()).order('details->>as_of', desc=True)
            .order('id', desc=True).limit(1).execute().data or [])
    balance = db.get_current_balance(day)
    receivables = sum(row['amount_outstanding'] for row in db.get_unpaid_invoices_as_of(day))
    payables = sum(row['amount'] for row in db.get_unpaid_bills_as_of(day))
    payload = {'as_of': day.isoformat(), 'balance': balance, 'receivables': round(receivables, 2),
               'payables': round(payables, 2), 'forecast': None, 'investigation': None, 'last_intervention': None, 'pending_change': None}
    if not rows:
        payload['pending_change'] = _overview_pending_change(client, day)
        return payload
    saved = rows[0]
    details = saved['details']
    payload['forecast'] = {**saved, 'as_of': details['as_of']}
    payload['forecast'].pop('details')
    payload['forecast'].update(daily=details.get('daily', []), gaps=details.get('gaps', []),
                               risk_threshold=details.get('risk_threshold'), first_risky_day=details.get('first_risky_day'),
                               demo_credit_line=details.get('credit_line', 0))
    cases = (client.table('event_log').select('details').eq('step', 'cash_risk_analyst')
             .eq('details->>forecast_run_id', str(saved['id']))
             .order('id', desc=True).limit(1).execute().data or [])
    event_id = None
    if cases:
        report = cases[0]['details']
        event_id = report.get('event_id')
        payload['investigation'] = _overview_investigation(client, report, saved['trigger'])
        if (event_id or '').startswith(('bill-action:', 'demo-overdraft:')) or not payload['investigation']['tests']:
            payload['last_intervention'] = _last_overview_intervention(client, day, event_id)
    payload['pending_change'] = _overview_pending_change(client, day, saved['run_at'], event_id)
    return payload


def overview_investigation(case_key, day):
    report = db.get_cash_risk_case(case_key)
    if not report or (report.get('baseline') or {}).get('as_of', '') > day.isoformat():
        report = None
    return {'as_of': report['baseline']['as_of'] if report else day.isoformat(), **_analyst_state(report)}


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
            if os.getenv('DEMO_AUTO_ACCEPT_OVERDRAFT') == '1' and any(term['type'] == 'overdraft' for term in plan['terms']):
                state['demo_auto_accept_overdraft'] = True
    return {'report': report, 'plan_state': state}


def analyst_history(day):
    return {'items': [{'id': row['id'], 'recorded_at': row['recorded_at'], 'as_of': day.isoformat(),
                       **_analyst_state(row['report'])} for row in db.get_recent_cash_risk_cases(day)]}


def mailpit_case(message_id, day):
    """Load the saved recommendation for this message, even if a later run exists."""
    view = {'as_of': day.isoformat(), **_analyst_state(None)}
    client = db.client()
    cutoff = end_of_day(day)
    if not (client.table('emails').select('message_id').eq('message_id', message_id).eq('source', 'mailpit')
            .eq('visible', True).lt('received_at', cutoff).limit(1).execute().data):
        return view
    rows = (client.table('event_log').select('details').eq('step', 'cash_risk_analyst')
            .eq('details->>event_id', message_id).lt('ts', cutoff).order('id', desc=True).limit(1).execute().data or [])
    if rows:
        report = rows[0]['details']
        view.update(as_of=report['baseline']['as_of'], **_analyst_state(report))
    return view


def workflow_case(event_id, day):
    if event_id.startswith('mailpit:'):
        return mailpit_case(event_id, day)
    cutoff = end_of_day(day)
    rows = (db.client().table('event_log').select('details').eq('step', 'cash_risk_analyst')
            .eq('details->>event_id', event_id).lt('ts', cutoff).order('id', desc=True).limit(1).execute().data or [])
    report = rows[0]['details'] if rows else None
    return {'as_of': report['baseline']['as_of'] if report else day.isoformat(), **_analyst_state(report)}


def retry_workflow(event_id):
    email = event_id.startswith('mailpit:')
    table, key = ('email_forecast_queue', 'message_id') if email else ('seed_forecast_queue', 'event_id')
    rows = (db.client().table(table).update({'status': 'pending', 'attempts': 0,
            'last_error': None, 'available_at': datetime.now(ZoneInfo('UTC')).isoformat()})
            .eq(key, event_id).in_('status', ['pending', 'failed']).not_.is_('last_error', 'null').execute().data)
    return bool(rows)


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


def mailpit_demo(day, include_ledger=False):
    """Join each local message to its own extraction, forecast job and saved case."""
    client = db.client()
    cutoff = end_of_day(day)
    messages = (client.table('emails').select('message_id,received_at,subject,from_address,body_text')
                .eq('source', 'mailpit').eq('visible', True).lt('received_at', cutoff)
                .order('received_at', desc=True).limit(6).execute().data or [])
    ledger = (client.table('seed_forecast_queue')
              .select('event_id,trigger,status,business_date,created_at,completed_at,last_error')
              .lte('business_date', day.isoformat()).lt('created_at',cutoff)
              .order('created_at', desc=True).limit(6).execute().data or []) if include_ledger else []
    messages.extend({'message_id': row['event_id'], 'source': 'ledger', 'subject': _ledger_workflow_label(row['event_id'], row['trigger']),
                     'from_address': 'Business ledger', 'received_at': row['created_at']} for row in ledger)
    if not messages:
        return {'items': []}
    ids = [row['message_id'] for row in messages]
    extracted = (client.table('processed_emails')
                 .select('message_id,status,classification,model_used,processed_at,error_code').in_('message_id', ids)
                 .lt('processed_at', cutoff).execute().data or [])
    evidence = (client.table('payment_signals').select('source_email_id,type,validation_status')
                .in_('source_email_id', ids).eq('validation_status', 'validated')
                .lt('created_at', cutoff).execute().data or []) if include_ledger else []
    jobs = (client.table('email_forecast_queue').select('message_id,status,business_date,created_at,completed_at,last_error')
            .in_('message_id', ids).lt('created_at', cutoff).execute().data or [])
    fields = ('ts,message_id:details->>event_id,case_status:details->>status,'
              'follow_up_plan_id:details->>follow_up_plan_id,'
              'investigation_status:details->>investigation_status,summary:details->>summary,'
              'risk:details->baseline->risk_91d,risk_limit:details->baseline->action_threshold,'
              'plan_id:details->recommendation->>plan_id,plan_status:details->recommendation->>status,'
              'automatic_plan_id:details->>automatic_plan_id,'
              'rationale:details->recommendation->>rationale,'
              'plan_risk:details->recommendation->test->p_shortfall_91d_after')
    runs = (client.table('event_log').select(fields).eq('step', 'cash_risk_analyst')
            .in_('details->>event_id', ids).lt('ts', cutoff).order('id').execute().data or [])
    plans = {row['plan_id'] for row in runs if row.get('plan_id')}
    automatic_plans = {row['automatic_plan_id'] for row in runs if row.get('automatic_plan_id')}
    plans.update(automatic_plans)
    actions = (client.table('actions').select('id,plan_id,type,target_id,status').in_('plan_id', sorted(plans))
               .execute().data or []) if plans else []
    submitted = [f"action:{action['id']}" for action in actions
                 if action['status'] in ('sent', 'captured_mailpit', 'sending')]
    outbound = (client.table('emails').select('thread_id,subject,to_address,received_at,labels')
                .in_('thread_id', submitted).in_('source', ['outbound_gmail', 'outbound_mailpit'])
                .lt('received_at', cutoff).execute().data or []) if submitted else []
    applied = [action for action in actions if action['status'] == 'done'
               and action['type'] in ('reschedule_bill', 'split_supplier_payment', 'overdraft')]
    receipts = (client.table('event_log').select('step,ts,details')
                 .in_('step', ['bill_due_date_move', 'bill_payment_schedule_confirmed', 'demo.overdraft_activated'])
                 .in_('details->>plan_id', list({action['plan_id'] for action in applied}))
                 .lt('ts', cutoff).execute().data or []) if applied else []
    by_submission = {row['thread_id']: row for row in outbound}
    by_schedule = {(row['details']['plan_id'], row['details']['bill_id']): row for row in receipts if row['step'] != 'demo.overdraft_activated'}
    by_activation = {row['details']['action_id']: row for row in receipts if row['step'] == 'demo.overdraft_activated'}
    for action in actions:
        if action['plan_id'] in automatic_plans:
            action['automatic'] = True
        receipt = by_submission.get(f"action:{action['id']}")
        if receipt and 'captured_mailpit' in (receipt.get('labels') or []):
            action['evidence'] = {'kind': 'mailpit', 'subject': receipt['subject'],
                                  'to_address': receipt['to_address'], 'at': receipt['received_at']}
        schedule = by_schedule.get((action['plan_id'], action['target_id']))
        if schedule and action['status'] == 'done' and action['type'] in ('reschedule_bill', 'split_supplier_payment'):
            action['evidence'] = {'kind': 'schedule', 'pay_on': schedule['details'].get('new_pay_date'),
                                  'schedule_id': schedule['details'].get('schedule_id'), 'at': schedule['ts']}
        activated = by_activation.get(action['id'])
        if activated:
            action['evidence'] = {'kind': 'demo_overdraft', 'limit': activated['details']['available_limit'], 'at': activated['ts']}
    by_extract = {row['message_id']: row for row in extracted}
    by_job = {row['event_id']: row for row in ledger}
    by_job.update({row['message_id']: row for row in jobs})
    by_run = {row['message_id']: row for row in runs}
    return {'items': [{**message, 'body_text': (message.get('body_text') or '')[:420],
                       'extraction': by_extract.get(message['message_id']), 'job': by_job.get(message['message_id']),
                       'verified_signals': list(dict.fromkeys(row['type'] for row in evidence
                                             if row['source_email_id'] == message['message_id'])),
                       'forecast': by_run.get(message['message_id']),
                       'actions': [action for action in actions if action['plan_id'] in (
                           by_run.get(message['message_id'], {}).get('plan_id'),
                           by_run.get(message['message_id'], {}).get('automatic_plan_id'))]}
                      for message in sorted(messages, key=lambda message: message['received_at'], reverse=True)[:8]]}


def events(day):
    return db._all(db.client().table('event_log').select('id,ts,step,details').neq('step', 'workflow.simulation')
                   .lt('ts', end_of_day(day)).order('ts', desc=True))


def outbound_emails(day):
    rows = records('emails', 'message_id,thread_id,to_address,subject,body_text,received_at,source,labels', 'received_at', day)
    result = []
    for row in rows:
        if row.get('source') not in ('outbound_gmail', 'outbound_mailpit'):
            continue
        labels = row.get('labels') or []
        thread = row.get('thread_id') or ''
        action = db.get_action(int(thread[7:])) if thread.startswith('action:') and thread[7:].isdigit() else None
        case = db.get_cash_risk_case(action['plan_id']) if action and action.get('plan_id') else None
        rationale = ((case or {}).get('recommendation') or {}).get('rationale')
        status = 'outcome unconfirmed'
        if 'gmail_accepted' in labels:
            status = 'accepted by Gmail'
        elif 'captured_mailpit' in labels:
            status = 'captured locally in Mailpit'
        result.append({**row, 'submitted_at': row.get('received_at'), 'status': status,
                       'reason': rationale or (f"{action['type']} for {action['target_type']} {action['target_id']}" if action else 'Action unavailable')})
    return result


def customers(day):
    return records('customers', 'id,name,segment,contact_name,email,ap_email,created_at', 'created_at', day)


def history(day):
    fields = ('id', 'invoice_number', 'customer_name', 'issued_date', 'due_date', 'paid_date', 'amount')
    return [{k: row.get(k) for k in fields} for row in db.get_paid_invoice_history(as_of=day)]
