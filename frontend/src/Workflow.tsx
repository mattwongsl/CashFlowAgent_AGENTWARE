import {useEffect, useState} from 'react';
import {Link, useSearchParams} from 'react-router-dom';
import {BankStatementForm} from './BankStatementForm';
import {AnalystCase} from './AnalystCase';
import {get, post} from './services/api';
import type {AnalystCaseResult, Page} from './types/api';

type Execution = {
  id: number; type: string; status: string; target_id?: number; automatic?: boolean;
  evidence?: {kind: 'mailpit' | 'schedule' | 'demo_overdraft'; subject?: string; to_address?: string;
    pay_on?: string; schedule_id?: number; limit?: number; at: string};
};

type DemoMessage = {
  message_id: string; subject: string; from_address: string; body_text: string; received_at: string;
  source?: 'ledger';
  verified_signals?: string[];
  extraction: {status: string; classification?: string; model_used?: string; error_code?: string} | null;
  job: {status: string; last_error?: string} | null;
  forecast: {risk?: number; risk_limit?: number; plan_risk?: number; plan_status?: string;
    investigation_status?: string; summary?: string; rationale?: string; case_status?: string; ts?: string;
    follow_up_plan_id?: string} | null;
  actions: Execution[];
};
type ChangeReceipt = Pick<DemoMessage, 'message_id' | 'subject' | 'from_address' | 'received_at' | 'body_text'>;

const label = (value: string) => value.replace(/_/g, ' ');
const percent = (value: number) => `${(value * 100).toFixed(2)}%`;
const currency = new Intl.NumberFormat('en-CA', {style: 'currency', currency: 'CAD'});
const issueType = (extraction: DemoMessage['extraction']) =>
  extraction?.classification && extraction.status !== 'irrelevant' ? label(extraction.classification) : '';

function executionStatus(action: Execution) {
  if (action.evidence?.kind === 'demo_overdraft') return 'Activated in demo';
  if (action.evidence?.kind === 'mailpit') return action.automatic ? 'Sent automatically to Mailpit' : 'captured locally in Mailpit';
  if (action.evidence?.kind === 'schedule') return 'Applied in the ledger';
  if (action.status === 'captured_mailpit' || action.status === 'done') return 'completed · receipt unavailable';
  if (action.status === 'sending') return 'submission in progress or unconfirmed';
  if (action.status === 'approved') {
    if (action.automatic) return 'Queued for automatic Mailpit send';
    if (['reminder', 'discount_offer'].includes(action.type)) return 'approved · waiting for submission';
    if (['overdraft', 'invoice_finance'].includes(action.type)) return 'approved · lender confirmation needed';
    return 'approved · ready for review and apply';
  }
  return label(action.status);
}

function CaseReview({message, date, token}: {message: DemoMessage; date: string; token: string}) {
  const [data, setData] = useState<AnalystCaseResult | null>(null);
  const [error, setError] = useState('');
  const path = `workflow/${encodeURIComponent(message.message_id)}/case`;
  const revision = `${message.forecast?.ts}:${message.actions.map(action => `${action.id}:${action.status}`).join(',')}`;
  async function refresh() {
    const result = await get<AnalystCaseResult>(path, token, {as_of: date});
    setData(result);
    setError('');
  }
  useEffect(() => {
    let active = true;
    get<AnalystCaseResult>(path, token, {as_of: date}).then(result => {
      if (active) { setData(result); setError(''); }
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, token, date, revision]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading this investigation…</p>;
  const savedActions = data.plan_state?.actions || [];
  const completed = savedActions.length > 0 && savedActions.every(action => ['done', 'sent', 'captured_mailpit'].includes(action.status));
  const heading = completed ? 'Plan actions completed' : data.plan_state?.decision === 'approved' ? 'Apply approved actions'
    : data.plan_state?.terms?.length && !data.plan_state.decision ? 'Review and approve' : 'Investigation details';
  return <div id={data.plan_state?.decision === 'approved' ? 'verify' : undefined}>
    <AnalystCase data={data} token={token} onChange={refresh} heading={heading}/>
  </div>;
}

function EmailTimeline({message, date, token, onRetry}:
  {message: DemoMessage; date: string; token: string; onRetry: () => Promise<void>}) {
  const {extraction, job, forecast, actions} = message;
  const investigating = job?.status === 'processing';
  const finished = extraction?.status === 'irrelevant' && !job;
  const issue = issueType(extraction);
  const receipts = actions.some(action => action.evidence);
  const needsApproval = actions.some(action => action.status === 'awaiting_approval');
  const readyToApply = actions.some(action => action.status === 'approved'
    && ['reschedule_bill', 'split_supplier_payment'].includes(action.type));
  const nextAction = !forecast || investigating ? null : needsApproval ? {anchor: 'review', title: 'Review & approve'}
    : readyToApply ? {anchor: 'verify', title: 'Apply approved changes'}
    : receipts ? {anchor: 'action-outcomes', title: 'View action receipts'} : null;
  const followUpPlan = forecast?.follow_up_plan_id;
  const planLabel = followUpPlan ? 'Approved plan continues' : forecast?.case_status === 'monitor' ? 'Continue monitoring'
    : forecast?.plan_status === 'unresolved' ? 'Funding gap remains'
    : forecast?.plan_status === 'awaiting_approval' ? 'Plan prepared for review'
    : label(forecast?.investigation_status || forecast?.plan_status || 'Waiting for forecast');

  return <article className="panel workflow-investigation" id="investigate">
    <div className="section-head">
      <div><div className="workflow-kicker">{message.source === 'ledger' ? 'Ledger event' : 'Incoming email'}</div>
        <h2>{message.subject || '(No subject)'}</h2></div>
      <div className="workflow-case-buttons">
        <Link className="overview-button" to={`/mission?event=${encodeURIComponent(message.message_id)}`}>
          {job?.status === 'done' ? 'Open in Mission Control' : 'Watch in Mission Control'} →
        </Link>
        {nextAction && <a className="overview-button overview-primary" href={`#${nextAction.anchor}`}>{nextAction.title} ↓</a>}
        {job?.last_error && ['pending', 'failed'].includes(job.status) &&
          <button className="workflow-secondary" onClick={() => void onRetry()}>Retry investigation</button>}
      </div>
    </div>
    <div className="email-timeline">
    <ol>
      {message.source !== 'ledger' && <><li data-reached="true">
        <strong>Email received</strong>
        <div>{message.from_address} · {new Date(message.received_at).toLocaleTimeString()}</div>
        <blockquote>{message.body_text}</blockquote>
      </li>
      <li data-reached={Boolean(extraction)}>
        <strong>Email classification</strong>
        <div>{issue ? <>Classified as <b>{issue}</b>
          {extraction?.model_used && <small> · {extraction.model_used === 'verified-dispute'
            ? 'Mailpit test rule matched invoice and sender' : `Classifier ${extraction.model_used}`}</small>}</>
          : extraction ? (finished ? 'No payment signal' : label(extraction.status)) : 'Waiting for the email worker'}</div>
        {message.verified_signals?.length ? <div>Verified and saved to Supabase · {message.verified_signals.map(label).join(', ')}</div>
          : issue && <div>No active verified payment signal for this email.</div>}
        {extraction?.classification === 'payment_confirmation' && <div>Match a bank receipt to confirm the money arrived.</div>}
        {extraction?.error_code && <div>{label(extraction.error_code)}</div>}
      </li></>}
      <li data-reached={Boolean(job || forecast)}>
        <strong>91-day forecast</strong>
        <div>{typeof forecast?.risk === 'number'
          ? `${percent(forecast.risk)} shortfall risk${typeof forecast.risk_limit === 'number'
            ? ` · owner’s limit ${percent(forecast.risk_limit)}` : ''}`
          : finished ? 'No forecast needed for this email'
            : job?.status === 'processing' ? 'Forecast and investigation running'
            : job ? (job.status === 'pending' && !job.last_error ? 'Queued for the forecast worker' : label(job.last_error || job.status))
            : 'Waiting for payment evidence'}</div>
      </li>
      <li id={followUpPlan ? 'review' : undefined} data-reached={Boolean(forecast)}>
        <strong>{forecast ? planLabel : 'Analyst outcome'}</strong>
        {typeof forecast?.plan_risk === 'number' && <div>Simulated risk with the plan {percent(forecast.plan_risk)}</div>}
        {investigating && <p>Investigation running.</p>}
        {!investigating && forecast?.summary && <p>{forecast.summary}</p>}
      </li>
    </ol>
    </div>
    {followUpPlan ? <div id="verify">
      <Link to={`/investigations/${encodeURIComponent(followUpPlan)}`} className="workflow-secondary"
        state={{asOf: date, returnTo: `/workflow?event=${encodeURIComponent(message.message_id)}`}}>Open approved plan →</Link>
    </div> : forecast && !investigating && <div id="review"><CaseReview message={message} date={date} token={token}/></div>}
    {actions.length > 0 && <section id="action-outcomes" className="workflow-receipts">
        <h3>Action outcomes</h3>
        {actions.map(action => <div className="email-action-outcome" key={action.id}>
          <div><strong>{action.evidence?.kind === 'schedule' && action.target_id ? `Bill ${action.target_id}` : label(action.type)}</strong>
            {' · '}{executionStatus(action)}</div>
          {action.evidence?.kind === 'mailpit' && <small>“{action.evidence.subject}” to {action.evidence.to_address}
            {' · '}<a href="http://localhost:8025" target="_blank" rel="noreferrer">Open capture inbox ↗</a>
          </small>}
          {action.evidence?.kind === 'schedule' && <small>{action.evidence.pay_on
            ? `Payment now scheduled for ${action.evidence.pay_on}`
            : `Confirmed installment schedule ${action.evidence.schedule_id}`}</small>}
          {action.evidence?.kind === 'demo_overdraft' && typeof action.evidence.limit === 'number' && <small>
            {currency.format(action.evidence.limit)} in simulated credit available · Automatic reforecast requested
          </small>}
        </div>)}
      </section>}
  </article>;
}

function eventStatus(item: DemoMessage) {
  if (item.job?.last_error && item.job.status !== 'processing') return item.job.status === 'failed' ? 'Needs retry' : 'Retry pending';
  if (item.job?.status === 'processing') return 'Investigating';
  if (item.job?.status === 'pending') return 'Queued';
  if (item.forecast?.follow_up_plan_id) return 'Forecast refreshed';
  if (item.actions.some(action => action.status === 'awaiting_approval')) return 'Needs approval';
  if (item.actions.some(action => action.status === 'approved'
    && ['reschedule_bill', 'split_supplier_payment'].includes(action.type))) return 'Ready to apply';
  if (item.actions.some(action => action.automatic && ['approved', 'sending'].includes(action.status))) return 'Sending reminders';
  if (item.actions.some(action => ['approved', 'sending'].includes(action.status))) return 'Actions pending';
  if (item.actions.length > 0 && item.actions.every(action => ['done', 'sent', 'captured_mailpit'].includes(action.status))) return 'Actions complete';
  if (item.forecast?.case_status === 'monitor') return 'Monitoring';
  if (item.forecast?.plan_status === 'unresolved') return 'Funding gap remains';
  if (item.forecast) return 'Review results';
  if (item.job?.status === 'done') return 'Forecast saved';
  if (item.extraction?.status === 'irrelevant') return 'No forecast needed';
  if (['failed', 'retry'].includes(item.extraction?.status || '')) return 'Email reading failed';
  if (item.extraction?.status === 'review_required') return 'Email needs review';
  if (item.extraction?.status === 'processing') return 'Reading email';
  return 'Waiting to read';
}

export function Workflow({date, token, canTrigger}: {date: string; token: string; canTrigger: boolean}) {
  const [search] = useSearchParams();
  const requestedEvent = search.get('event') || '';
  const [invoices, setInvoices] = useState<Page['items']>([]);
  const [messages, setMessages] = useState<DemoMessage[]>([]);
  const [newChanges, setNewChanges] = useState<DemoMessage[]>([]);
  const [latestSubmission, setLatestSubmission] = useState('');
  const [invoice, setInvoice] = useState('');
  const [scenario, setScenario] = useState('dispute');
  const [loading, setLoading] = useState(true);
  const [showBank, setShowBank] = useState(() => search.get('import') === 'bank');
  const [submitting, setSubmitting] = useState(false);
  const [selectedMessage, setSelectedMessage] = useState(requestedEvent);
  const [pollError, setPollError] = useState('');
  const [submitError, setSubmitError] = useState('');

  useEffect(() => {
    let active = true;
    let pending = false;
    setLoading(true);
    setMessages([]);
    setNewChanges([]);
    setLatestSubmission('');
    setInvoice('');
    setInvoices([]);
    setSubmitError('');
    setSelectedMessage(requestedEvent);
    get<Page>('invoices', token, {as_of: date, limit: '100'}).then(result => {
      if (active) setInvoices([...result.items].sort((a, b) => Number(b.amount_outstanding) - Number(a.amount_outstanding)));
    }).catch(error => { if (active) setSubmitError(error.message); });
    async function poll() {
      if (pending) return;
      pending = true;
      try {
        const result = await get<{items: DemoMessage[]}>('workflow', token, {as_of: date});
        if (active) {
          setMessages(result.items);
          setNewChanges(changes => changes.filter(change => !result.items.some(item => item.message_id === change.message_id)));
          setPollError('');
        }
      } catch (error) {
        if (active) setPollError((error as Error).message);
      } finally {
        pending = false;
        if (active) setLoading(false);
      }
    }
    void poll();
    const timer = window.setInterval(poll, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, [date, token, requestedEvent]);

  const recentChanges = [...newChanges.filter(change => !messages.some(message => message.message_id === change.message_id)), ...messages];
  const current = recentChanges.find(message => message.message_id === selectedMessage) || recentChanges[0];
  const submittedChange = recentChanges.find(message => message.message_id === latestSubmission);
  const otherRunActive = submittedChange && messages.some(message => message.message_id !== submittedChange.message_id && message.job?.status === 'processing');

  function followChange(change: DemoMessage) {
    setNewChanges(changes => [change, ...changes]);
    setSelectedMessage(change.message_id);
    setLatestSubmission(change.message_id);
  }

  async function trigger(kind: 'email' | 'cash-check' | 'retry') {
    setSubmitting(true);
    setSubmitError('');
    try {
      if (kind === 'email') {
        const receipt = await post<ChangeReceipt>('mailpit-demo', token, {as_of: date, invoice_number: invoice, scenario});
        followChange({...receipt, extraction: null, job: null, forecast: null, actions: []});
      } else if (kind === 'cash-check') {
        const receipt = await post<{event_id: string; received_at: string}>('workflow/cash-check', token, {});
        followChange({message_id: receipt.event_id, received_at: receipt.received_at, subject: 'Cash check requested',
          from_address: 'Business ledger', body_text: '', source: 'ledger',
          extraction: null, job: {status: 'pending'}, forecast: null, actions: []});
      } else if (current) {
        await post(`workflow/${encodeURIComponent(current.message_id)}/retry`, token, {});
        setLatestSubmission(current.message_id);
      }
    } catch (error) { setSubmitError((error as Error).message); }
    finally { setSubmitting(false); }
  }

  return <div className="workflow-page">
    <div className="workflow-heading">
      <div><h1>Control Center</h1><p>Simulate a change, check the forecast, and review the resulting actions.</p></div>
      <Link className="overview-button" to="/">← Cash overview</Link>
    </div>
    <div className="workflow-grid">
      <section className="panel workflow-add" id="add-issue">
        <div className="section-head"><h2>Add a change</h2><a href="http://localhost:8025" target="_blank" rel="noreferrer">Mailpit ↗</a></div>
        <form onSubmit={event => { event.preventDefault(); void trigger('email'); }}>
          <label>Open invoice <select required value={invoice} onChange={event => setInvoice(event.target.value)}>
            <option value="">Choose an invoice</option>
            {invoices.map(row => <option key={String(row.id)} value={String(row.invoice_number)}>
              {String(row.invoice_number)} · {String(row.customer_name || 'Customer')}
            </option>)}
          </select></label>
          <label>Incoming email <select value={scenario} onChange={event => setScenario(event.target.value)}>
            <option value="dispute">Customer disputes the invoice</option>
            <option value="delay">Customer delays payment</option>
            <option value="promise">Customer promises payment</option>
            <option value="extension">Customer asks for more time</option>
            <option value="remittance">Customer says payment was sent</option>
            <option value="partial_dispute">Customer disputes part of the invoice</option>
          </select></label>
          <button className="workflow-primary" disabled={submitting || !invoice || !canTrigger}>Send test email</button>
        </form>
        <div className="workflow-alternatives">
          <button type="button" className="workflow-secondary" disabled={submitting || !canTrigger} onClick={() => void trigger('cash-check')}>Run cash check</button>
          <button type="button" className="workflow-secondary" aria-expanded={showBank}
            onClick={() => setShowBank(open => !open)}>{showBank ? 'Hide bank upload' : 'Upload bank statement'}</button>
        </div>
        {!canTrigger && <p>Choose today’s business date to start a new run.</p>}
        {submittedChange && <p role="status">{submittedChange.subject} · {eventStatus(submittedChange)}
          {otherRunActive && submittedChange.job?.status === 'pending' && '. The current investigation will finish first.'}
          {current?.message_id === submittedChange.message_id && <> · <a href="#investigate">View change ↓</a></>}</p>}
        {submitError && <p role="alert">{submitError}</p>}
      </section>
      <section className="panel workflow-inbox">
        <div className="section-head"><h2>Recent changes</h2><span className="workflow-kicker">Live updates</span></div>
        {pollError && <p role="alert">{pollError}</p>}
        {loading && <p>Checking for changes…</p>}
        {!loading && !pollError && !recentChanges.length && <p>Send a test email or run a cash check to see the first investigation here.</p>}
        {recentChanges.length > 0 && <ul className="workflow-event-list">
          {recentChanges.map(message => <li key={message.message_id}>
            <button type="button" aria-pressed={message.message_id === current?.message_id}
              onClick={() => setSelectedMessage(message.message_id)}>
              <span><strong>{message.subject || '(No subject)'}</strong>
                <small>{message.source === 'ledger' ? 'Ledger' : 'Mailpit'} · {new Date(message.received_at).toLocaleString()}</small>
                {issueType(message.extraction) && <small>Classified as <b>{issueType(message.extraction)}</b></small>}</span>
              <span className="workflow-event-status">{eventStatus(message)}</span>
            </button>
          </li>)}
        </ul>}
      </section>
    </div>
    {showBank && <BankStatementForm date={date} token={token} onPosted={() => setSelectedMessage('')}/>}
    {current ? <EmailTimeline key={current.message_id} message={current} date={date} token={token} onRetry={() => trigger('retry')}/>
      : <section className="panel workflow-empty" id="investigate"><h2>Investigation</h2>
        <p>When the worker picks up a change, this is where you’ll see the evidence, risk, and any approval needed.</p></section>}
  </div>;
}
