import {Link} from 'react-router-dom';

const planned = [
  {id: 'xero', name: 'Xero'},
  {id: 'quickbooks', name: 'QuickBooks'},
  {id: 'stripe', name: 'Stripe'},
];

export function Settings() {
  return <div className="settings-page">
    <div className="overview-heading"><div><h1>Settings</h1><p>See which data and email services are feeding the dashboard.</p></div></div>
    <section className="panel overview-panel settings-connections" aria-labelledby="connection-heading">
      <h2 id="connection-heading">Connections</h2>
      <div className="settings-logo-grid">
        {planned.map(service => <article key={service.id}>
          <img src={`/connections/${service.id}.svg`} alt="" width={36} height={36}/>
          <div><h3>{service.name}</h3><p>(To be added)</p></div>
        </article>)}
      </div>
      <h2>Current demo sources</h2>
      <article>
        <div><h3>Supabase</h3><p>Current ledger source for invoices, bills and recorded bank data.</p></div>
        <Link className="overview-button" to="/workflow?import=bank">Open bank upload →</Link>
      </article>
      <article>
        <div><h3>Mailpit</h3><p>Local inbox and outbox for the demo.</p></div>
        <a className="overview-button" href="http://localhost:8025" target="_blank" rel="noreferrer">Open Mailpit ↗</a>
      </article>
    </section>
  </div>;
}
