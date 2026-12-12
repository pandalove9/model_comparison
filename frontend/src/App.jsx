import React, { useEffect, useState } from 'react';
import { getJSON, store } from './api.js';
import ComparePage from './components/ComparePage.jsx';
import HistoryPage from './components/HistoryPage.jsx';

export default function App() {
  const [config, setConfig] = useState(null);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState(store.get('tab', 'compare'));

  useEffect(() => { getJSON('/api/config').then(setConfig).catch(e => setError(e.message)); }, []);
  const go = t => { setTab(t); store.set('tab', t); };

  return (
    <main>
      <header className="topbar">
        <h1>Model Comparison</h1>
        <nav className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === 'compare'} className={tab === 'compare' ? 'on' : ''} onClick={() => go('compare')}>Compare</button>
          <button role="tab" aria-selected={tab === 'history'} className={tab === 'history' ? 'on' : ''} onClick={() => go('history')}>Feedback &amp; history</button>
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
