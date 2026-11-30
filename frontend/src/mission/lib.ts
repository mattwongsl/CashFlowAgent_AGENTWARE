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
export function usePoll<T>(path: string | null, ms: number, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!path) { setData(null); return; }
    let alive = true;
    let t: number;
    const tick = () => api<T>(path).then(d => { if (alive) { setData(d); setError(''); } })
      .catch(e => { if (alive) setError(e.message); })
      .finally(() => { if (alive) t = window.setTimeout(tick, ms); });
    tick();
    return () => { alive = false; clearTimeout(t); };
  }, [path, ms, ...deps]);
  return {data, error};
}

/** Live event stream for one run (polls /events with after_id; append-only). */
export function useRunEvents(runId: string | null, ms = 450) {
  const [events, setEvents] = useState<Ev[]>([]);
  const last = useRef(0);
  useEffect(() => {
    setEvents([]); last.current = 0;
    if (!runId) return;
    let alive = true;
    let t: number;
    const tick = () => api<{items: Ev[]}>(`events?run_id=${encodeURIComponent(runId)}&after_id=${last.current}`)
      .then(d => {
        if (!alive || !d.items.length) return;
        last.current = d.items[d.items.length - 1].id;
        setEvents(prev => [...prev, ...d.items]);
      }).catch(() => {}).finally(() => { if (alive) t = window.setTimeout(tick, ms); });
    tick();
    return () => { alive = false; clearTimeout(t); };
  }, [runId, ms]);
  return events;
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
  const last = [...events].reverse().find(e => !['llm.call', 'guardrail.decision'].includes(e.step));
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
  const results = events.filter(e => e.step === 'agent.tool_result' && ['test_fixes', 'test_plans'].includes(e.details.tool));
  let fixes = 0;
  return results.flatMap(e => {
    const d = e.details;
    if (d.tool === 'test_plans') return d.tests || [];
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
export const plan = (t: any) => (t.changes || []).map(leverLabel).join(' + ') || (t.actions || []).join(' + ');
