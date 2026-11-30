import {AnimatePresence, motion} from 'framer-motion';
import {AlertTriangle, Brain, CheckCircle2, CircleDollarSign, Cpu, FileText, Hand, Mail, OctagonX, PauseCircle,
  Receipt, ShieldCheck, ShieldAlert, Sparkles, Wrench} from 'lucide-react';
import type {Ev} from './lib';
import {callSummary, leverLabel, money, parseJSON, plan, pct, shortDate, tidy, time, TOOL_LABEL} from './lib';

const PHASES: [string, string][] = [
  ['arrival', 'Something happened'], ['reading', 'Reading the inbox'], ['simulation', 'Simulating the future'],
  ['investigation', 'Investigating'], ['decision', 'Decision'], ['guardrails', 'Guardrails'], ['result', 'Result'],
];
function phaseKey(step: string): string | null {
  if (step === 'mission.incident' || step === 'mission.start' || step === 'mission.warning') return 'arrival';
  if (step.startsWith('email.') || step === 'mission.emails_read') return 'reading';
  if (step === 'mission.simulating' || step === 'mission.forecast' || step === 'mission.monitor') return 'simulation';
  if (step.startsWith('agent.') || step === 'mission.incomplete') return 'investigation';
  if (step === 'mission.plan' || step === 'mission.after') return 'decision';
  if (step === 'mission.action') return 'guardrails';
  if (['mission.done', 'mission.killed', 'mission.failed', 'mission.cleanup'].includes(step)) return 'result';
  return null;
}

function Card({e}: {e: Ev}) {
  const d = e.details || {};
  const T = <span className="t">{time(e.ts)}</span>;
  const wrap = (tone: string, icon: JSX.Element, title: React.ReactNode, sub?: React.ReactNode, extra?: React.ReactNode, cls = '') =>
    <div className={`ev ${tone} ${cls}`}><div className="between"><div className="row" style={{gap: 8}}>{icon}<span className="title">{title}</span></div>{T}</div>
      {sub && <div className="sub">{sub}</div>}{extra}</div>;
  const ic = (C: any, color = 'var(--muted)') => <C size={15} color={color} strokeWidth={1.7}/>;
  switch (e.step) {
    case 'mission.start': return wrap('', ic(Sparkles), 'Run started', `Business date ${d.business_date}${d.scenario ? ` · scenario “${d.scenario}”` : d.random_n ? ` · ${d.random_n} random problems` : ' · daily check'}`);
    case 'mission.warning': return wrap('amber', ic(AlertTriangle, 'var(--amber)'), 'Heads-up', d.reason);
    case 'mission.cleanup': return wrap('lime', ic(CheckCircle2, 'var(--lime)'), 'Books restored',
      `Removed this demo’s ${d.removed} injected problem${d.removed === 1 ? '' : 's'}: the shared books are back to normal for everyone.`);
    case 'mission.incident': return wrap('amber', ic(AlertTriangle, 'var(--amber)'), tidy(d.title),
      <span className="faint">Demo injection · arrives as ordinary data, the agent isn’t told</span>,
      <div className="stack" style={{marginTop: 8}}>{(d.arrives_as || []).map((a: any, i: number) =>
        <div key={i} className="row" style={{gap: 8, fontSize: 12.5}}>{a.kind === 'email' ? ic(Mail) : a.kind === 'bill' ? ic(Receipt) : ic(FileText)}
          <span className="muted">{a.kind === 'email' ? `${a.from} — “${a.subject}”` : a.kind === 'bill' ? `${a.description} · ${money(a.amount)} due ${shortDate(a.due)}` : `Order ${a.invoice} · ${money(a.amount)} ships ${shortDate(a.ships)}`}</span></div>)}</div>);
    case 'email.claimed': return wrap('', ic(Mail), 'Picked up an email', <>from <span className="mono">{d.sender_domain}</span> · “{d.subject}”</>);
    case 'email.filtered': return wrap(d.decision === 'extract' ? 'cyan' : '', ic(ShieldCheck), d.decision === 'extract' ? 'Free filter: worth reading' : 'Free filter: noise, skipped', `rule: ${String(d.reason || '').replace(/_/g, ' ')} · no model call needed for this decision`);
    case 'email.extracted': return wrap('cyan', ic(Cpu, 'var(--cyan)'), `Email classified: ${String(d.classification).replace(/_/g, ' ')}`,
      `${d.tokens_in ?? '?'} tokens in · ${d.tokens_out ?? '?'} out`,
      (d.proposals || []).length ? <div className="code">{(d.proposals || []).map((p: any) => `${p.type} ${p.invoice_number || ''} ${p.promised_date || ''} ${p.amount ? '$' + p.amount : ''}\n“${p.evidence}”`).join('\n')}</div> : null);
    case 'email.finished': return wrap((d.signals || []).length ? 'lime' : '', ic(CheckCircle2, (d.signals || []).length ? 'var(--lime)' : 'var(--muted)'),
      (d.signals || []).length ? `Checked against the books: ${(d.signals || []).length} signal(s) saved` : 'Checked: nothing to act on', `status ${d.status}`);
    case 'email.failed': return wrap('ember', ic(AlertTriangle, 'var(--ember)'), 'Email step failed', d.error);
    case 'email.cancelled': return wrap('ember', ic(OctagonX, 'var(--ember)'), 'Model call cancelled by kill switch', d.reason);
    case 'mission.emails_read': return null;
    case 'mission.simulating': return wrap('cyan', ic(Sparkles, 'var(--cyan)'), `Simulating ${Number(d.n_sims).toLocaleString()} possible futures`, `every unpaid invoice gets a pay date drawn from that customer’s real history · ${d.days} days`);
    case 'mission.forecast': return wrap(d.needs_action ? 'ember' : 'lime', ic(CircleDollarSign, d.needs_action ? 'var(--ember)' : 'var(--lime)'),
      <>Risk of running out of cash: <span style={{color: d.needs_action ? 'var(--ember)' : 'var(--lime)'}}>{pct(d.risk_91d)}</span></>,
      d.needs_action ? `above the ${pct(d.threshold, 0)} limit → the agent investigates` : `under the ${pct(d.threshold, 0)} limit`,
      (d.gaps || []).length ? <div className="stack" style={{marginTop: 8}}>{d.gaps.map((g: any) =>
        <div key={g.id} style={{fontSize: 12.5}}><span className="chip ember">{shortDate(g.start)}–{shortDate(g.end)} · {pct(g.p_negative, 0)}</span>
          <div className="muted" style={{marginTop: 5}}>{g.description}</div></div>)}</div> : null);
    case 'mission.monitor': return wrap('lime', ic(ShieldCheck, 'var(--lime)'), 'All good — keep watching', d.reason);
    case 'agent.start': return wrap('', ic(Brain, 'var(--violet)'), `Cash-risk agent engaged`, `${d.provider} · ${d.model} · up to ${d.max_tool_calls} tool calls · ${d.reason}`);
    case 'agent.thinking': return null;
    case 'agent.message': return wrap('', ic(Brain, 'var(--violet)'), `“${d.text}”`, null, null, 'thought');
    case 'agent.tool_call': {
      const a = parseJSON(d.arguments);
      const raw = `${d.tool}(${a ? Object.entries(a).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ') : ''})`;
      return wrap('', ic(Wrench, 'var(--lime)'), TOOL_LABEL[d.tool] || d.tool, a && Object.keys(a).length ? <span title={raw}>{callSummary(d.tool, a) || <span className="mono">{raw.slice(0, 140)}</span>}</span> : null);
    }
    case 'agent.tool_result': {
      if (d.tool === 'test_plans' && (d.tests || []).length) {
        const ok = d.tests.filter((x: any) => !x.error);
        const best = ok.reduce((a: any, b: any) => (a && a.p_after <= b.p_after ? a : b), null);
        return wrap(best?.meets_target ? 'lime' : '', ic(CheckCircle2, best?.meets_target ? 'var(--lime)' : 'var(--muted)'),
          <>Compared {d.tests.length} plans · best risk <span style={{color: best?.meets_target ? 'var(--lime)' : 'var(--text)'}}>{pct(best?.p_after)}</span></>,
          <div className="stack" style={{marginTop: 4}}>{d.tests.map((x: any, i: number) => <div key={i} className="mono" style={{fontSize: 11.5}}>
            {x.error ? `✕ ${x.error}` : `#${x.test_id} ${plan(x)} → ${pct(x.p_after)}${x.free ? ' · free' : ` · ${money(x.cost)}`}`}</div>)}</div>);
      }
      const t = d.test;
      if (t && !t.error)
        return wrap(t.meets_target ? 'lime' : '', ic(CheckCircle2, t.meets_target ? 'var(--lime)' : 'var(--muted)'),
          <>Result: risk {pct(t.p_before)} → <span style={{color: t.meets_target ? 'var(--lime)' : 'var(--text)'}}>{pct(t.p_after)}</span></>,
          `${plan(t)} · ${t.free ? 'free' : `cost ${money(t.cost)}`}${t.needs_approval ? ' · needs owner' : ''}`);
      if (t?.error) return wrap('amber', ic(AlertTriangle, 'var(--amber)'), 'Tool said no', t.error);
      const r = parseJSON(d.output);
      if (r && typeof r === 'object' && 'p_shortfall_91d_after' in r)
        return wrap(r.meets_target ? 'lime' : '', ic(CheckCircle2, r.meets_target ? 'var(--lime)' : 'var(--muted)'),
          <>Result: risk {pct(r.p_shortfall_91d_before)} → <span style={{color: r.meets_target ? 'var(--lime)' : 'var(--text)'}}>{pct(r.p_shortfall_91d_after)}</span></>,
          `${(r.changes || []).map(leverLabel).join(' + ')} · cost ${money(r.expected_cost)}`);
      if (r && r.error) return wrap('amber', ic(AlertTriangle, 'var(--amber)'), 'Tool said no', r.error);
      return null;
    }
    case 'agent.waiting': return wrap('amber', ic(PauseCircle, 'var(--amber)'), 'Waiting', d.reason);
    case 'mission.incomplete': return wrap('amber', ic(AlertTriangle, 'var(--amber)'), 'Investigation ended without a plan', d.summary);
    case 'mission.plan': return d.status === 'unresolved'
      ? wrap('ember', ic(Hand, 'var(--ember)'), 'Nothing available closes the gap — talk to the bank', d.follow_up, <div className="code">{d.rationale}</div>)
      : wrap('lime', ic(Sparkles, 'var(--lime)'), <>Plan chosen: risk {pct(d.risk_before)} → <span style={{color: 'var(--lime)'}}>{pct(d.risk_after)}</span></>,
          `${d.tests_run} plans simulated · expected cost ${money(d.expected_cost)}${d.selection_source && d.selection_source !== 'agent' ? ' · handed off by the simulator (the agent was stopped), using only tested plans' : ''}`,
          <div className="code">{d.rationale}</div>);
    case 'mission.after': return wrap('lime', ic(Sparkles, 'var(--lime)'), `Re-simulated with the plan: ${pct(d.risk_91d)}`, 'same 5,000 futures, only the plan changed (common random numbers)');
    case 'mission.action': return wrap(d.decision === 'automatic' ? 'lime' : 'amber',
      d.decision === 'automatic' ? ic(ShieldCheck, 'var(--lime)') : ic(ShieldAlert, 'var(--amber)'),
      d.label, <>{d.decision === 'automatic' ? 'Automatic' : 'Waits for the owner'} · {d.reason}{d.cost ? ` · ${money(d.cost)}` : ''}</>);
    case 'mission.done': return wrap('lime', ic(CheckCircle2, 'var(--lime)'), `Done in ${d.duration_s}s`,
      `${d.automatic ?? 0} automatic · ${d.needs_owner ?? 0} for the owner · ${d.usage?.llm_calls ?? 0} model turns · ${(d.usage?.credits ?? 0).toFixed(4)} credits`);
    case 'mission.killed': return wrap('ember', ic(OctagonX, 'var(--ember)'), 'Stopped by the kill switch', d.reason);
    case 'mission.failed': return wrap('ember', ic(AlertTriangle, 'var(--ember)'), 'Run failed', d.error);
    default: return null;
  }
}

export function Timeline({events}: {events: Ev[]}) {
  const shown = events.filter(e => phaseKey(e.step));
  if (!shown.length) return <div className="empty">Nothing running. Start a run from the dock below — the agent’s every step will stream here.</div>;
  const groups: Record<string, Ev[]> = {};
  shown.forEach(e => { const k = phaseKey(e.step)!; (groups[k] = groups[k] || []).push(e); });
  return <div className="timeline">
    {PHASES.filter(([k]) => groups[k]).map(([k, label], i) => <div key={k}>
      <div className="phase"><span className="n">{i + 1}</span><h3>{label}</h3></div>
      <AnimatePresence initial={false}>
        {groups[k].map(e => {
          const card = Card({e});
          return card && <motion.div key={e.id} layout initial={{opacity: 0, y: 14, filter: 'blur(6px)'}}
            animate={{opacity: 1, y: 0, filter: 'blur(0px)'}} transition={{duration: .45, ease: [.2, .8, .2, 1]}}>{card}</motion.div>;
        })}
      </AnimatePresence>
    </div>)}
  </div>;
}
