import type {AnalystAction, AnalystCaseResult, Row} from './types/api';
import {useState} from 'react';
import {post} from './services/api';

const currency = new Intl.NumberFormat('en-CA', {style: 'currency', currency: 'CAD'});
const money = (amount: unknown) => typeof amount === 'number' ? currency.format(amount) : '—';
const risk = (value: unknown) => typeof value === 'number' ? `${(value * 100).toFixed(2)}%` : '—';
const text = (value: unknown) => typeof value === 'string' || typeof value === 'number' ? String(value) : '—';
const label = (value: string) => value.replace(/_/g, ' ');
const object = (value: unknown): Row => value && typeof value === 'object' && !Array.isArray(value) ? value as Row : {};

const statuses: Record<string, string> = {
  monitor: 'Monitoring', act: 'Investigation', approved: 'Ready for executor',
  awaiting_approval: 'Awaiting client approval', rejected: 'Rejected by client', done: 'Completed', unresolved: 'Unresolved',
  incomplete: 'Investigation incomplete', provider_error: 'Model unavailable',
};

function ActionTerms({action}: {action: AnalystAction}) {
  const installments = Array.isArray(action.installments) ? action.installments.map(object) : [];
  switch (action.type) {
    case 'reschedule_bill':
      return <>{text(action.old_pay_date)} → {text(action.new_pay_date)}</>;
    case 'split_supplier_payment':
      return <ul>{installments.map((item, index) => <li key={index}>{money(item.amount)} due {text(item.pay_on)}</li>)}</ul>;
    case 'reminder':
      return <>Request payment by {text(action.pay_by)}</>;
    case 'discount_offer':
      return <>Offer {risk(action.discount_pct)} off for payment of {money(action.discounted_amount)} by {text(action.pay_by)}</>;
    case 'overdraft':
      return <>Up to {money(action.limit)} at {risk(action.annual_rate)} annually</>;
    case 'invoice_finance':
      return <>{money(action.advance_amount)} advance on {text(action.advance_on)} at {risk(action.fee_pct_per_30_days)} per 30 days</>;
    default:
      return <>Review the recorded terms</>;
  }
}

function Simulation({tool, result}: {tool: string; result: Row}) {
  const customer = object(result.customer_outcomes);
  const supplier = object(result.supplier_outcomes);
  const idea = object(result.with_idea);
  const prerequisites = Array.isArray(result.prerequisite_tests) ? result.prerequisite_tests.map(object) : [];
  return <>
    <strong>{label(tool)}</strong>
    {typeof result.p_shortfall_91d_after === 'number' && <p>91-day risk {risk(result.p_shortfall_91d_after)}</p>}
    {prerequisites.length > 0 && <details>
      <summary>Free comparisons included in this test</summary>
      <ul>{prerequisites.map(test => <li key={text(test.test_id)}>
        Test {text(test.test_id)} · 91-day risk {risk(test.p_shortfall_91d_after)}
        {Array.isArray(test.actions) && <ul>{test.actions.map(object).map(action =>
          <li key={`${text(action.type)}-${text(action.target_id)}`}>
            {label(text(action.type))} · {label(text(action.target_type))} {text(action.target_id)}
          </li>
        )}</ul>}
      </li>)}</ul>
    </details>}
    {Object.keys(customer).length > 0 && <ul>
      <li>If the customer pays by the deadline {risk(object(customer.pays_by_deadline).p_shortfall_91d_after)}</li>
      <li>If the receipt stays unpaid {risk(object(customer.misses_deadline_and_remains_unpaid).p_shortfall_91d_after)}</li>
    </ul>}
    {tool === 'test_invoice_payment' && <ul>
      <li>Pays by {text(result.deadline)} {risk(object(result.pays_on_deadline).p_shortfall_91d_after)}</li>
      <li>Misses the deadline {risk(object(result.misses_deadline).p_shortfall_91d_after)}</li>
    </ul>}
    {Object.keys(supplier).length > 0 && <p>If the supplier agrees {risk(object(supplier.agrees).p_shortfall_91d_after)}</p>}
    {'agrees_and_customers_pay' in supplier && <p>If the supplier agrees and customers pay {risk(object(supplier.agrees_and_customers_pay).p_shortfall_91d_after)}</p>}
    {Object.keys(idea).length > 0 && <p>With the proposed cash flows {risk(idea.p_shortfall_91d_after)}</p>}
    {typeof result.verification_needed === 'string' && <p>{result.verification_needed}</p>}
  </>;
}

export function AnalystCase({data, token}: {data: AnalystCaseResult; token?: string}) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const {report, plan_state: current} = data;
  if (!report) return <section className="panel analyst-case">
    <h2>Cash-risk investigation</h2><p className="muted">No analyst run has been saved for {data.as_of}.</p>
  </section>;

  const plan = report.recommendation;
  const status = current?.decision === 'rejected' ? 'rejected'
    : current?.actions.length && current.actions.every(action => action.status === 'done') ? 'done'
    : current?.decision === 'approved' ? 'approved' : plan?.status ?? report.investigation_status ?? report.status;
  const simulations = report.trace.flatMap(({tool, result}) => {
    if (tool === 'test_plans' && Array.isArray(result.plans)) {
      return result.plans.map(object).filter(plan => !plan.error).map(plan => ({tool: 'test_fixes', result: plan}));
    }
    return tool.startsWith('test_') && !result.error ? [{tool, result}] : [];
  });
  return <section className="panel analyst-case" aria-labelledby="analyst-title">
    <div className="section-head">
      <div><h2 id="analyst-title">Cash-risk investigation</h2><p className="muted">Business date {report.baseline.as_of}</p></div>
      <span className="badge">{statuses[status] ?? label(status)}</span>
    </div>
    <dl className="analyst-metrics">
      <div><dt>Baseline 91-day risk</dt><dd>{risk(report.baseline.risk_91d)}</dd></div>
      <div><dt>Owner’s risk limit</dt><dd>{risk(report.baseline.action_threshold)}</dd></div>
      {plan?.test && <>
        <div><dt>Risk with tested plan</dt><dd>{risk(plan.test.p_shortfall_91d_after)}</dd></div>
        <div><dt>Modeled plan cost</dt><dd>{money(plan.test.comparison_cost)}</dd></div>
      </>}
    </dl>
    {report.baseline.gaps.length > 0 && <ul className="analyst-gaps">
      {report.baseline.gaps.map(gap => <li key={gap.id}>
        <strong>{gap.start}{gap.start !== gap.end ? ` to ${gap.end}` : ''}</strong> · {gap.description}
      </li>)}
    </ul>}
    {plan && <div className="analyst-section">
      <h3>{plan.status === 'unresolved' ? 'Owner follow-up' : 'Recommended plan'}</h3>
      <p>{plan.rationale}</p>
      {plan.follow_up && <p>{plan.follow_up}</p>}
      {plan.actions.length > 0 && plan.plan_id && <p className="muted analyst-draft">Plan ID {plan.plan_id}</p>}
      {typeof plan.test?.risk_basis === 'string' && <p className="muted">{plan.test.risk_basis}</p>}
      {current?.decided_at && <p className="muted">Client decision recorded {new Date(current.decided_at).toLocaleString()}.</p>}
      {token && plan.plan_id && current && !current.decision && current.terms && <div>
        <p>Review the full plan terms before deciding.</p>
        <details><summary>Full plan terms</summary><pre>{JSON.stringify(current.terms, null, 2)}</pre></details>
        {(['approved', 'rejected'] as const).map(decision => <button key={decision} disabled={busy} onClick={async () => {
          setBusy(true); setError('');
          try { await post(`action-plans/${encodeURIComponent(plan.plan_id!)}/decision`, token, {decision, terms: current.terms}); window.location.reload(); }
          catch (e) { setError((e as Error).message); setBusy(false); }
        }}>{decision === 'approved' ? 'Approve bundle' : 'Reject bundle'}</button>)}
        {error && <p role="alert">{error}</p>}
      </div>}
      {plan.actions.length > 0 && <ul className="analyst-actions">
        {plan.actions.map((action, index) => <li key={`${action.type}-${action.target_id}-${index}`}>
          <div><strong>{label(action.type)}</strong><p className="muted">{label(action.target_type)} {action.target_id ?? ''}</p></div>
          <div>
            <div><ActionTerms action={action}/></div>
            {action.verification_needed && <p className="muted">{action.verification_needed}</p>}
            {typeof action.draft_text === 'string' && <details>
              <summary>Review email draft</summary>
              <p><strong>{text(action.email_subject)}</strong></p>
              <p className="analyst-draft">{action.draft_text}</p>
            </details>}
          </div>
          {current?.actions.find(item => item.type === action.type && item.target_id === action.target_id) && <span>
            {label(current.actions.find(item => item.type === action.type && item.target_id === action.target_id)!.status)}
          </span>}
        </li>)}
      </ul>}
    </div>}
    {report.summary && <p>{report.summary}</p>}
    {!plan && !report.summary && <p className="muted">{report.status === 'monitor' ? 'Risk is below the action threshold, so no solution bundle was created.' : 'This run has not produced a solution bundle.'}</p>}
    {!!plan?.actions.length && current?.decision === 'approved' && <p className="muted">The watcher can send approved invoice reminders and discount offers through Gmail when their checks pass. Other action types are not automatically executed by this email worker. See Outbound emails for results.</p>}
    {plan?.longer_term_drivers && <details className="analyst-section">
      <summary>Longer-term cash drivers</summary>
      <ul>
        {plan.longer_term_drivers.receivable_concentration.map(customer => <li key={customer.customer_id}>
          {customer.customer ?? `Customer ${customer.customer_id}`} accounts for {risk(customer.share_of_open_receivables)}
          {' '}of open receivables, with {money(customer.overdue)} overdue.
          {customer.observed_mean_days_late !== null && customer.paid_history_count > 0 &&
            ` Observed average delay ${Math.round(customer.observed_mean_days_late)} days across ${customer.paid_history_count} payments.`}
        </li>)}
        {Object.entries(plan.longer_term_drivers.scheduled_recurring_costs_91d).map(([category, amount]) => <li key={category}>
          Scheduled {label(category)} over 91 days {money(amount)}
        </li>)}
      </ul>
    </details>}
    {simulations.length > 0 && <details className="analyst-section">
      <summary>Tested options and what-if results</summary>
      <ul className="analyst-simulations">{simulations.map((row, index) => <li key={index}>
        <Simulation tool={row.tool} result={row.result}/>
      </li>)}</ul>
    </details>}
    {report.trace.length > 0 && <details className="analyst-section">
      <summary>Evidence and tool calls</summary>
      {report.trace.map((row, index) => <details className="analyst-trace" key={index}>
        <summary>{label(row.tool)}</summary>
        <pre>{row.arguments}{'\n'}{JSON.stringify(row.result, null, 2)}</pre>
      </details>)}
    </details>}
  </section>;
}
