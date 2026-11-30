import {useEffect,useState} from 'react';
import {Link,NavLink,Navigate,Route,Routes,useLocation,useSearchParams} from 'react-router-dom';
import {get,post} from './services/api';
import {AnalystCase} from './AnalystCase';
import {Workflow} from './Workflow';
import {CashOverview, CashInvestigation} from './CashOverview';
import {BankStatementForm} from './BankStatementForm';
import {Settings} from './Settings';
import type {AnalystCaseResult,AnalystHistory,Page,Row} from './types/api';

const today=()=>new Intl.DateTimeFormat('en-CA',{timeZone:'America/Toronto',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
function useData<T>(path:string,token:string,params:Record<string,string>){const [data,setData]=useState<T|null>(null);const [error,setError]=useState(''); const key=JSON.stringify(params);useEffect(()=>{let alive=true;let pending=false;setData(null);setError('');const refresh=()=>{if(pending)return;pending=true;get<T>(path,token,params).then(x=>{if(alive){setData(x);setError('')}}).catch(e=>{if(alive)setError(e.message)}).finally(()=>{pending=false})};refresh();const timer=window.setInterval(refresh,10000);return()=>{alive=false;window.clearInterval(timer)}},[path,token,key]);return {data,error}}
function State({error}:{error:string}){return <div className="panel muted">{error||'Loading business data…'}</div>}
function Table({rows,fields}:{rows:Row[],fields:string[]}){if(!rows.length)return <p className="muted">No records available for this date.</p>;return <div className="table-wrap"><table><thead><tr>{fields.map(f=><th key={f}>{f.replace(/_/g,' ')}</th>)}</tr></thead><tbody>{rows.map((r,i)=><tr key={String(r.id??i)}>{fields.map(f=><td key={f}>{r[f]==null?'—':typeof r[f]==='object'?JSON.stringify(r[f]):String(r[f])}</td>)}</tr>)}</tbody></table></div>}
const options:Record<string,{label:string,fields:string[]}>= {'follow-ups':{label:'Payment follow-up',fields:['invoice_number','sent_on','pay_by','outcome','outstanding','deadline_missed','signal_type','promised_date']},'outbound-emails':{label:'Outbound emails',fields:['submitted_at','to_address','subject','body_text','reason','status']},invoices:{label:'Invoices',fields:['invoice_number','customer_name','issued_date','due_date','status','amount_outstanding']},bills:{label:'Supplier bills',fields:['description','category','due_date','amount']},transactions:{label:'Bank transactions',fields:['date','description','amount']},customers:{label:'Customers',fields:['name','segment','contact_name','email']},'payment-history':{label:'Payment history',fields:['invoice_number','customer_name','paid_date','amount']},actions:{label:'Agent actions',fields:['type','target_type','target_id','status','cost','risk_removed','created_at']},events:{label:'Activity',fields:['ts','step','details']},'email-drafts':{label:'Email drafts',fields:['type','target_type','target_id','status','draft_text','created_at']}};
function Records({date,token,kind}:{date:string,token:string,kind:string}){const [query,setQuery]=useState('');const [offset,setOffset]=useState(0);const {data,error}=useData<Page>(kind,token,{as_of:date,q:query,offset:String(offset),limit:'25'});const opt=options[kind];return <section className={`panel records-panel records-${kind}`}><div className="section-head"><h2>{opt.label}</h2><input aria-label="Search records" placeholder="Search records" value={query} onChange={e=>{setQuery(e.target.value);setOffset(0)}}/></div>{kind==='email-drafts'&&<p className="notice">Review drafts here. Your execution worker resolves the recipient and records delivery.</p>}{kind==='actions'&&<p className="muted">This table shows actions published today. The report above shows the selected business date.</p>}{!data?<State error={error}/>:<><Table rows={data.items} fields={opt.fields}/><div className="pagination"><button disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-25))}>Previous</button><span>{data.total?offset+1:0}–{Math.min(offset+25,data.total)} of {data.total}</span><button disabled={offset+25>=data.total} onClick={()=>setOffset(offset+25)}>Next</button></div></>}</section>}
function PaymentFollowUp({date, token}: {date: string; token: string}) {
  return <><BankStatementForm date={date} token={token}/>
    <Records date={date} token={token} kind="follow-ups"/></>;
}

function AgentActions({date, token}: {date: string; token: string}) {
  const {data, error} = useData<AnalystCaseResult>('analyst', token, {as_of: date});
  const activity = useData<{items:Row[]}>('forecast-activity', token, {});
  const history = useData<AnalystHistory>('analyst-history', token, {as_of: date});
  const older = (history.data?.items || []).filter((item, index) => data?.report?.case_key
    ? item.report?.case_key !== data.report.case_key : index > 0);
  return <>
    <section className="panel"><h2>Forecast activity</h2>
      <p className="muted">Forecasts run for queued emails and seed changes. The worker periodically checks for new work.</p>
      <p className="muted">Pending or processing means work is still underway; failed means the investigation did not finish. A completed forecast may find no action is needed, or may need your approval below.</p>
      {activity.error && <p role="alert">Forecast activity: {activity.error}</p>}
      {activity.data && <Table rows={activity.data.items} fields={['source','trigger','business_date','status','attempts','created_at','last_error']}/>}
    </section>
    {data ? <AnalystCase data={data} token={token}/> : <State error={error}/>}
    {history.error && <p role="alert">Earlier investigations: {history.error}</p>}
    {older.length > 0 && <section className="panel"><h2>Earlier investigations</h2>
      <p className="muted">Approve new terms in the latest bundle. For earlier approved changes, preview the current forecast before applying them.</p>
      {older.map(item => <details key={item.id}><summary>Recorded {new Date(item.recorded_at).toLocaleString()} · {item.report?.recommendation?.status || item.report?.investigation_status || item.report?.status}</summary>
        <AnalystCase data={item} token={token} allowDecision={false}/></details>)}
    </section>}
    <Records date={date} token={token} kind="actions"/>
  </>;
}
function Accounting(props: {date: string; token: string}) {
  const [search, setSearch] = useSearchParams();
  const sections = ['invoices', 'customers', 'bills', 'transactions', 'payment-history'];
  const selected = search.get('view') || '';
  const kind = sections.includes(selected) ? selected : 'invoices';
  return <><div className="tabs">{sections.map(section => <button type="button" key={section}
    className={kind === section ? 'active' : ''} onClick={() => setSearch({view: section})}>
    {options[section].label}</button>)}</div><Records key={kind} kind={kind} {...props}/></>;
}

function History({date, token}: {date: string; token: string}) {
  const [search, setSearch] = useSearchParams();
  const tab = search.get('view') || 'investigations';
  const sections = [['investigations', 'Investigations & actions'], ['events', 'Activity log'],
    ['outbound-emails', 'Outbound emails'], ['follow-ups', 'Payment follow-up']];
  return <>
    <div className="overview-heading">
      <div><h1>Agent history</h1><p>Look up past investigations, decisions and execution results.</p></div>
      <Link className="overview-button" to="/workflow">Open Control Center →</Link>
    </div>
    <nav className="overview-history-tabs" aria-label="Agent history">
      {sections.map(([id, name]) => <button key={id} type="button" aria-pressed={tab === id}
        onClick={() => setSearch(id === 'investigations' ? {} : {view: id})}>{name}</button>)}
    </nav>
    {tab === 'events' || tab === 'outbound-emails' ? <Records key={tab} date={date} token={token} kind={tab}/>
      : tab === 'follow-ups' ? <PaymentFollowUp date={date} token={token}/>
      : <AgentActions date={date} token={token}/>}
  </>;
}
type DraftPreview={action_id:number,from_address:string,to_address:string,subject:string,body:string,review_digest:string};
function Drafts({date,token}:{date:string,token:string}){
 const [rows,setRows]=useState<Page|null>(null),[selected,setSelected]=useState<DraftPreview|null>(null);
 const [error,setError]=useState(''),[result,setResult]=useState(''),[busy,setBusy]=useState(false);
 function refresh(){get<Page>('email-drafts',token,{as_of:date,limit:'100'}).then(setRows).catch(e=>setError(e.message))}
 useEffect(()=>{setRows(null);setSelected(null);setResult('');setError('');refresh()},[date,token]);
 async function review(id:unknown){setError('');setResult('');setSelected(null);setBusy(true);try{setSelected(await get<DraftPreview>(`email-drafts/${id}/preview`,token,{}))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function send(){if(!selected)return;setBusy(true);setError('');const draft=selected;setSelected(null);try{const r=await post<{status:string,mailpit:string}>(`email-drafts/${draft.action_id}/send`,token,{review_digest:draft.review_digest});setResult(r.mailpit==='captured'?'Gmail accepted the message and Mailpit captured a copy.':`Gmail accepted the message; Mailpit capture: ${r.mailpit}. Do not send it again.`)}catch(e){setError((e as Error).message)}finally{setBusy(false);refresh()}}
 return <section className="panel records-email-drafts"><h2>Email drafts</h2><p className="muted">Review each reminder before sending through the connected Gmail account. Analyst plan actions require a plan-aware executor before they can be sent.</p>{error&&<p role="alert" className="notice">{error}</p>}{result&&<p role="status" className="notice">{result}</p>}{!rows?<State error={error}/>:<div className="table-wrap"><table><thead><tr><th>Action</th><th>Invoice ID</th><th>Status</th><th>Review</th></tr></thead><tbody>{rows.items.map(row=><tr key={String(row.id)}><td>{String(row.id)}</td><td>{String(row.target_id)}</td><td>{String(row.status)}</td><td><button disabled={busy||row.status!=='awaiting_approval'||row.type!=='reminder'||!!row.plan_id} onClick={()=>review(row.id)}>Review</button></td></tr>)}</tbody></table>{!rows.items.length&&<p>No drafts available for this date.</p>}</div>}{selected&&<div className="draft-preview"><h3>Review message</h3><p><strong>From:</strong> {selected.from_address}<br/><strong>To:</strong> {selected.to_address}<br/><strong>Subject:</strong> {selected.subject}</p><p style={{whiteSpace:'pre-wrap'}}>{selected.body}</p><button disabled={busy} onClick={send}>Send with Gmail</button> <button disabled={busy} onClick={()=>setSelected(null)}>Cancel</button></div>}</section>
}

export default function App() {
  const location = useLocation();
  const workflow = ['/workflow', '/email-demo'].includes(location.pathname);
  const overview = ['/', '/overview'].includes(location.pathname);
  const settings = location.pathname === '/settings';
  const history = ['/history', '/actions', '/activity', '/sent', '/follow-ups'].includes(location.pathname);
  const [date, setDate] = useState(today);
  const [token, setToken] = useState('');
  const [entry, setEntry] = useState('');
  const [checking, setChecking] = useState(() => Boolean(sessionStorage.getItem('dashboard-token')));
  const [accessError, setAccessError] = useState('');

  useEffect(() => {
    const saved = sessionStorage.getItem('dashboard-token');
    if (!saved) return;
    let active = true;
    get('session', saved, {}).then(() => {
      if (active) setToken(saved);
    }).catch(error => {
      if (active) setAccessError(error.message);
    }).finally(() => {
      if (active) setChecking(false);
    });
    return () => { active = false; };
  }, []);

  async function connect(key: string) {
    setAccessError('');
    setChecking(true);
    try {
      await get('session', key, {});
      sessionStorage.setItem('dashboard-token', key);
      setToken(key);
      setEntry('');
    } catch (error) {
      setAccessError((error as Error).message);
    } finally {
      setChecking(false);
    }
  }

  function changeKey() {
    sessionStorage.removeItem('dashboard-token');
    setToken('');
    setAccessError('');
    setEntry('');
  }

  const props = {date, token};
  return <div className={`shell dashboard-shell${workflow ? ' workflow-shell' : ''}${overview || history || settings || location.pathname.startsWith('/investigations') ? ' overview-shell' : ''}`}>
    <aside>
      <div className="brand"><div className="brand-icon">N</div><div><strong>Northbound</strong><small>BOX &amp; PRINT</small></div></div>
      <p className="nav-label">WORKSPACE</p>
      <nav>
        <NavLink to="/" end className={overview ? 'active' : ''}>Cash overview</NavLink>
        <NavLink to="/workflow" className={workflow ? 'active' : ''}>Control Center</NavLink>
        <NavLink to="/history" className={history ? 'active' : ''}>Agent history</NavLink>
        <NavLink to="/accounting">Accounting</NavLink>
        <NavLink to="/settings">Settings</NavLink>
      </nav>
      <div className="sidebar-note">CASH FLOW<br/><span>INTELLIGENCE</span></div>
    </aside>
    <main>
      <header className={token ? 'workflow-topbar' : undefined}>
        {token ? <span>Northbound / {workflow ? 'Control Center' : overview ? 'Cash overview' : history ? 'Agent history' : settings ? 'Settings' : 'Workspace'}</span>
          : <div><p className="eyebrow">NORTHBOUND BOX &amp; PRINT</p><h1>Cash flow command center</h1></div>}
        <div className="dashboard-controls">
          <label>Business date<input type="date" max={today()} value={date} onChange={event => setDate(event.target.value)}/></label>
          {token && <button type="button" className="change-dashboard-key" onClick={changeKey}>Change key</button>}
        </div>
      </header>
      {token && date < today() && <div className="notice">Historical views are estimates. Some invoice, bill and action changes only have a current status.</div>}
      {!token ? <section className="panel dashboard-connect">
        <h2>Connect to the dashboard</h2>
        {checking ? <p role="status">Checking dashboard access…</p> : <form className="auth" onSubmit={event => {
          event.preventDefault();
          void connect(entry.trim());
        }}>
          <label htmlFor="key">Dashboard access key</label>
          <input id="key" type="password" autoComplete="off" value={entry}
            onChange={event => setEntry(event.target.value)} placeholder="Enter your dashboard key" required/>
          <button>Connect</button>
        </form>}
        {accessError && <p role="alert">{accessError}</p>}
      </section> : <Routes>
        <Route path="/" element={<CashOverview {...props}/>}/>
        <Route path="/overview" element={<CashOverview {...props}/>}/>
        <Route path="/workflow" element={<Workflow {...props} canTrigger={date === today()}/>}/>
        <Route path="/accounting" element={<Accounting {...props}/>}/>
        <Route path="/settings" element={<Settings/>}/>
        <Route path="/investigations/:caseKey" element={<CashInvestigation {...props}/>}/>
        <Route path="/history" element={<History {...props}/>}/>
        <Route path="/actions" element={<Navigate to="/history" replace/>}/>
        <Route path="/email-demo" element={<Workflow {...props} canTrigger={date === today()}/>}/>
        <Route path="/drafts" element={<Drafts {...props}/>}/>
        <Route path="/sent" element={<Navigate to="/history?view=outbound-emails" replace/>}/>
        <Route path="/follow-ups" element={<Navigate to="/history?view=follow-ups" replace/>}/>
        <Route path="/activity" element={<Navigate to="/history?view=events" replace/>}/>
      </Routes>}
    </main>
  </div>;
}
