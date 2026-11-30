import {useEffect, useRef, useState} from 'react';
import type {KeyboardEvent} from 'react';
import {Link, useLocation, useParams, useSearchParams} from 'react-router-dom';
import {Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis} from 'recharts';
import {AnalystCase} from './AnalystCase';
import {get} from './services/api';
import type {AnalystCaseResult, AnalystGap} from './types/api';

type Week = {week: number; start: string; end: string; end_p50: number; p_shortfall?: number};
type RiskWeek = Week & {risk?: number; peakOnly: boolean};
type Day = {day: number; date: string; week: number; p50: number; p_shortfall: number;
  expected_inflow: number; expected_outflow: number; events: string[]};
type Gap = AnalystGap & {causes?: Array<{label?: string; customer?: string; invoice_number?: string; amount: number}>};
type Test = {test_id: number | string; actions: Array<{type: string; target_type: string; target_id?: number}>;
  risk_91d: number; cost?: number | null; recommended: boolean; after_gaps?: AnalystGap[];
  daily_shortfall?: number[]; risk_basis?: string; outcomes?: {label: string; risk: number}[]};
type Investigation = {case_key?: string; event_id?: string; status: string; investigation_status?: string; plan_status?: string;
  summary?: string; plan_risk?: number | null; plan_cost?: number | null; decision?: string;
  trigger_label?: string; evidence_checks?: number; remaining_funding?: number | null;
  as_of?: string; baseline_risk?: number | null;
  funding_deadline?: {date: string} | null;
  actions: {id: number; type: string; status: string; target_id?: number | null; automatic?: boolean;
    old_pay_date?: string; new_pay_date?: string; pay_by?: string}[];
  tests: Test[]};
type PendingChange = {event_id: string; status: string; label: string; last_error?: string | null; phase?: string};
type Overview = {as_of: string; balance: {date: string; balance: number} | null; receivables: number; payables: number;
  pending_change?: PendingChange | null;
  last_intervention?: Investigation | null;
  forecast: {as_of: string; shortfall_probability: number; worst_week?: number; risk_threshold?: number;
    demo_credit_line?: number;
    first_risky_day?: {date: string} | null; weekly_summary: Week[]; daily: Day[]; gaps: Gap[]} | null;
  investigation: Investigation | null};
type MovementFocus = {direction: 'inflows' | 'outflows'; start: string; end: string};

const currency = new Intl.NumberFormat('en-CA', {style: 'currency', currency: 'CAD', maximumFractionDigits: 0});
const preciseMoney = new Intl.NumberFormat('en-CA', {style: 'currency', currency: 'CAD'});
const dateFormat = new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'short', timeZone: 'UTC'});
const weekday = new Intl.DateTimeFormat('en-GB', {weekday: 'short', timeZone: 'UTC'});
const dateLabel = (day: string) => dateFormat.format(new Date(`${day}T00:00:00Z`));
const percent = (value?: number | null) => typeof value === 'number'
  ? value === 0 ? '0%' : `${(value * 100).toFixed(2)}%` : '—';
const money = (value?: number | null) => typeof value === 'number' ? currency.format(value) : '—';
const words = (value: string) => value.replace(/_/g, ' ');
const overlaps = (gap: AnalystGap, start: string, end: string) => gap.start <= end && gap.end >= start;
const riskLevel = (value?: number, limit?: number) => value === undefined ? 'unknown'
  : value <= 0 ? 'clear' : limit !== undefined && value > limit ? 'high' : 'watch';
const axisPercent = new Intl.NumberFormat('en-GB', {style: 'percent', maximumFractionDigits: 2});
const riskDescription = {unknown: 'Risk unavailable', clear: 'No simulated shortfall', watch: 'Shortfall possible', high: 'Above owner’s limit'};

function WeeklyRiskChart({weeks, selected, limit, onSelect}: {
  weeks: RiskWeek[]; selected?: number; limit?: number; onSelect: (week: number) => void;
}) {
  const [hovered, setHovered] = useState<number>();
  const [focused, setFocused] = useState<number>();
  const scroll = useRef<HTMLDivElement>(null);
  const shown = weeks.find(item => item.week === (hovered ?? focused ?? selected)) || weeks[0];
  const maxRisk = Math.max(limit ?? 0, ...weeks.map(item => item.risk ?? 0));
  const scale = [0.05, 0.08, 0.12, 0.2, 0.3, 0.4, 0.6, 0.8, 1].find(value => value >= maxRisk * 1.08) ?? 1;
  const position = (value: number) => `${100 * (value / scale)}%`;

  useEffect(() => {
    const scroller = scroll.current;
    const bar = scroller?.querySelector('[aria-pressed="true"]');
    if (scroller && bar && scroller.scrollWidth > scroller.clientWidth) {
      const bounds = bar.getBoundingClientRect();
      const center = bounds.left + bounds.width / 2;
      scroller.scrollLeft += center - (scroller.getBoundingClientRect().left + scroller.clientWidth / 2);
    }
  }, [selected]);

  function moveFocus(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: weeks.length - 1}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setHovered(undefined);
    scroll.current?.querySelectorAll('button')[Math.max(0, Math.min(next, weeks.length - 1))]?.focus();
  }

  if (!shown) return null;
  const shownLevel = riskLevel(shown.risk, limit);
  return <section className="weekly-risk-chart" aria-labelledby="weekly-risk-heading">
    <div className="weekly-risk-header">
      <div><h3 id="weekly-risk-heading">Weekly shortfall risk</h3>
        <p>Select a bar to explore the seven days below.</p></div>
      <div className="weekly-risk-readout" data-level={shownLevel}>
        <div><strong>{dateLabel(shown.start)} – {dateLabel(shown.end)}</strong>
          <small>{shown.risk === undefined ? 'Risk unavailable' : shown.peakOnly ? 'Highest daily risk' : 'Chance of a shortfall this week'}</small></div>
        <span>{percent(shown.risk)}</span>
      </div>
    </div>
    <div className="weekly-risk-scroll" ref={scroll} onPointerLeave={() => setHovered(undefined)}>
      <div className="weekly-risk-axis" aria-hidden="true">
        <div className="weekly-risk-ticks">
          {[1, 0.75, 0.5, 0.25, 0].map(tick => <span key={tick} style={{bottom: `${tick * 100}%`}}>
            {axisPercent.format(scale * tick)}</span>)}
        </div>
      </div>
      <div className="weekly-risk-plot" role="group" aria-label="Forecast weeks"
        style={{gridTemplateColumns: `repeat(${weeks.length}, minmax(48px, 1fr))`, minWidth: weeks.length * 48}}>
        <div className="weekly-risk-guides" aria-hidden="true">
          {[1, 0.75, 0.5, 0.25, 0].map(tick => <i key={tick} style={{bottom: `${tick * 100}%`}}/>)}
          {limit !== undefined && <i className="weekly-risk-limit" style={{bottom: position(limit)}}/>}
        </div>
        {weeks.map((item, index) => {
          const level = riskLevel(item.risk, limit);
          const label = `${dateLabel(item.start)} to ${dateLabel(item.end)}, ${item.risk === undefined ? 'risk unavailable'
            : `${percent(item.risk)} ${item.peakOnly ? 'highest daily risk' : 'weekly shortfall risk'}, ${riskDescription[level].toLowerCase()}`}`;
          return <button className="weekly-risk-bar" key={item.week} type="button" data-level={level}
            data-preview={item.week === shown.week} aria-label={label} aria-pressed={item.week === selected}
            aria-controls="weekly-risk-detail" onFocus={() => setFocused(item.week)} onBlur={() => setFocused(undefined)}
            onPointerEnter={event => { if (event.pointerType === 'mouse') setHovered(item.week); }}
            onKeyDown={event => moveFocus(event, index)} onClick={() => onSelect(item.week)}>
            <span className="weekly-risk-track" aria-hidden="true">
              <span className="weekly-risk-fill" style={{height: position(item.risk ?? 0)}}/>
            </span>
            <span className="weekly-risk-date" aria-hidden="true">{dateLabel(item.start)}</span>
          </button>;
        })}
      </div>
    </div>
    <div className="weekly-risk-key">
      {limit !== undefined && <><span data-key="limit">Owner’s limit · {axisPercent.format(limit)}</span>
        <span data-key="high">Above limit</span></>}
      <span data-key="watch">Shortfall possible</span>
      <span data-key="clear">No simulated shortfall</span>
      {weeks.some(item => item.risk === undefined) && <span data-key="unknown">Risk unavailable</span>}
      {weeks.some(item => item.peakOnly) && <small>Weeks without a saved weekly probability show the highest daily risk.</small>}
    </div>
  </section>;
}

const actionLabels: Record<string, string> = {
  reschedule_bill: 'Move a bill payment', split_supplier_payment: 'Split a supplier payment',
  reminder: 'Customer reminder', discount_offer: 'Early-payment discount', overdraft: 'Overdraft',
  invoice_finance: 'Invoice finance', cash_flow_idea: 'Cash-flow idea', invoice_timing: 'Customer payment timing',
};

function actionStatus(status: string) {
  return ({
    awaiting_approval: 'Needs approval', approved: 'Approved · awaiting execution',
    done: 'Applied', captured_mailpit: 'Captured in Mailpit', sent: 'Submitted',
    sending: 'Submission in progress', rejected: 'Declined',
  } as Record<string, string>)[status] || words(status);
}

function nextDecision(forecast: Overview['forecast'], investigation: Investigation | null, pending?: PendingChange | null) {
  if (pending) {
    const needsRetry = pending.status === 'failed' || (pending.status === 'pending' && pending.last_error);
    return {title: needsRetry ? 'Investigation needs a retry' : 'Cash forecast is updating',
      detail: `${pending.label}. ${needsRetry ? 'Open Control Center to retry.' : 'The saved forecast is shown below while this change is checked.'}`,
      label: needsRetry ? 'Check the investigation' : 'Follow this change', link: 'workflow'};
  }
  const actions = investigation?.actions.filter(action => !action.automatic) || [];
  const approval = actions.filter(action => action.status === 'awaiting_approval');
  if (approval.length) {
    const billMoves = approval.every(action => action.type === 'reschedule_bill');
    return {title: billMoves ? `Review ${approval.length === 1 ? 'one proposed bill change' : `${approval.length} proposed bill changes`}`
      : `Review the plan for ${approval.length} ${approval.length === 1 ? 'action' : 'actions'}`,
      detail: 'Read the terms and decide whether to approve the plan.', label: 'Review and approve plan', link: 'case'};
  }
  if (actions.some(action => action.status === 'approved' && ['reschedule_bill', 'split_supplier_payment'].includes(action.type))) {
    return {title: 'Apply approved bill changes', detail: 'Preview each change against the current forecast before applying it.',
      label: 'Apply approved actions', link: 'case'};
  }
  if (actions.some(action => action.status === 'approved' && ['overdraft', 'invoice_finance'].includes(action.type))) {
    return {title: 'Confirm lender terms', detail: 'The owner has approved the plan. The lender still needs to confirm funding.',
      label: 'View funding terms', link: 'case'};
  }
  if (actions.some(action => ['approved', 'sending'].includes(action.status))) {
    return {title: 'Approved actions are in progress', detail: 'Check execution status for each action.',
      label: 'View action status', link: 'case'};
  }
  if (investigation?.actions.some(action => action.automatic && action.status === 'captured_mailpit')) {
    return {title: 'Watching for a reply', detail: 'Payment reminders were captured in Mailpit. New payment evidence will refresh the forecast.',
      label: 'View investigation', link: 'case'};
  }
  if (investigation?.plan_status === 'unresolved') {
    const timing = investigation.funding_deadline?.date;
    const amount = investigation.remaining_funding;
    return {title: 'Funding gap remains', detail: typeof amount === 'number'
      ? `Estimated additional funding needed ${money(amount)}${timing ? ` by ${dateLabel(timing)}` : ''}.`
      : 'The tested options leave a gap. Review the remaining exposure.', label: 'Review the funding gap', link: 'case'};
  }
  if (investigation?.investigation_status) {
    return {title: 'Investigation needs attention', detail: 'Review the saved result or retry from Control Center.',
      label: 'Check the investigation', link: 'workflow'};
  }
  if (!forecast) return {title: 'Run a cash check', detail: 'A forecast is needed to assess the risk and suggest a next step.',
    label: 'Open Control Center', link: 'workflow'};
  if (forecast.risk_threshold !== undefined && forecast.shortfall_probability > forecast.risk_threshold) {
    return {title: 'Keep this cash risk under review', detail: 'The saved forecast remains above your risk limit.',
      label: 'See the latest investigation', link: investigation?.case_key ? 'case' : 'workflow'};
  }
  return {title: 'No approval needed', detail: 'The agent is monitoring for changes to invoices, bills and receipts.',
    label: null, link: null};
}

function AgentWork({investigation, pending, prior, latestRisk}: {investigation: Investigation | null;
  pending?: PendingChange | null; prior: boolean; latestRisk?: number}) {
  const applied = investigation?.actions.filter(action => action.status === 'done'
    && ['reschedule_bill', 'split_supplier_payment'].includes(action.type)).length || 0;
  const captured = investigation?.actions.filter(action => action.status === 'captured_mailpit').length || 0;
  const phaseLabel = ({
    forecasting: 'Running the cash forecast', checking_evidence: 'Checking invoices, bills and payment evidence',
    comparing_fixes: 'Simulating fixes against the same cash paths', saving_decision: 'Saving the recommendation',
  } as Record<string, string>)[pending?.phase || ''];
  const steps = pending ? [
    ['Change received', pending.label, true],
    ['Check cash risk', pending.status === 'processing' ? phaseLabel || 'Investigation in progress'
      : pending.last_error ? 'Waiting for a retry' : 'Waiting for the analyst', pending.status === 'processing'],
    ['Recommend an action', 'Waiting for the investigation', false],
  ] : [
    [investigation ? 'Evidence checked' : 'Check the evidence', investigation?.trigger_label || (investigation?.evidence_checks
      ? `${investigation.evidence_checks} evidence checks recorded` : investigation ? 'Saved forecast reviewed' : 'Waiting for the first check'),
      Boolean(investigation)],
    [investigation?.tests.length ? 'Fixes compared' : 'Compare fixes', investigation?.tests.length ? `${investigation.tests.length} options simulated`
      : investigation?.status === 'monitor' ? 'Forecast is within the risk limit' : 'No saved fix tests', Boolean(investigation?.tests.length)],
    [investigation ? 'Outcome recorded' : 'Report the outcome', investigation?.actions.some(action => action.status === 'awaiting_approval') ? 'Plan ready for your decision'
      : investigation?.plan_status === 'unresolved' ? 'Funding gap remains'
      : applied ? `${applied} ${applied === 1 ? 'bill change' : 'bill changes'} applied`
      : captured ? `${captured} ${captured === 1 ? 'message' : 'messages'} captured in Mailpit`
      : investigation?.actions.length ? 'Action statuses recorded'
      : investigation?.status === 'monitor' ? 'Monitoring' : 'Waiting for a result',
      Boolean(investigation?.actions.length || investigation?.plan_status === 'unresolved' || investigation?.status === 'monitor')],
  ];
  return <section className="overview-agent-card">
    <div className="overview-section-head"><h2>Agent activity</h2>
      <Link to="/mission" className="overview-text-link">Open live simulator ↗</Link></div>
    <ol className="overview-agent-steps">{steps.map(([title, detail, reached]) => <li key={String(title)} data-reached={Boolean(reached)}>
      <span className="overview-agent-dot" aria-hidden="true"/><div><strong>{title}</strong><small>{detail}</small></div>
    </li>)}</ol>
    {prior && !pending && typeof investigation?.baseline_risk === 'number' && typeof latestRisk === 'number' &&
      <p className="overview-agent-result">Risk when the plan was tested {percent(investigation.baseline_risk)}
        {' · '}Latest forecast {percent(latestRisk)}</p>}
    {!!investigation?.tests.length && <a className="overview-text-link" href="#agent-activity">See tested fixes and action results ↓</a>}
  </section>;
}

function MoneyMovements({focus, days, close}: {focus: MovementFocus; days: Day[]; close: () => void}) {
  const relevant = days.filter(day => day.date >= focus.start && day.date <= focus.end);
  const total = relevant.reduce((sum, day) => sum + (focus.direction === 'inflows' ? day.expected_inflow : day.expected_outflow), 0);
  return <section className="overview-panel panel overview-movements" id="cash-movements">
    <div className="overview-section-head">
      <div><h2>Expected {focus.direction}</h2><p>{dateLabel(focus.start)}{focus.end !== focus.start ? ` – ${dateLabel(focus.end)}` : ''} · {money(total)} total</p></div>
      <button type="button" className="overview-button" onClick={close}>Close breakdown</button>
    </div>
    <div className="table-wrap"><table><thead><tr><th>Date</th><th>Cash in</th><th>Cash out</th><th>Scheduled activity</th></tr></thead>
      <tbody>{relevant.map(day => <tr key={day.date}>
        <td>{dateLabel(day.date)}</td>
        <td className={focus.direction === 'inflows' ? 'movement-selected' : undefined}>{money(day.expected_inflow)}</td>
        <td className={focus.direction === 'outflows' ? 'movement-selected' : undefined}>{money(day.expected_outflow)}</td>
        <td>{day.events?.length ? day.events.join(' · ') : '—'}</td>
      </tr>)}</tbody></table></div>
    <p className="muted">Amounts are forecast averages. Scheduled activity shows the records known on the forecast date.</p>
    <Link className="overview-button" to="/accounting?view=transactions">Open recorded transactions →</Link>
  </section>;
}

function Fixes({tests, day, start, end, asOf}: {tests: Test[]; day?: Day; start: string; end: string; asOf?: string}) {
  if (!tests.length) return <p className="muted">This forecast has no saved fix comparisons.</p>;
  return <details className="overview-fixes" id="tested-fixes">
    <summary>Tested fixes <span>{tests.length}</span></summary>
    <p className="muted">Each comparison uses the same simulated cash paths. Choose a day to show any saved daily results.</p>
    <div className="table-wrap">
      <table>
        <thead><tr><th>Tested action</th><th>91-day risk</th><th>{day ? dateLabel(day.date) : 'Selected week'}</th><th>Modeled cost</th></tr></thead>
        <tbody>{tests.map(test => {
          const offset = day && asOf ? (Date.parse(day.date) - Date.parse(asOf)) / 86400000 - 1 : undefined;
          const dayRisk = typeof offset === 'number' ? test.daily_shortfall?.[offset] : undefined;
          const gap = test.after_gaps?.some(item => overlaps(item, start, end));
          const selectedResult = typeof dayRisk === 'number' ? percent(dayRisk)
            : test.after_gaps ? gap ? 'Flagged gap remains' : 'No flagged gap' : '—';
          return <tr key={test.test_id}>
            <td>{test.actions.map(action => `${actionLabels[action.type] || words(action.type)}${action.target_id ? ` (${action.target_id})` : ''}`).join(' + ') || 'Scenario comparison'}
              {test.recommended && <span className="overview-pill">Recommended</span>}
              {test.risk_basis && <small className="overview-test-note">{test.risk_basis}</small>}
              {test.outcomes?.map(outcome => <small className="overview-test-note" key={outcome.label}>{outcome.label} · {percent(outcome.risk)}</small>)}
            </td>
            <td>{percent(test.risk_91d)}</td><td>{selectedResult}</td>
            <td>{typeof test.cost === 'number' ? preciseMoney.format(test.cost) : '—'}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  </details>;
}

export function CashOverview({date, token}: {date: string; token: string}) {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState('');
  const [search, setSearch] = useSearchParams();
  const [movements, setMovements] = useState<MovementFocus | null>(null);
  const location = useLocation();
  const ready = Boolean(data);

  useEffect(() => {
    if (ready && location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, [ready, location.hash]);

  useEffect(() => {
    if (movements) document.getElementById('cash-movements')?.scrollIntoView({behavior: 'smooth'});
  }, [movements]);

  useEffect(() => {
    let active = true;
    let pending = false;
    setData(null);
    setError('');
    setMovements(null);
    async function refresh() {
      if (pending) return;
      pending = true;
      try {
        const value = await get<Overview>('cash-overview', token, {as_of: date});
        if (active) { setData(value); setError(''); }
      } catch (err) { if (active) setError((err as Error).message); }
      finally { pending = false; }
    }
    void refresh();
    const timer = window.setInterval(refresh, 10000);
    return () => { active = false; window.clearInterval(timer); };
  }, [date, token]);

  function choose(week: number, day?: string) {
    const params = new URLSearchParams(search);
    params.set('week', String(week));
    if (day) params.set('day', day);
    else params.delete('day');
    setSearch(params, {replace: true});
  }

  if (!data) return <section className="panel"><h1>Cash overview</h1>
    {error ? <p role="alert">{error}</p> : <p>Loading saved cash data…</p>}</section>;

  const {forecast, investigation, pending_change: pendingChange, last_intervention: lastIntervention} = data;
  const followUpPlan = ['bill-action:', 'demo-overdraft:'].some(prefix => investigation?.event_id?.startsWith(prefix))
    && lastIntervention?.decision === 'approved'
    && lastIntervention.actions.some(action => ['approved', 'sending'].includes(action.status)) ? lastIntervention : null;
  const ownerCase = followUpPlan || investigation;
  const earlier = Boolean(followUpPlan || (lastIntervention?.tests.length && !investigation?.tests.length));
  const activityCase = earlier ? lastIntervention! : investigation;
  const daily = forecast?.daily || [];
  const weeks = (forecast?.weekly_summary || []).map(week => {
    const probabilities = daily.filter(day => day.week === week.week).map(day => day.p_shortfall);
    return {...week, risk: week.p_shortfall ?? (probabilities.length ? Math.max(...probabilities) : undefined),
      peakOnly: week.p_shortfall === undefined && probabilities.length > 0};
  });
  const week = weeks.find(item => item.week === Number(search.get('week')))
    || weeks.find(item => item.week === forecast?.worst_week) || weeks[0];
  const days = daily.filter(day => day.week === week?.week);
  const selectedDay = days.find(day => day.date === search.get('day'));
  const start = selectedDay?.date || week?.start || date;
  const end = selectedDay?.date || week?.end || date;
  const gaps = (forecast?.gaps || []).filter(gap => overlaps(gap, start, end));
  const approval = ownerCase?.actions.filter(action => action.status === 'awaiting_approval').length || 0;
  const backTo = `${location.pathname}${location.search}#agent-activity`;
  const answerBackTo = `${location.pathname}${location.search}#owner-decision`;
  const caseLink = investigation?.case_key ? `/investigations/${encodeURIComponent(investigation.case_key)}` : undefined;
  const ownerCaseLink = ownerCase?.case_key ? `/investigations/${encodeURIComponent(ownerCase.case_key)}` : undefined;
  const activityLink = activityCase?.case_key ? `/investigations/${encodeURIComponent(activityCase.case_key)}` : undefined;
  const scope = selectedDay ? dateLabel(selectedDay.date) : week ? `${dateLabel(week.start)} – ${dateLabel(week.end)}` : 'Selected date';
  const scopeRisk = selectedDay?.p_shortfall ?? week?.risk;
  const decision = nextDecision(forecast, ownerCase, pendingChange);
  const firstRisk = daily.find(day => day.date === forecast?.first_risky_day?.date);
  const focusDay = firstRisk || daily.reduce<Day | undefined>((best, day) =>
    !best || day.p_shortfall > best.p_shortfall ? day : best, undefined);
  const hasDailyRisk = Boolean(focusDay && focusDay.p_shortfall > 0);
  const nextDays = daily.filter(day => day.date > date).slice(0, 7);
  const comingIn = nextDays.reduce((sum, day) => sum + day.expected_inflow, 0);
  const goingOut = nextDays.reduce((sum, day) => sum + day.expected_outflow, 0);
  const forecastRisk = forecast?.shortfall_probability;
  const limit = forecast?.risk_threshold;
  const showPlan = !pendingChange && (approval > 0 || ownerCase?.actions.some(action => action.status === 'approved'));
  const linkToCase = decision.link === 'case' && ownerCaseLink;
  const decisionHref = linkToCase || (pendingChange
    ? `/workflow?event=${encodeURIComponent(pendingChange.event_id)}` : '/workflow');

  function showMovements(direction: MovementFocus['direction'], period: Day[]) {
    if (period.length) setMovements({direction, start: period[0].date, end: period[period.length - 1].date});
  }

  return <div className="cash-overview">
    <div className="overview-heading">
      <div><h1>Cash overview</h1><p>Cash available today, the dates to watch, and your next decision.</p></div>
    </div>
    {error && <p role="alert">{error}</p>}
    <div className="overview-balances">
      <section><h2>Bank balance</h2><strong>{money(data.balance?.balance)}</strong>
        <small>{data.balance ? `Recorded ${dateLabel(data.balance.date)} · CAD` : 'Waiting for a bank balance'}</small></section>
      <section><h2>Unpaid customer invoices</h2><strong>{money(data.receivables)}</strong><small>Still to collect · CAD</small></section>
      <section><h2>Unpaid supplier bills</h2><strong>{money(data.payables)}</strong><small>Still to pay · CAD</small></section>
    </div>
    <div className="overview-focus">
      <section className="overview-owner-card" id="owner-decision">
        <div className="overview-section-head">
          <h2>Next decision</h2>
          {forecast && <div className="overview-risk-summary" data-level={riskLevel(forecastRisk, limit)}>
            <small>91-day shortfall risk</small><strong>{percent(forecastRisk)}</strong>
            {typeof limit === 'number' && <span>Your limit {percent(limit)}</span>}
            {!!forecast.demo_credit_line && <span>Demo credit {preciseMoney.format(forecast.demo_credit_line)}</span>}
          </div>}
        </div>
        <h3>{decision.title}</h3>
        <p>{decision.detail}</p>
        {showPlan && typeof ownerCase?.plan_risk === 'number' &&
          <p className="owner-modeled-impact">{followUpPlan ? 'Approved plan’s simulated risk' : `Simulated risk ${percent(forecastRisk)} →`}
            {' '}{percent(ownerCase.plan_risk)}
            {typeof ownerCase.plan_cost === 'number' && ` · ${preciseMoney.format(ownerCase.plan_cost)} modeled cost`}</p>}
        {showPlan && <ul className="owner-quick-actions">{ownerCase?.actions.filter(action => action.status !== 'done' && action.old_pay_date && action.new_pay_date)
          .map(action => <li key={action.id}>Bill {action.target_id} · {dateLabel(action.old_pay_date!)} → {dateLabel(action.new_pay_date!)}</li>)}</ul>}
        {decision.label && <Link className="overview-button overview-primary" to={decisionHref}
          state={linkToCase ? {returnTo: answerBackTo, asOf: date} : undefined}>{decision.label} →</Link>}
        {forecast && <div className="overview-risk-date">
          <div><strong>{hasDailyRisk && focusDay
            ? `${firstRisk ? 'First day above your limit' : 'Highest-risk day'} · ${dateLabel(focusDay.date)}`
            : 'No daily shortfall in the saved forecast'}</strong>
            {focusDay && hasDailyRisk && <small>{percent(focusDay.p_shortfall)} chance that day
              {focusDay.events?.[0] ? ` · ${focusDay.events[0]}` : ''}</small>}
          </div>
          {hasDailyRisk && focusDay && <button className="overview-button" type="button" onClick={() => {
            choose(focusDay.week, focusDay.date);
            document.getElementById('risk-calendar')?.scrollIntoView({behavior: 'smooth'});
          }}>See this day ↓</button>}
        </div>}
      </section>
      <AgentWork investigation={activityCase} pending={pendingChange} prior={earlier} latestRisk={forecastRisk}/>
    </div>
    {nextDays.length > 0 && <section className="overview-next-week" aria-label="Cash in and out over the next seven days">
      <div><h2>{nextDays.length === 7 ? 'Next 7 days' : 'Upcoming cash movements'}</h2>
        <p>{dateLabel(nextDays[0].date)} – {dateLabel(nextDays[nextDays.length - 1].date)} · Forecast averages</p></div>
      <button type="button" onClick={() => showMovements('inflows', nextDays)}><span>Expected cash in</span>
        <strong>{money(comingIn)}</strong><small>View inflows →</small></button>
      <button type="button" onClick={() => showMovements('outflows', nextDays)}><span>Expected cash out</span>
        <strong>{money(goingOut)}</strong><small>View outflows →</small></button>
    </section>}
    {movements && <MoneyMovements focus={movements} days={daily} close={() => setMovements(null)}/>}

    {!forecast ? <section className="panel overview-panel"><h2>Cash flow forecast</h2>
      <p>A cash check will build the weekly risk chart for {dateLabel(date)}.</p></section> : <>
      <section className="panel overview-panel" id="risk-calendar">
        <div className="overview-section-head">
          <div><h2>Cash flow forecast</h2><p>Forecast as of {dateLabel(forecast.as_of)} · Next 91 days</p></div>
          {pendingChange && <small>Saved forecast · update pending</small>}
        </div>
        <WeeklyRiskChart weeks={weeks} selected={week?.week} limit={limit} onSelect={choose}/>
        <div className="overview-risk-detail" id="weekly-risk-detail">
          <div className="overview-section-head">
            <div><h3>{selectedDay ? `Daily risk · ${scope}` : `Daily forecast · ${scope}`}</h3>
              <p>Select a day to see its cash movements and related fixes.</p></div>
            {selectedDay && week && <button className="overview-button" type="button" onClick={() => choose(week.week)}>View whole week</button>}
          </div>
          {days.length ? <div className="overview-day-grid">
            {days.map(day => <button key={day.date} type="button" data-level={riskLevel(day.p_shortfall, forecast.risk_threshold)}
              aria-pressed={day.date === selectedDay?.date} onClick={() => choose(day.week, day.date)}>
              <small>{weekday.format(new Date(`${day.date}T00:00:00Z`))} {dateLabel(day.date)}</small>
              <strong>{percent(day.p_shortfall)}</strong><span>{money(day.p50)} median</span>
            </button>)}
          </div> : <p className="muted">Daily results are unavailable in this saved forecast.</p>}
          {selectedDay && <div className="overview-day-movements">
            <div className="overview-movement-links">
              <button type="button" className="overview-button" onClick={() => showMovements('inflows', [selectedDay])}>
                Expected in {money(selectedDay.expected_inflow)} →</button>
              <button type="button" className="overview-button" onClick={() => showMovements('outflows', [selectedDay])}>
                Expected out {money(selectedDay.expected_outflow)} →</button>
            </div>
            {!!selectedDay.events?.length && <ul>{selectedDay.events.map((event, index) => <li key={index}>{event}</li>)}</ul>}
          </div>}
          <a className="overview-button" href="#agent-activity">See tested fixes for {selectedDay ? 'this day' : 'this week'} ↓</a>
        </div>
        <h3>Projected closing cash by week</h3>
        <div className="overview-chart">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={weeks} margin={{right: 12, top: 8, left: 8}}>
              <CartesianGrid strokeDasharray="3 3" stroke="#eadace" vertical={false}/>
              <XAxis dataKey="end" tickFormatter={dateLabel} tick={{fontSize: 11}} minTickGap={16}/>
              <YAxis tickFormatter={value => `$${Math.round(value / 1000)}k`} tick={{fontSize: 11}} width={56}/>
              <Tooltip labelFormatter={dateLabel} formatter={value => [money(Number(value)), 'Median closing cash']}/>
              {week && <ReferenceLine x={week.end} stroke="#a3755e" strokeDasharray="3 3"/>}
              <ReferenceLine y={0} stroke="#b15a42"/>
              <Area type="monotone" dataKey="end_p50" stroke="#8b573f" strokeWidth={2.5} fill="#eedacb" fillOpacity={0.75}/>
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </section>

      <section className="panel overview-panel" id="agent-activity">
        <div className="overview-section-head">
          <div><h2>Tested fixes and actions</h2><p>{scope} · Evidence, tested fixes and decisions</p></div>
          {activityLink && <Link className={`overview-button${approval ? ' overview-primary' : ''}`} to={activityLink}
            state={{returnTo: backTo, asOf: date}}>{earlier ? 'Review last action plan' : pendingChange ? 'View saved investigation' : approval ? 'Review and approve plan' : 'Open investigation'} →</Link>}
        </div>
        {gaps.length ? <ul className="overview-gap-list">
          {gaps.map(gap => <li key={gap.id}>
            <div className="overview-section-head">
              <strong>{dateLabel(gap.start)}{gap.end !== gap.start ? ` – ${dateLabel(gap.end)}` : ''}</strong>
              {caseLink && <Link className="overview-button" to={caseLink}
                state={{returnTo: backTo, asOf: date, focusGap: gap.id}}>Inspect this gap →</Link>}
            </div>
            <p>{gap.description}</p>
            {!!gap.causes?.length && <div className="overview-causes">
              {gap.causes.slice(0, 3).map((cause, index) => <span key={index}>
                {cause.label || cause.invoice_number || cause.customer || 'Cash movement'} · {money(cause.amount)}
              </span>)}
            </div>}
          </li>)}
        </ul> : <p className="muted">{scopeRisk ? `${percent(scopeRisk)} ${!selectedDay && week?.peakOnly ? 'peak daily' : 'modeled'} risk in this view. ` : ''}
          No flagged cash gap on {selectedDay ? 'this day' : 'this week'}.</p>}
        {investigation?.summary && <p role={investigation.investigation_status ? 'status' : undefined}>{investigation.summary}</p>}
        {investigation?.plan_status === 'unresolved' && <p>A funding gap remains. Open the investigation to see the amount and deadline.</p>}
        {earlier && activityCase?.as_of && <p className="muted">Last intervention tested {dateLabel(activityCase.as_of)}.</p>}
        {!!activityCase?.actions.length && <div className="overview-recommendation">
          <div className="overview-section-head">
            <h3>{earlier ? 'Last action plan' : 'Plan for this forecast'}</h3>
            {typeof activityCase.plan_risk === 'number' && <strong>{percent(activityCase.plan_risk)} simulated shortfall risk</strong>}
          </div>
          <ul>{activityCase.actions.map(action => <li key={action.id}>
            <span>{actionLabels[action.type] || words(action.type)}
              {action.target_id && ['reschedule_bill', 'split_supplier_payment'].includes(action.type) ? ` · Bill ${action.target_id}` : ''}
            </span><strong>{actionStatus(action.status)}</strong>
          </li>)}</ul>
        </div>}
        <Fixes tests={activityCase?.tests || []} day={selectedDay} start={start} end={end} asOf={activityCase?.as_of}/>
      </section>
    </>}
  </div>;
}

export function CashInvestigation({date, token}: {date: string; token: string}) {
  const {caseKey} = useParams();
  const location = useLocation();
  const navigation = location.state as {returnTo?: string; asOf?: string; focusGap?: string} | null;
  const [data, setData] = useState<AnalystCaseResult | null>(null);
  const [error, setError] = useState('');
  const path = `cash-overview/${encodeURIComponent(caseKey || '')}`;
  const asOf = navigation?.asOf || date;

  async function refresh() {
    const result = await get<AnalystCaseResult>(path, token, {as_of: asOf});
    setData(result);
  }
  useEffect(() => {
    let active = true;
    setData(null);
    setError('');
    get<AnalystCaseResult>(path, token, {as_of: asOf}).then(value => {
      if (active) setData(value);
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, token, asOf]);
  const focusGap = data?.report?.baseline.gaps.find(gap => gap.id === navigation?.focusGap);

  return <div className="cash-overview">
    <div className="overview-investigation-nav">
      <Link className="overview-button" to={navigation?.returnTo || '/'}>← Cash overview</Link>
      <Link className="overview-button" to="/workflow">Open Control Center →</Link>
    </div>
    {focusGap && <div className="panel overview-panel"><h2>Selected cash gap · {dateLabel(focusGap.start)}</h2>
      <p>{focusGap.description}</p></div>}
    {error ? <p role="alert">{error}</p> : data
      ? <AnalystCase data={data} token={token} onChange={refresh} heading="Review investigation"/>
      : <p>Loading this investigation…</p>}
  </div>;
}
