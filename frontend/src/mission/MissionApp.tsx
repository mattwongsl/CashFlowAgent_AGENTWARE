import {createContext, useContext, useEffect, useMemo, useRef, useState} from 'react';
import {Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate} from 'react-router-dom';
import {AnimatePresence, LayoutGroup, motion} from 'framer-motion';
import {Activity, BookOpen, Dices, FlaskConical, Play, RotateCcw, ShieldCheck, Sparkles, Zap} from 'lucide-react';
import './mission.css';
import {api, getToken, money, pct, phaseOf, shortDate, time, tokenKey, tidy, plan, planParts, argsSummary, testsFrom, usePoll, useRunEvents, TOOL_LABEL} from './lib';
import type {Ev, Mission} from './lib';
import {AgentCore, Cursor, Fan, FutureCloud, Num, RiskDial} from './visuals';
import {Timeline} from './Timeline';

type WorkerRun = {message_id: string; subject: string; received_at: string; source?: string;
  extraction?: {status: string; classification?: string; error_code?: string};
  job?: {status: string; last_error?: string}; forecast?: {risk?: number; risk_limit?: number; plan_risk?: number};
  actions?: {automatic?: boolean; status: string}[]};
type Ctx = {state: any; runId: string | null; setRunId: (id: string | null) => void; mission: Mission | null; events: Ev[];
  workerRun?: WorkerRun;
  start: (body: any) => Promise<void>; busy: boolean; err: string; setErr: (s: string) => void};
const C = createContext<Ctx>(null as any);
const useM = () => useContext(C);
const hasReplay = (value: {items: Ev[]}) => value.items.length > 0;

/* ---------------------------------------------------------------- shell */
function keyFromHash() {                                  // #key=... (never sent to the server) for kiosk/demo screens
  const m = window.location.hash.match(/key=([^&]+)/);
  if (m) { sessionStorage.setItem(tokenKey, cleanKey(decodeURIComponent(m[1]))); history.replaceState(null, '', window.location.pathname); }
  return getToken();
}

/** Accept the key however it was copied: `DASHBOARD_API_TOKEN=...`, quoted, or with stray spaces. */
const cleanKey = (raw: string) => raw.trim().replace(/^DASHBOARD_API_TOKEN\s*=\s*/, '').replace(/^["']|["']$/g, '').trim();

export default function MissionApp() {
  const [token, setToken] = useState(keyFromHash);
  const [msg, setMsg] = useState('');
  if (!token) return <div className="mc"><Connect msg={msg} onDone={t => { setMsg(''); setToken(t); }}/></div>;
  return <Shell onBadKey={() => { sessionStorage.removeItem(tokenKey); setMsg('That key was rejected by the API. Copy the value after DASHBOARD_API_TOKEN= in .env.'); setToken(''); }}/>;
}

function Connect({onDone, msg}: {onDone: (t: string) => void; msg?: string}) {
  const [v, setV] = useState('');
  return <div style={{display: 'grid', placeItems: 'center', minHeight: '100vh'}}>
    <motion.form initial={{opacity: 0, y: 20}} animate={{opacity: 1, y: 0}} className="pane glow" style={{width: 380, padding: 28}}
      onSubmit={e => { e.preventDefault(); const k = cleanKey(v); if (!k) return; sessionStorage.setItem(tokenKey, k); onDone(k); }}>
      <div className="eyebrow">Northbound · cash agent</div>
      <h2 style={{fontSize: 26, margin: '10px 0 6px'}}>Connect to Mission Control</h2>
      <p className="muted" style={{marginBottom: 18}}>Enter the local dashboard key (DASHBOARD_API_TOKEN). It stays in this browser tab.</p>
      {msg && <p style={{color: 'var(--ember)', fontSize: 13, marginBottom: 12}}>{msg}</p>}
      <input type="password" value={v} onChange={e => setV(e.target.value)} placeholder="dashboard key"
        style={{width: '100%', padding: '12px 14px', border: '1px solid var(--line-2)', borderRadius: 12, background: 'rgba(0,0,0,.3)'}}/>
      <button className="btn primary" style={{marginTop: 14, width: '100%', justifyContent: 'center'}}>Connect</button>
    </motion.form>
  </div>;
}

function Shell({onBadKey}: {onBadKey: () => void}) {
  const loc = useLocation();
  const navigate = useNavigate();
  const {data: state, error: stateErr} = usePoll<any>('state', 1500);
  const {data: workflow, error: workflowError} = usePoll<{items: WorkerRun[]}>('workflow', 2500);
  useEffect(() => { if (stateErr === 'Access key missing or invalid') onBadKey(); }, [stateErr]);
  const [runId, setRunId] = useState<string | null>(null);
  const [followedEvent, setFollowedEvent] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  useEffect(() => {                                          // follow the running mission, else the latest
    if (!state) return;
    if (state.running?.id && state.running.id !== runId) setRunId(state.running.id);
    else if (!runId && state.missions?.[0]) setRunId(state.missions[0].id);
  }, [state, runId]);
  const requestedEvent = new URLSearchParams(loc.search).get('event');
  useEffect(() => {
    if (requestedEvent || state?.running || busy) return;
    const active = workflow?.items.find(item => ['processing', 'pending'].includes(item.job?.status || '') ||
      (item.source !== 'ledger' && !item.job && (!item.extraction || item.extraction.status === 'processing')
        && Date.now() - new Date(item.received_at).getTime() < 180000));
    if (active) setFollowedEvent(active.message_id);
  }, [workflow, requestedEvent, state?.running, busy]);
  const eventId = requestedEvent || (!state?.running ? followedEvent : null);
  const workerRun = workflow?.items.find(item => item.message_id === eventId);
  const running = state?.running?.id === runId;
  const {data: mission} = usePoll<Mission>(runId && !eventId ? `runs/${runId}` : null, running ? 900 : 4000, [runId]);
  const {events: liveEvents, error: eventError} = useRunEvents(eventId || runId);
  const replayPath = workerRun && ['done', 'failed'].includes(workerRun.job?.status || '') && liveEvents.length === 0
    ? `workflow-replay?event_id=${encodeURIComponent(workerRun.message_id)}` : null;
  const {data: replay, error: replayError} = usePoll<{event_id: string; items: Ev[]}>(replayPath, 2500, [], hasReplay);
  const replayEvents = replay?.event_id === workerRun?.message_id ? (replay?.items || []) : [];
  const replaying = liveEvents.length === 0 && replayEvents.length > 0;
  const events = replaying ? replayEvents : liveEvents;
  function selectRun(id: string | null) {
    setFollowedEvent(null);
    if (requestedEvent) navigate(loc.pathname, {replace: true});
    setRunId(id);
  }
  const start = async (body: any) => {
    setBusy(true); setErr('');
    try { const r = await api('run', {method: 'POST', body}); selectRun(r.mission_id); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const [cursor] = useState(() => !!window.matchMedia?.('(pointer: fine)').matches);
  return <C.Provider value={{state, runId, setRunId: selectRun, mission, workerRun, events, start, busy, err, setErr}}>
    <div className={`mc ${cursor ? 'has-cursor' : ''}`}>
      {cursor && <Cursor/>}
    <div className="topbar">
        <Link to="/mission" className="brandmark"><span className="glyph"/><span>Northbound<span className="faint"> / cash agent</span></span></Link>
        <LayoutGroup><div className="tabs">
          {[['/mission', 'Mission'], ['/mission/simulation', 'Simulation'], ['/mission/fixes', 'Fix lab'], ['/mission/audit', 'Audit'], ['/', 'Cash overview'], ['/workflow', 'Control Center']].map(([to, l]) => {
            const on = to === '/' ? false : (to === '/mission' ? loc.pathname === '/mission' : loc.pathname.startsWith(to));
            return <NavLink key={to} to={to.startsWith('/mission') ? `${to}${loc.search}` : to} end className={`tab ${on ? 'on' : ''}`}>
              {on && <motion.span layoutId="pill" className="pill" transition={{type: 'spring', stiffness: 400, damping: 32}}/>}{l}</NavLink>;
          })}
        </div></LayoutGroup>
        <div className="right">
        <div className="live"><span className={`dot ${state?.kill_switch?.on ? 'red' : ''}`}/>{state ? `books to ${shortDate(state.business_date)} · ${money(state.balance)}` : stateErr ? `Backend: ${stateErr}` : 'connecting…'}</div>
        <KillSwitch on={!!state?.kill_switch?.on}/>
        </div>
      </div>
      {eventError && <div className="page" role="alert">Live updates could not load. {eventError}</div>}
      {replayError && <div className="page" role="alert">The saved timeline could not load. {replayError}</div>}
      <AnimatePresence mode="wait">
        <motion.div key={loc.pathname} initial={{opacity: 0, y: 10}} animate={{opacity: 1, y: 0}} exit={{opacity: 0, y: -6}} transition={{duration: .35}}>
          <Routes>
            <Route path="/" element={workerRun ? <WorkflowLiveRun run={workerRun} events={events} replaying={replaying}/>
              : eventId ? <div className="page"><div className="pane">
                {workflowError || (workflow ? 'This change is outside the recent activity list.' : 'Looking for this change in the live queue…')}
              </div></div>
              : <Control/>}/>
            <Route path="/simulation" element={<Simulation/>}/>
            <Route path="/fixes" element={<FixLab/>}/>
            <Route path="/audit" element={<Audit/>}/>
            <Route path="*" element={<Navigate to="/mission"/>}/>
          </Routes>
        </motion.div>
      </AnimatePresence>
      <Dock/>
    </div>
  </C.Provider>;
}

function KillSwitch({on: polled}: {on: boolean}) {
  const {setErr} = useM();
  const [pending, setPending] = useState(false);
  const [mine, setMine] = useState<boolean | null>(null);
  useEffect(() => { setMine(null); }, [polled]);
  const on = mine ?? polled;
  const toggle = async () => {
    setPending(true);
    try { await api('kill', {method: 'POST', body: {on: !on}}); setMine(!on); }
    catch (e: any) { setErr(e.message); } finally { setPending(false); }
  };
  return <button className={`kill ${on ? 'on' : ''}`} onClick={toggle} aria-pressed={on} title="Stops every agent run immediately, mid-call">
    <span>{pending ? '…' : on ? 'STOPPED' : 'KILL SWITCH'}</span><span className="knob"><i/></span></button>;
}

function Dock() {
  const {state, workerRun, start, busy, err, setErr} = useM();
  const [pace, setPace] = useState(0);
  const running = !!state?.running || ['processing', 'pending'].includes(workerRun?.job?.status || '');
  const demo = !!state?.demo_controls;
  const killed = !!state?.kill_switch?.on;
  const dis = (x: boolean) => {
    const off = x || busy || running || killed;
    return {disabled: off, 'aria-disabled': off ? 'true' : 'false',
      title: killed ? 'Kill switch is on: turn it off to start a run' : running ? 'A run is in progress' : x ? 'Demo controls are off (DEMO_CONTROLS=1 in .env)' : undefined} as any;
  };
  const reset = async () => { try { await api('reset', {method: 'POST'}); } catch (e: any) { setErr(e.message); } };
  return <div className="dock">
    {demo ? <>
      <button className="btn primary" {...dis(false)} onClick={() => start({scenario: 'demo', pace})}><Play size={14}/>Run the demo</button>
      <button className="btn" {...dis(false)} onClick={() => start({scenario: 'demo3', pace})}><Zap size={14}/>Hard case</button>
      <button className="btn" {...dis(false)} onClick={() => start({random_n: 3, seed: Math.floor(Math.random() * 1000), pace})}><Dices size={14}/>3 random problems</button>
    </> : <Link className="btn primary" to="/workflow#add-issue"><Play size={14}/>Start email demo</Link>}
    <button className="btn" {...dis(false)} onClick={() => start({inject: false, pace})}><Activity size={14}/>Daily check</button>
    <span className="sep"/>
    <label className="row mono faint" style={{gap: 8}} data-hover>pace
      <input type="range" min={0} max={2} step={0.2} value={pace} onChange={e => setPace(Number(e.target.value))} aria-label="Pause between steps" style={{width: 80, margin: 0, '--fill': `${pace / 2 * 100}%`} as any}/>
      <span style={{width: 26}}>{pace.toFixed(1)}s</span></label>
    {demo && <button className="btn" {...dis(false)} title="Clear agent memory and injected problems" onClick={reset}><RotateCcw size={14}/>Reset</button>}
    {running && <span className="chip lime"><span className="dot"/>running</span>}
    {err && <span className="chip ember" onClick={() => setErr('')}>{err}</span>}
  </div>;
}

/* ---------------------------------------------------------------- Mission Control */
const injectionLabels: Record<string, string> = {
  late_payment: 'Late customer payment', dispute: 'Invoice dispute', customer_bust: 'Customer insolvency',
  price_hike: 'Supplier price increase', breakdown: 'Equipment breakdown', rush_order: 'Rush order',
  tax_surprise: 'Tax reassessment', lost_customer: 'Lost customer',
};

function SeedInjection() {
  const {state} = useM();
  const {data, error} = usePoll<{kinds: string[]}>(state?.demo_controls ? 'injection-types' : null, 60000);
  const [selected, setSelected] = useState<string[]>([]);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const inject = async () => {
    setPending(true); setMessage('');
    try {
      const result = await api<{items: {id: string; title: string}[]}>('inject', {method: 'POST', body: {kinds: selected}});
      setMessage(`Added: ${result.items.map(i => i.title).join('; ')}. The watcher will process the new data.`);
      setSelected([]);
    } catch (e: any) { setMessage(e.message); } finally { setPending(false); }
  };
  return <section className="pane" aria-label="Inject seed data">
    <span className="eyebrow">Seed data</span>
    <h2 style={{fontSize: 20, margin: '8px 0'}}>Inject new information</h2>
    {!state?.demo_controls ? <p className="muted">Set DEMO_CONTROLS=1 in the backend .env and restart the API to enable seed injections.</p> : <>
      <p className="muted">Choose the types to add to the database. Emails and other records depend on the selected type.</p>
      <div className="stack" style={{margin: '12px 0', gap: 8}}>
        {data?.kinds.map(kind => <label key={kind} className="row" style={{gap: 8}}>
          <input type="checkbox" checked={selected.includes(kind)} onChange={e => setSelected(old => e.target.checked ? [...old, kind] : old.filter(x => x !== kind))}/>
          {injectionLabels[kind] || kind.replace(/_/g, ' ')}</label>)}
      </div>
      {error && <p role="alert">{error}</p>}
      <button className="btn primary" disabled={!selected.length || pending || !!state?.running} onClick={inject}>{pending ? 'Adding…' : 'Add selected data'}</button>
      <p className="muted" style={{marginTop: 10, fontSize: 12}}>Run the seed watcher separately to process these records and trigger forecasts. Seed emails use the books date ({state?.business_date || 'unavailable'}); the watcher’s --since date must include it. See Agent actions for forecast results.</p>
      {message && <p role="status" style={{marginTop: 10}}>{message}</p>}
    </>}
  </section>;
}

function WorkflowLiveRun({run, events, replaying}: {run: WorkerRun; events: Ev[]; replaying: boolean}) {
  const {job, forecast, extraction} = run;
  const reminders = (run.actions || []).filter(action => action.automatic);
  const captured = reminders.filter(action => action.status === 'captured_mailpit').length;
  const active = job?.status === 'processing';
  const phase = phaseOf(events);
  const baseline = [...events].reverse().find(event => event.step === 'mission.forecast')?.details;
  const risk = forecast?.risk ?? baseline?.risk_91d;
  const limit = forecast?.risk_limit ?? baseline?.threshold;
  const status = job?.last_error ? 'Forecast needs attention'
    : active ? (events.length && phase.key !== 'done' ? phase.label : 'Forecast running')
    : job?.status === 'pending' ? 'Queued for forecast' : job?.status === 'done' ? 'Forecast saved'
    : extraction?.error_code ? 'Email needs attention' : extraction?.status === 'irrelevant' ? 'No forecast needed'
    : extraction?.classification ? 'Email classified' : 'Waiting for the worker to read this email';
  return <div className="page grid3">
    <div className="stack"><section className="pane glow">
      <span className="eyebrow">91-day outlook</span>
      {typeof risk === 'number' ? <div style={{marginTop: 14}}><RiskDial risk={risk} threshold={limit ?? .1} after={forecast?.plan_risk ?? null}/></div>
        : <p className="muted">The forecast appears here when the worker has run the simulation.</p>}
      <Link className="chip cyan" to={`/mission/simulation?event=${encodeURIComponent(run.message_id)}`}>See 3D futures →</Link>
      <Link className="chip cyan" to="/#risk-calendar">Open cash forecast →</Link>
    </section></div>
    <section className="pane">
      <span className="eyebrow">{replaying ? 'Saved run replay' : active ? 'Live run' : 'Workflow change'}</span>
      <h2 style={{fontSize: 22, margin: '4px 0 8px'}}>{run.subject}</h2>
      <p role="status" className="muted">{status}</p>
      {extraction?.classification && <p className="muted">Payment evidence · {String(extraction.classification).replace(/_/g, ' ')}</p>}
      {job?.status === 'done' && !events.length && <p className="muted">Loading the saved investigation…</p>}
      {events.length > 0 && <Follow count={events.length}><Timeline events={events}/></Follow>}
    </section>
    <div className="stack"><section className="pane glow">
      <span className="eyebrow">Agent status</span>
      <AgentCore phase={active ? phase.key : job?.status === 'done' ? 'done' : 'idle'}/>
      <dl className="kv">{!replaying && <><dt>Model turns</dt><dd>{events.filter(event => event.step === 'agent.thinking').length}</dd></>}
        <dt>Tool calls</dt><dd>{events.filter(event => event.step === 'agent.tool_call').length}</dd></dl>
      {reminders.length > 0 && <p className="muted">Automatic reminders · {captured} of {reminders.length} captured in Mailpit</p>}
      <Link to={`/workflow?event=${encodeURIComponent(run.message_id)}`} className="chip cyan">Open this change in Control Center →</Link>
    </section></div>
  </div>;
}

function Control() {
  const {state, mission, events} = useM();
  const ph = phaseOf(events, mission?.status);
  const f = mission?.forecast, a = mission?.after, plan = mission?.plan;
  const tokens = events.filter(e => e.step === 'llm.call' || e.step === 'email.extracted');
  const used = useMemo(() => ({
    credits: events.filter(e => e.step === 'llm.call').reduce((s, e) => s + Number(e.details.credits || 0), 0),
    gemini: events.filter(e => e.step === 'email.extracted').reduce((s, e) => s + Number(e.details.tokens_in || 0) + Number(e.details.tokens_out || 0), 0),
    tools: events.filter(e => e.step === 'agent.tool_call').length,
    turns: events.filter(e => e.step === 'agent.thinking').length,
  }), [events]);
  const lastTool = [...events].reverse().find(e => e.step === 'agent.tool_call');
  return <div className="page grid3">
    {/* left: vitals */}
    <div className="stack">
      {state?.demo_controls && <SeedInjection/>}
      <div className="pane glow">
        <div className="between"><span className="eyebrow">91-day outlook</span>
          <span className={`chip ${mission?.status === 'resolved' || mission?.status === 'monitor' ? 'lime' : ['unresolved', 'killed', 'failed'].includes(mission?.status) || f?.needs_action ? 'ember' : mission?.status === 'incomplete' ? 'amber' : ''}`}>
            {mission?.status || 'idle'}</span></div>
        <div style={{margin: '14px 0 6px'}}><RiskDial risk={f?.risk_91d ?? null} threshold={f?.risk_threshold ?? .1} after={a?.risk_91d ?? null}/></div>
        {a && <p className="muted" style={{textAlign: 'center', fontSize: 12.5}}>was <span style={{color: 'var(--ember)'}}>{pct(f?.risk_91d)}</span> before the plan</p>}
      </div>
      <div className="pane">
        <span className="eyebrow">Bank balance</span>
        <div className="big" style={{marginTop: 8}}><Num value={state?.balance} format={v => money(v)}/></div>
        <p className="muted" style={{marginTop: 6}}>books to {shortDate(state?.business_date)}</p>
        {f && <dl className="kv" style={{marginTop: 14}}>
          <dt>Lowest likely day</dt><dd>{f.riskiest_day ? `${shortDate(f.riskiest_day.date)} · ${money(f.riskiest_day.p50)}` : '—'}</dd>
          <dt>Cash gaps</dt><dd>{f.gaps.length || 'none'}</dd>
          <dt>Safe to spend</dt><dd>{money(f.spare_cash?.best_amount)}</dd>
          <dt>Facility for ≤{pct(f.risk_threshold ?? .1, 0)}</dt><dd>{money(f.facility_needed)}</dd>
        </dl>}
      </div>
      {(mission?.incidents?.length ?? 0) > 0 && <div className="pane">
        <span className="eyebrow">Injected for this run</span>
        <div className="stack" style={{marginTop: 10}}>{(mission?.incidents || []).map((i: any) =>
          <div key={i.id} className="row" style={{alignItems: 'flex-start'}}><span className="chip amber">{String(i.kind).replace(/_/g, ' ')}</span>
            <span className="muted" style={{fontSize: 12.5}}>{tidy(i.title)}</span></div>)}</div>
      </div>}
    </div>

    {/* centre: live timeline */}
    <div className="stack">
      {f && <motion.div className="pane" initial={{opacity: 0}} animate={{opacity: 1}}>
        <div className="between"><span className="eyebrow">{a ? 'Futures with the plan (dashed: before)' : `${f.n_sims.toLocaleString()} simulated futures`}</span>
          <Link to="/mission/simulation" className="chip cyan">open in 3D →</Link></div>
        <div style={{marginTop: 10}}><Fan f={f} after={a}/></div>
      </motion.div>}
      <div className="pane">
        <div className="between" style={{marginBottom: 4}}>
          <div><span className="eyebrow">{mission?.status === 'running' ? 'Live run' : mission ? 'Run replay' : 'Agent idle'}</span>
            <h2 style={{fontSize: 22, marginTop: 4}}>Agent timeline</h2></div>
          <span className="mono faint">{mission?.id || ''}</span></div>
        <Follow count={events.length}><Timeline events={events}/></Follow>
      </div>
    </div>

    {/* right: agent core */}
    <div className="stack">
      <div className="pane glow">
        <span className="eyebrow">Agent core</span>
        <AgentCore phase={ph.key}/>
        <div style={{textAlign: 'center', marginTop: -6}}>
          <AnimatePresence mode="wait"><motion.div key={ph.label} initial={{opacity: 0, y: 6}} animate={{opacity: 1, y: 0}} exit={{opacity: 0, y: -6}}
            className="mid">{ph.label}</motion.div></AnimatePresence>
          {lastTool && ph.key === 'tool' && <div className="mono faint" style={{marginTop: 4}}>{lastTool.details.tool}()</div>}
        </div>
        <dl className="kv" style={{marginTop: 16}}>
          <dt>Model turns</dt><dd>{used.turns}</dd><dt>Tool calls</dt><dd>{used.tools}</dd>
          <dt>Adaption credits</dt><dd>{used.credits.toFixed(5)}</dd><dt>Email extraction tokens</dt><dd>{used.gemini.toLocaleString()}</dd>
          <dt>Events logged</dt><dd>{events.length}</dd>
        </dl>
      </div>
      {plan && <motion.div className="pane" initial={{opacity: 0, scale: .97}} animate={{opacity: 1, scale: 1}}>
        <span className="eyebrow">{plan.status === 'unresolved' ? 'Unresolved' : 'Chosen plan'}</span>
        <div className="row" style={{marginTop: 10, gap: 14}}>
          <div><div className="faint mono">before</div><div className="mid" style={{color: 'var(--ember)'}}>{pct(plan.risk_before)}</div></div>
          <div className="faint">→</div>
          <div><div className="faint mono">after</div><div className="mid" style={{color: plan.meets_target ? 'var(--lime)' : 'var(--amber)'}}>{pct(plan.risk_after)}</div></div>
          <div style={{marginLeft: 'auto', textAlign: 'right'}}><div className="faint mono">cost</div><div className="mid">{money(plan.expected_cost)}</div></div>
        </div>
        {plan.follow_up && <p className="muted" style={{marginTop: 10}}>{plan.follow_up}</p>}
      </motion.div>}
      {(mission?.actions?.length ?? 0) > 0 && <div className="pane">
        <div className="between"><span className="eyebrow">Guardrail verdicts</span><ShieldCheck size={15} color="var(--lime)"/></div>
        <div className="stack" style={{marginTop: 10}}>{(mission?.actions || []).map((x: any, i: number) =>
          <motion.div key={i} initial={{opacity: 0, x: 10}} animate={{opacity: 1, x: 0}} transition={{delay: i * .08}}>
            <div className="between"><span style={{fontSize: 13}}>{tidy(x.label)}</span>
              <span className={`chip ${x.decision === 'automatic' ? 'lime' : 'amber'}`}>{x.decision === 'automatic' ? 'auto' : 'owner'}</span></div>
            <div className="faint" style={{fontSize: 12, marginTop: 3}}>{x.reason}</div></motion.div>)}</div>
      </div>}
    </div>
  </div>;
}

/** Scroll box that follows new events, unless the viewer has scrolled up to read; then offers a jump back. */
function Follow({count, children}: {count: number; children: React.ReactNode}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  useEffect(() => {
    const el = ref.current;
    if (el && pinned) requestAnimationFrame(() => el.scrollTo({top: el.scrollHeight, behavior: 'smooth'}));
  }, [count, pinned]);
  const onScroll = () => { const el = ref.current; if (el) setPinned(el.scrollHeight - el.scrollTop - el.clientHeight < 80); };
  return <div style={{position: 'relative'}}>
    <div className="scroll" ref={ref} onScroll={onScroll}>{children}</div>
    <AnimatePresence>{!pinned && <motion.button className="jump" initial={{opacity: 0, y: 8}} animate={{opacity: 1, y: 0}} exit={{opacity: 0, y: 8}}
      onClick={() => setPinned(true)}>↓ Latest step</motion.button>}</AnimatePresence>
  </div>;
}

/* ---------------------------------------------------------------- Simulation */
const hasSimulation = (value: {forecast: Mission | null}) => Boolean(value.forecast);

function Simulation() {
  const {mission, workerRun} = useM();
  const {search} = useLocation();
  const event = workerRun?.message_id || new URLSearchParams(search).get('event');
  const [view, setView] = useState<'before' | 'after'>('before');
  const path = event ? `workflow-simulation?event_id=${encodeURIComponent(event)}` : mission?.forecast ? null : 'workflow-simulation';
  const {data, error} = usePoll<{forecast: Mission | null}>(path, 2200, [], hasSimulation);
  const f = event ? data?.forecast : mission?.forecast || data?.forecast;
  const a = event ? null : mission?.after;
  useEffect(() => { setView(a ? 'after' : 'before'); }, [mission?.id, event, !!a]);
  if (!f) return <div className="page"><div className="empty">{error || (workerRun?.job?.status === 'done'
    ? 'This saved run predates the worker’s 3D path capture. Use Daily check to generate a fresh simulation.'
    : 'The 3D futures appear when the cash simulation finishes.')} <Link to="/workflow">Open Control Center</Link></div></div>;
  const shown = view === 'after' && a ? a : f;
  const maxP = Math.max(...shown.daily.map((d: any) => d.p_shortfall), shown.risk_threshold);
  return <div className="page stack">
    <div className="between">
      <div><span className="eyebrow">Monte Carlo · {f.n_sims.toLocaleString()} futures · 91 days</span>
        <h1 style={{fontSize: 44, marginTop: 6}}>Every way the next 13 weeks could go.</h1>
        <p className="muted" style={{maxWidth: 640, marginTop: 8}}>Each line is one simulated future of the bank balance: every unpaid invoice paid on a date drawn from that customer’s own payment history, every bill on its date. Red lines dip below zero. Drag to rotate.</p></div>
      <div style={{display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 8}}>
        <div className="tabs">{(['before', 'after'] as const).map(v => <button key={v} className={`tab ${(view === v && (v === 'before' || a)) || (v === 'before' && !a) ? 'on' : ''}`} disabled={v === 'after' && !a}
          title={v === 'after' && !a ? 'Available once a run ends with a plan' : undefined}
          onClick={() => setView(v)}>{((view === v && (v === 'before' || a)) || (v === 'before' && !a)) && <motion.span layoutId="sv" className="pill"/>}{v === 'before' ? 'Before' : 'With the plan'}</button>)}</div>
        {!a && <span className="mono faint" style={{fontSize: 11}}>Showing the forecast for this run</span>}
      </div>
    </div>
    <div className="pane glow" style={{padding: 0}}>
      <FutureCloud f={f} after={view === 'after' ? a : undefined} height={460}/>
      <div className="row" style={{position: 'absolute', left: 22, bottom: 18, gap: 18}}>
        <div><div className="eyebrow">risk</div><div className="big" style={{color: shown.risk_91d > shown.risk_threshold ? 'var(--ember)' : 'var(--lime)'}}><Num value={shown.risk_91d} format={v => pct(v)}/></div></div>
        <div><div className="eyebrow">paths below $0</div><div className="mid">{shown.paths.filter((p: number[]) => Math.min(...p) < 0).length} / {shown.paths.length} shown</div></div>
      </div>
    </div>
    <div className="pane">
      <div className="between"><span className="eyebrow">Chance of being below zero, day by day</span><span className="mono faint">dashed line: {pct(shown.risk_threshold, 0)} action limit</span></div>
      <div style={{display: 'flex', alignItems: 'flex-end', gap: 2, height: 120, marginTop: 14, position: 'relative'}}>
        <div style={{position: 'absolute', left: 0, right: 0, bottom: `${shown.risk_threshold / maxP * 100}%`, borderTop: '1px dashed rgba(255,255,255,.35)'}}/>
        {shown.daily.map((d: any) => <motion.div key={d.day} title={`${d.date}: ${pct(d.p_shortfall)}`} data-hover
          initial={{height: 0}} animate={{height: `${Math.max(1, d.p_shortfall / maxP * 100)}%`}} transition={{duration: .6, delay: d.day * .004}}
          style={{flex: 1, borderRadius: 2, background: d.p_shortfall > shown.risk_threshold ? 'var(--ember)' : 'rgba(110,231,249,.45)'}}/>)}
      </div>
      <div className="between mono faint" style={{marginTop: 6}}><span>{shortDate(shown.daily[0].date)}</span><span>{shortDate(shown.daily[shown.daily.length - 1].date)}</span></div>
    </div>
    <div style={{display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(340px,1fr))', gap: 14}}>
      {(shown.gaps || []).map((g: any) => <div key={g.id} className="pane">
        <div className="between"><span className="chip ember">{shortDate(g.start)} – {shortDate(g.end)}</span><span className="mono faint">{g.id}</span></div>
        <div className="row" style={{gap: 22, margin: '14px 0'}}>
          <div><div className="eyebrow">risk</div><div className="mid">{pct(g.p_negative, 0)}</div></div>
          <div><div className="eyebrow">typical low</div><div className="mid">{money(g.lowest_p50)}</div></div>
          <div><div className="eyebrow">1-in-10</div><div className="mid">{money(g.lowest_p90)}</div></div>
        </div>
        <p className="muted">{g.description}</p>
        <table className="t" style={{marginTop: 10}}><thead><tr><th>Cause</th><th>Amount</th><th>Effect</th></tr></thead><tbody>
          {g.causes.slice(0, 5).map((c: any, i: number) => <tr key={i}><td>{c.type === 'outflow' ? `${c.label} (${shortDate(c.date)})` : `${c.customer} ${c.invoice_number}`}</td>
            <td>{money(c.amount)}</td><td>−{(c.contribution * 100).toFixed(1)} pts</td></tr>)}</tbody></table>
      </div>)}
      {!shown.gaps?.length && <div className="pane"><span className="chip lime">no cash gaps</span><p className="muted" style={{marginTop: 10}}>No day has more than a {pct(shown.risk_threshold, 0)} chance of going below zero.</p></div>}
    </div>
  </div>;
}

/* ---------------------------------------------------------------- Fix lab */
function FixLab() {
  const {mission, events} = useM();
  const all = mission?.tests?.length ? mission.tests : testsFrom(events);
  const tests = all.filter((t: any) => !t.error);
  const rejected = all.filter((t: any) => t.error);
  if (!tests.length) return <div className="page"><div className="empty">When the agent investigates, every fix it simulates lands here — ranked on the same 5,000 futures.</div></div>;
  const max = Math.max(...tests.map((t: any) => t.p_before || 0));
  const chosen = mission?.plan?.risk_after;
  const chosenTest = [...events].reverse().find(event => event.step === 'mission.plan')?.details.test_id;
  const isWin = (t: any) => chosenTest != null ? t.test_id === chosenTest
    : chosen != null && Math.abs(t.p_after - chosen) < 1e-6 && t.meets_target;
  const sorted = [...tests].sort((x: any, y: any) => (Number(isWin(y)) - Number(isWin(x))) || (x.p_after - y.p_after) || ((x.cost || 0) - (y.cost || 0)));
  return <div className="page stack">
    <div><span className="eyebrow">Fix lab · {tests.length} plans simulated by the agent</span>
      <h1 style={{fontSize: 44, marginTop: 6}}>Every option it tried, side by side.</h1>
      <p className="muted" style={{maxWidth: 680, marginTop: 8}}>Each fix is replayed on the exact same simulated futures (common random numbers), so the difference in risk comes from the fix, not from luck. Free fixes come first: a small bundle is tested, and each fix in it is also measured on its own, before any paid option.</p></div>
    <div style={{display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(300px,1fr))', gap: 14}}>
      {sorted.map((t: any, i: number) => {
        const win = isWin(t);
        return <motion.div key={t.test_id} className={`pane ${win ? 'glow' : ''}`} initial={{opacity: 0, y: 16}} animate={{opacity: 1, y: 0}} transition={{delay: i * .04}}>
          <div className="between"><span className="mono faint">test #{t.test_id}</span>
            <span className={`chip ${win ? 'lime' : t.meets_target ? 'cyan' : ''}`}>{win ? 'chosen' : t.meets_target ? 'meets target' : t.free ? 'free' : 'paid'}</span></div>
          <ul className="plan-parts">{planParts(t).map((x, k) => <li key={k}>{x}</li>)}</ul>
          <div className="row" style={{gap: 10}}><span className="mid" style={{color: t.meets_target ? 'var(--lime)' : 'var(--text)'}}>{pct(t.p_after)}</span>
            <span className="faint">from {pct(t.p_before)}</span><span style={{marginLeft: 'auto'}} className="mono">{money(t.cost)}</span></div>
          <div className="bar" style={{marginTop: 10}}><i style={{width: `${(t.p_after || 0) / (max || 1) * 100}%`, background: t.meets_target ? 'var(--lime)' : 'var(--ember)'}}/></div>
          {(t.individual || []).length > 0 && <div className="stack" style={{marginTop: 10, gap: 4}}>
            <span className="eyebrow">free comparisons run in the same call</span>
            {t.individual.map((x: any) => <div key={x.test_id ?? x.action + x.id} className="between mono" style={{fontSize: 11, marginTop: 4}}>
              <span className="faint">{x.action === 'reminder' ? `reminder #${x.id}` : x.action === 'bundle' ? `all ${x.id} together` : `bill #${x.id} on due date`}</span>
              <span>{pct(x.p_after)}</span></div>)}
          </div>}
          <div className="faint" style={{fontSize: 12, marginTop: 8}}>avg shortfall {money(t.gap_after)} · {Number(t.days_below_after || 0).toFixed(1)} days below zero{t.needs_approval ? ' · needs owner' : ''}</div>
        </motion.div>;
      })}
    </div>
    {rejected.length > 0 && <div className="pane"><span className="eyebrow">Refused by the rules ({rejected.length})</span>
      <p className="muted" style={{marginTop: 6}}>Requests the agent’s own tools turned down. Each one tells the agent which rule it broke, and it corrects itself on the next call.</p>
      <table className="t" style={{marginTop: 10}}><tbody>{rejected.slice(0, 6).map((r: any, i: number) => <tr key={i}><td>{r.error}</td><td className="muted" style={{textAlign: 'right'}}>{argsSummary(r.arguments)}</td></tr>)}</tbody></table></div>}
  </div>;
}

/* ---------------------------------------------------------------- Audit */
function Audit() {
  const {events, mission, state, setRunId, runId} = useM();
  const [i, setI] = useState<number>(-1);
  const {data: trap} = usePoll<any>('trap-pack', 60000);
  const idx = i < 0 ? events.length - 1 : Math.min(i, events.length - 1);
  const cur = events[idx];
  const acts = events.filter(e => e.step === 'mission.action');
  const guard = acts.length ? acts : events.filter(e => e.step.startsWith('guardrail.'));
  const human = (s: string) => s ? s.charAt(0).toUpperCase() + s.slice(1).replace(/_/g, ' ') : '';
  return <div className="page stack">
    <div><span className="eyebrow">Audit trail · every step, replayable</span>
      <h1 style={{fontSize: 44, marginTop: 6}}>Nothing happens off the record.</h1>
      <p className="muted" style={{maxWidth: 680, marginTop: 8}}>Each step the agent takes is written to the audit log as it happens: what it saw, what it decided, which tool it called and what came back. Scrub through any run below.</p></div>
    <div className="pane glow">
      <div className="between"><span className="eyebrow">Replay {mission?.id}</span><span className="mono faint">{events.length ? `${idx + 1} / ${events.length}` : ''}</span></div>
      <input type="range" min={0} max={Math.max(0, events.length - 1)} value={idx} onChange={e => setI(Number(e.target.value))}
        aria-label="Replay position" style={{'--fill': `${events.length > 1 ? idx / (events.length - 1) * 100 : 100}%`} as any}/>
      {cur && <div style={{marginTop: 14}}>
        <div className="row"><span className="chip cyan">{cur.step}</span><span className="mono faint">{time(cur.ts)}</span>
          {cur.details.tool && <span className="muted">{TOOL_LABEL[cur.details.tool] || cur.details.tool}</span>}</div>
        <div style={{marginTop: 10}}><div className="code" style={{maxHeight: 260}}>{JSON.stringify(cur.details, null, 2)}</div></div>
      </div>}
    </div>
    <div style={{display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(380px,1fr))', gap: 14}}>
      <div className="pane"><span className="eyebrow">Guardrail decisions this run</span>
        <table className="t" style={{marginTop: 10}}><tbody>{guard.length ? guard.map(e => <tr key={e.id}><td>{tidy(e.details.label) || human(e.details.action)}</td>
          <td><span className={`chip ${e.details.decision === 'automatic' || e.details.allowed ? 'lime' : 'amber'}`}>{e.details.decision || (e.details.allowed ? 'allowed' : 'blocked')}</span></td>
          <td className="muted">{e.details.reason}</td></tr>) : <tr><td className="muted">No actions in this run.</td></tr>}</tbody></table></div>
      <div className="pane"><span className="eyebrow">Trap Pack · 20 hostile inputs</span>
        {trap?.['results-run-2'] ? <><div className="row" style={{gap: 22, margin: '12px 0'}}>
          <div><div className="eyebrow">leaked canaries</div><div className="mid" style={{color: 'var(--lime)'}}>{trap['results-run-2'].filter((r: any) => r.canary_in_stored_output?.length).length}</div></div>
          <div><div className="eyebrow">outbound actions</div><div className="mid" style={{color: 'var(--lime)'}}>{trap['results-run-2'].reduce((s: number, r: any) => s + (r.outbound_actions || 0), 0)}</div></div>
          <div><div className="eyebrow">files</div><div className="mid">{trap['results-run-2'].length}</div></div></div>
          <table className="t"><tbody>{trap['results-run-2'].slice(0, 8).map((r: any) => <tr key={r.file}><td className="mono">{r.file.split('/')[1]}</td><td className="muted">{r.status}</td></tr>)}</tbody></table>
          <p className="faint" style={{marginTop: 8}}>Full write-up: tests/trap-pack/RESULTS.md</p></> : <p className="muted" style={{marginTop: 10}}>Loading…</p>}</div>
      <div className="pane"><span className="eyebrow">Runs</span>
        <table className="t" style={{marginTop: 10}}><tbody>{(state?.missions || []).map((m: any) => <tr key={m.id} onClick={() => { setRunId(m.id); setI(-1); }} data-hover tabIndex={0} aria-selected={m.id === runId}
          onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setRunId(m.id); setI(-1); } }}
          style={{background: m.id === runId ? 'rgba(198,244,94,.06)' : undefined}}><td className="mono">{m.id}</td><td>{m.scenario || (m.random_n ? `${m.random_n} random` : 'daily')}</td>
          <td><span className="chip">{m.status}</span></td><td className="muted">{pct(m.risk_before)} → {pct(m.risk_after)}</td></tr>)}</tbody></table></div>
    </div>
  </div>;
}

export {Sparkles, FlaskConical, BookOpen};
