import {useEffect, useRef, useState} from 'react';

export type Ev = {id: number; ts: string; step: string; details: Record<string, any>};
export type Mission = Record<string, any>;

export const tokenKey = 'dashboard-token';
export const getToken = () => sessionStorage.getItem(tokenKey) || '';

export async function api<T = any>(path: string, opts: {method?: string; body?: unknown} = {}): Promise<T> {
  const r = await fetch(`/api/mission/${path}`, {
    method: opts.method || 'GET',
    headers: {Authorization: `Bearer ${getToken()}`, 'Content-Type': 'application/json'},
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new Error(r.status === 401 ? 'Access key missing or invalid' : (typeof d.detail === 'string' ? d.detail : `Request failed (${r.status})`));
  }
  return r.json();
}

/** Poll a JSON endpoint. */
export function usePoll<T>(path: string | null, ms: number, deps: unknown[] = [], stopWhen?: (value: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!path) { setData(null); return; }
    let alive = true;
    let finished = false;
    let t: number;
    const tick = () => api<T>(path).then(d => { if (alive) { setData(d); setError(''); finished = !!stopWhen?.(d); } })
      .catch(e => { if (alive) setError(e.message); })
      .finally(() => { if (alive && !finished) t = window.setTimeout(tick, ms); });
    tick();
    return () => { alive = false; clearTimeout(t); };
  }, [path, ms, stopWhen, ...deps]);
  return {data, error};
}

/** Live event stream for one run (polls /events with after_id; append-only). */
export function useRunEvents(runId: string | null, ms = 450) {
  const [events, setEvents] = useState<Ev[]>([]);
  const [error, setError] = useState('');
  const last = useRef(0);
  useEffect(() => {
    setEvents([]); setError(''); last.current = 0;
    if (!runId) return;
    let alive = true;
    let t: number;
    const tick = () => api<{items: Ev[]}>(`events?run_id=${encodeURIComponent(runId)}&after_id=${last.current}`)
      .then(d => {
        if (!alive) return;
        setError('');
        if (!d.items.length) return;
        last.current = d.items[d.items.length - 1].id;
        setEvents(prev => [...prev, ...d.items]);
      }).catch(e => { if (alive) setError(e.message); }).finally(() => { if (alive) t = window.setTimeout(tick, ms); });
    tick();
    return () => { alive = false; clearTimeout(t); };
  }, [runId, ms]);
  return {events, error};
}

export const money = (v: unknown, compact = false) => typeof v === 'number'
  ? new Intl.NumberFormat('en-CA', {style: 'currency', currency: 'CAD', maximumFractionDigits: 0,
      notation: compact ? 'compact' : 'standard'}).format(v) : '—';
export const pct = (v: unknown, d = 1) => typeof v === 'number' ? `${(v * 100).toFixed(d)}%` : '—';
export const time = (ts?: string) => ts ? new Date(ts).toLocaleTimeString('en-CA', {hour12: false}) : '';
export const shortDate = (s?: string) => s ? new Date(s + 'T12:00:00').toLocaleDateString('en-CA', {month: 'short', day: 'numeric'}) : '';

export const TOOL_LABEL: Record<string, string> = {
  list_cash_options: 'Survey cash options', inspect_gap: 'Inspect the cash gap', inspect_record: 'Read a record',
  inspect_review_email: 'Read an unresolved email', inspect_cash_drivers: 'Analyse cash drivers',
  test_fixes: 'Simulate a fix', test_plans: 'Compare plans side by side', test_invoice_payment: 'Stress-test a payment date', test_cash_flow_idea: 'Test a cash idea',
  test_supplier_split: 'Test a supplier instalment', recommend_tested_plan: 'Recommend the plan',
  report_unresolved: 'Report what can’t be fixed',
};

export function parseJSON(s: unknown): any {
  if (typeof s !== 'string') return s;
  try { return JSON.parse(s); } catch { return null; }
}

/** What the run is doing right now, from its latest events. */
export function phaseOf(events: Ev[], status?: string): {key: string; label: string} {
  const last = [...events].reverse().find(e => !['llm.call', 'guardrail.decision', 'mission.cleanup'].includes(e.step));
  const s = last?.step || '';
  if (status === 'killed' || s === 'mission.killed') return {key: 'killed', label: 'Stopped by kill switch'};
  if (s === 'mission.done') return last?.details.status === 'incomplete' || status === 'incomplete'
    ? {key: 'waiting', label: 'Ended without a plan'} : {key: 'done', label: 'Run complete'};
  if (s === 'mission.failed') return {key: 'failed', label: 'Run failed'};
  if (s === 'agent.waiting') return {key: 'waiting', label: 'Waiting for the model provider'};
  if (s === 'agent.thinking') return {key: 'thinking', label: 'Agent is thinking'};
  if (s === 'agent.tool_call') return {key: 'tool', label: TOOL_LABEL[last?.details.tool] || 'Calling a tool'};
  if (s.startsWith('agent.')) return {key: 'thinking', label: 'Agent is reasoning'};
  if (s === 'mission.simulating') return {key: 'simulating', label: 'Simulating 5,000 futures'};
  if (s.startsWith('email.')) return {key: 'reading', label: 'Reading the inbox'};
  if (s === 'mission.incident') return {key: 'arrival', label: 'New data arriving'};
  if (s.startsWith('mission.')) return {key: 'working', label: 'Working'};
  return {key: 'idle', label: 'Watching'};
}

/** Every fix the agent simulated, rebuilt from the live event stream (fills in while the run is going). */
export function testsFrom(events: Ev[]): any[] {
  const calls = events.filter(e => e.step === 'agent.tool_call' && e.details.tool === 'test_fixes');
  const results = events.filter(e => e.step === 'agent.tool_result' && ['test_fixes', 'test_plans', 'test_free_shortlist'].includes(e.details.tool));
  let fixes = 0;
  return results.flatMap(e => {
    const d = e.details;
    if (d.tool === 'test_plans' || d.tool === 'test_free_shortlist') return d.tests || [];
    const call = calls[fixes++];
    if (d.test) return [d.test.error ? {...d.test, arguments: d.test.arguments ?? call?.details.arguments} : d.test];
    const r = parseJSON(d.output);
    if (r?.error) return [{error: r.error, arguments: call?.details.arguments}];
    if (!r || !('test_id' in r)) return [];
    return [{test_id: r.test_id, free: r.free, needs_approval: r.needs_approval, changes: r.changes,
      actions: (r.actions || []).map((a: any) => a.type), p_before: r.p_shortfall_91d_before, p_after: r.p_shortfall_91d_after,
      gap_after: r.expected_gap_after, days_below_after: r.expected_days_below_after,
      cost: r.comparison_cost ?? r.expected_cost, meets_target: r.meets_target}];
  });
}

/** One simulated change in plain words, naming what it touches. */
export function leverLabel(c: any): string {
  const inv = c.invoice_id != null ? ` · inv #${c.invoice_id}` : c.invoice_ids ? ` · inv #${c.invoice_ids.join(', #')}` : '';
  const bill = c.bill_id != null ? ` · bill #${c.bill_id}` : '';
  switch (c.lever) {
    case 'MoveBillToDueDate': return `Pay on due date, not early${bill}`;
    case 'DeferBill': return `Ask supplier for more time${bill}`;
    case 'SendReminder': return `Payment reminder${inv}`;
    case 'EarlyPaymentDiscount': return `${Math.round((c.pct || 0) * 100)}% early-pay discount${inv}`;
    case 'InvoiceFinance': return `Invoice financing${inv}`;
    case 'Overdraft': return `Overdraft ${c.limit ? money(c.limit) : ''}`.trim();
    default: return String(c.lever || 'Change').replace(/([A-Z])/g, ' $1').trim();
  }
}
/** One short line per kind of change, e.g. "Pay 4 bills on their due date · #258, #264, #261, #274". */
export function planParts(t: any): string[] {
  const acts: any[] = t.actions || [];
  if (acts.length && typeof acts[0] === 'object') return actionParts(acts);
  const changes: any[] = t.changes || [];
  if (!changes.length) return actionParts(acts.map((type: any) => ({type})));
  const groups = new Map<string, {c: any; ids: (string | number)[]}>();
  for (const c of changes) {
    const key = c.lever === 'EarlyPaymentDiscount' ? `${c.lever}:${c.pct}` : c.lever === 'Overdraft' ? `${c.lever}:${c.limit}` : c.lever;
    const g = groups.get(key) || {c, ids: []};
    const ids = c.bill_id != null ? [c.bill_id] : c.invoice_id != null ? [c.invoice_id] : c.invoice_ids || [];
    g.ids.push(...ids); groups.set(key, g);
  }
  const list = (ids: any[]) => ids.length ? ` · #${ids.join(', #')}` : '';
  return [...groups.values()].map(({c, ids}) => {
    const n = ids.length, s = n === 1 ? '' : 's';
    switch (c.lever) {
      case 'MoveBillToDueDate': return `Pay ${n === 1 ? 'bill' : `${n} bills`} on due date, not early${list(ids)}`;
      case 'DeferBill': return `Ask for more time on ${n === 1 ? 'bill' : `${n} bills`}${list(ids)}`;
      case 'SendReminder': return `Payment reminder${s}${list(ids)}`;
      case 'EarlyPaymentDiscount': return `${Math.round((c.pct || 0) * 100)}% early-pay discount${list(ids)}`;
      case 'InvoiceFinance': return `Invoice financing${list(ids)}`;
      case 'Overdraft': return `Overdraft ${c.limit ? money(c.limit) : ''}`.trim();
      default: return leverLabel(c);
    }
  });
}
export const plan = (t: any) => planParts(t).join(' + ');

/** Plan lines from the logged actions (covers supplier extensions, which have no forecast "change"). */
function actionParts(acts: any[]): string[] {
  const groups = new Map<string, {a: any; ids: any[]; dates: string[]}>();
  for (const a of acts) {
    const key = a.type === 'reschedule_bill' ? (a.supplier_must_agree ? 'extend' : 'due')
      : a.type === 'discount_offer' ? `discount:${a.discount_pct}` : a.type === 'overdraft' ? `od:${a.limit}` : String(a.type);
    const g = groups.get(key) || {a, ids: [], dates: []};
    if (a.id != null && a.type !== 'overdraft' && a.type !== 'invoice_finance') g.ids.push(a.id);
    if (a.invoice_ids) g.ids.push(...a.invoice_ids);
    if (a.to) g.dates.push(a.to);
    groups.set(key, g);
  }
  const list = (ids: any[]) => ids.length ? ` · #${ids.join(', #')}` : '';
  const count = (n: number, one: string, many: string) => n === 1 ? one : `${n} ${many}`;
  return [...groups.entries()].map(([key, {a, ids, dates}]) => {
    const n = ids.length || 1;
    if (key === 'due') return `Pay ${count(n, 'bill', 'bills')} on due date, not early${list(ids)}`;
    if (key === 'extend') return `Ask supplier${n > 1 ? 's' : ''} to pay later${list(ids)}${dates.length === 1 ? ` (to ${shortDate(dates[0])})` : ''} · supplier must agree`;
    if (a.type === 'reminder') return `Payment reminder${n > 1 ? 's' : ''}${list(ids)}`;
    if (a.type === 'discount_offer') return `${Math.round((a.discount_pct || 0) * 100)}% early-pay discount${list(ids)}`;
    if (a.type === 'invoice_finance') return `Invoice financing${list(ids)}`;
    if (a.type === 'overdraft') return `Overdraft ${a.limit ? money(a.limit) : ''}`.trim();
    if (a.type === 'split_supplier_payment') return `Split a supplier payment${list(ids)}`;
    return String(a.type || 'Change').replace(/_/g, ' ');
  });
}

/** One plain line describing a tool call, e.g. "invoice #154" or "4 bills to due date + 1 reminder". */
export function callSummary(tool: string, a: any): string {
  if (!a || typeof a !== 'object') return '';
  switch (tool) {
    case 'inspect_record': return `${a.record_type || 'record'} #${a.record_id}`;
    case 'inspect_gap': return a.gap_id ? `gap ${a.gap_id}` : '';
    case 'inspect_review_email': return a.email_id ? `email #${a.email_id}` : '';
    case 'list_cash_options': return [a.area, a.offset ? `from #${a.offset}` : ''].filter(Boolean).join(' · ');
    case 'test_plans': return `${(a.plans || []).length} plans: ` + (a.plans || []).map(argsSummary).join(' | ');
    case 'test_fixes': return argsSummary(a) === '—' ? 'no changes' : argsSummary(a);
    case 'test_invoice_payment': return a.invoice_id ? `invoice #${a.invoice_id}${a.pay_by ? ` by ${shortDate(a.pay_by)}` : ''}` : '';
    case 'recommend_tested_plan': return a.test_id != null ? `test #${a.test_id}` : '';
    default: return '';
  }
}

/** Short plain summary of a refused tool request's arguments. */
export function argsSummary(raw: any): string {
  let a = raw;
  if (typeof a === 'string') { try { a = JSON.parse(a); } catch { return a.length > 60 ? a.slice(0, 60) + '…' : a; } }
  if (!a || typeof a !== 'object') return '—';
  const bits: string[] = [];
  if (a.bill_ids?.length) bits.push(`${a.bill_ids.length} bill${a.bill_ids.length > 1 ? 's' : ''} to due date`);
  if (a.reminders?.length) bits.push(`${a.reminders.length} reminder${a.reminders.length > 1 ? 's' : ''}`);
  if (a.discounts?.length) bits.push(`${a.discounts.length} discount${a.discounts.length > 1 ? 's' : ''}`);
  if (a.finance_invoice_ids?.length) bits.push(`financing ${a.finance_invoice_ids.length} invoice${a.finance_invoice_ids.length > 1 ? 's' : ''}`);
  if (a.supplier_extensions?.length) bits.push(`${a.supplier_extensions.length} supplier extension${a.supplier_extensions.length > 1 ? 's' : ''}`);
  if (a.overdraft_limit != null) bits.push(`overdraft ${money(a.overdraft_limit)}`);
  if (a.plans?.length) bits.push(`${a.plans.length} plans`);
  return bits.join(' + ') || Object.keys(a).slice(0, 3).join(', ') || '—';
}

/** "Flexo press repair $30000.00 due 2026-12-08" → "Flexo press repair $30,000 due Dec 8". */
export const tidy = (s?: string) => String(s || '')
  .replace(/\$(\d+(?:\.\d+)?)/g, (_, n) => money(Number(n)))
  .replace(/\b\d{4}-\d{2}-\d{2}\b/g, m => shortDate(m));
