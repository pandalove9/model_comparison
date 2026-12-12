import React, { useEffect, useState } from 'react';
import { getJSON, postJSON, store } from './api.js';
import ComparePage from './components/ComparePage.jsx';
import HistoryPage from './components/HistoryPage.jsx';
import Login from './components/Login.jsx';

export default function App() {
  const [session, setSession] = useState(null); // { required, authenticated }
  const [config, setConfig] = useState(null);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState(store.get('tab', 'compare'));

  const checkSession = () => getJSON('/api/session').then(setSession).catch(e => setError(e.message));

  useEffect(() => {
    checkSession();
    const expired = () => setSession(s => (s ? { ...s, authenticated: false } : s));
    window.addEventListener('auth-required', expired);
    return () => window.removeEventListener('auth-required', expired);
  }, []);

  const authed = session?.authenticated;
  useEffect(() => {
    if (authed && !config) getJSON('/api/config').then(setConfig).catch(e => setError(e.message));
  }, [authed]);

  const go = t => { setTab(t); store.set('tab', t); };
  const logout = () => postJSON('/api/logout', {}).finally(() => setSession(s => ({ ...s, authenticated: false })));

  if (session && !authed) return <main><Login onDone={checkSession} /></main>;

  return (
    <main>
      <header className="topbar">
        <h1>Model Comparison</h1>
        <nav className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === 'compare'} className={tab === 'compare' ? 'on' : ''} onClick={() => go('compare')}>Compare</button>
          <button role="tab" aria-selected={tab === 'history'} className={tab === 'history' ? 'on' : ''} onClick={() => go('history')}>Feedback &amp; history</button>
          {session?.required && <button onClick={logout}>Log out</button>}
        </nav>
      </header>
      {error && <p className="error card">Could not load config: {error}</p>}
      {!config && !error && <p className="muted">Loading…</p>}
      {config && (
        <>
          {/* Keep Compare mounted so an in-flight run survives a tab switch. */}
          <div hidden={tab !== 'compare'}><ComparePage config={config} /></div>
          {tab === 'history' && <HistoryPage config={config} />}
        </>
      )}
    </main>
  );
}
