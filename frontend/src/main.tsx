import React, {Suspense, lazy} from 'react';
import ReactDOM from 'react-dom/client';
import {BrowserRouter, Route, Routes} from 'react-router-dom';
import App from './App';
import './style.css';

// Mission Control pulls in three.js; load it only when someone opens /mission.
const MissionApp = lazy(() => import('./mission/MissionApp'));

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/mission/*" element={<Suspense fallback={<div style={{minHeight: '100vh', background: '#0a0b0d'}}/>}><MissionApp/></Suspense>}/>
        <Route path="*" element={<App/>}/>
      </Routes>
    </BrowserRouter>
  </React.StrictMode>,
);
