import React, {Component, Suspense, lazy} from 'react';
import type {ReactNode} from 'react';
import ReactDOM from 'react-dom/client';
import {BrowserRouter, Route, Routes} from 'react-router-dom';
import App from './App';
import './style.css';

// Mission Control pulls in three.js; load it only when someone opens /mission.
const MissionApp = lazy(() => import('./mission/MissionApp'));

class MissionErrorBoundary extends Component<{children: ReactNode}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() { return {failed: true}; }
  render() {
    if (!this.state.failed) return this.props.children;
    return <div style={{minHeight: '100vh', background: '#0a0b0d', color: '#fff', padding: 32, fontFamily: 'sans-serif'}}>
      <h1>Mission Control could not load</h1>
      <p>Reload the page. If the problem continues, restart the frontend and check the browser console for the error.</p>
      <button onClick={() => window.location.reload()}>Reload</button>{' '}<a href="/" style={{color: '#c6f45e'}}>Return to dashboard</a>
    </div>;
  }
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/mission/*" element={<MissionErrorBoundary><Suspense fallback={<div style={{minHeight: '100vh', background: '#0a0b0d', color: '#fff', padding: 32}}>Loading Mission Control…</div>}><MissionApp/></Suspense></MissionErrorBoundary>}/>
        <Route path="*" element={<App/>}/>
      </Routes>
    </BrowserRouter>
  </React.StrictMode>,
);
