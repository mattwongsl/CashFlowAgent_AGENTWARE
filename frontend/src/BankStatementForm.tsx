import {useState} from 'react';
import {post} from './services/api';

export function BankStatementForm({date, token, onPosted}:
  {date: string; token: string; onPosted?: () => void}) {
  const [source, setSource] = useState('operating-cad');
  const [balance, setBalance] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);

  return <section className="panel bank-statement-form">
      <h2>Post a bank statement</h2>
      <p className="muted">Closing date {date}. Include external_id, booked_on, amount, description and, when verified, invoice_number.</p>
      <form onSubmit={async event => {
        event.preventDefault();
        if (!file) return;
        setBusy(true);
        setStatus('');
        setError('');
        try {
          if (file.size > 500000) throw new Error('Choose a CSV smaller than 500 KB.');
          const result = await post<{imported: number; forecast_queued: boolean}>('bank-statements', token, {
            csv: await file.text(), source, as_of: date, closing_balance: balance,
          });
          setStatus(`Bank statement accepted. ${result.imported} new transactions.${result.forecast_queued ? ' Forecast queued.' : ''}`);
          if (result.forecast_queued) onPosted?.();
        } catch (err) { setError((err as Error).message); }
        finally { setBusy(false); }
      }}>
        <label>Bank source <input value={source} onChange={event => setSource(event.target.value)} maxLength={80} required/></label>
        <label>Closing balance (CAD) <input type="number" step="0.01" value={balance}
          onChange={event => setBalance(event.target.value)} required/></label>
        <label>Statement CSV <input type="file" accept=".csv,text/csv"
          onChange={event => setFile(event.target.files?.[0] ?? null)} required/></label>
        <button disabled={busy}>Post statement</button>
      </form>
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}
    </section>;
}
