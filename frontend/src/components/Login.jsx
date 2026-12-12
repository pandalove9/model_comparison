import React, { useState } from 'react';
import { postJSON } from '../api.js';

export default function Login({ onDone }) {
  const [passphrase, setPassphrase] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async e => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await postJSON('/api/login', { passphrase });
      onDone();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <form className="card login" onSubmit={submit}>
      <h1>Model Comparison</h1>
      <p className="muted">Enter the passphrase to continue.</p>
      <input type="password" autoFocus autoComplete="current-password" aria-label="Passphrase"
        value={passphrase} onChange={e => setPassphrase(e.target.value)} />
      {error && <p className="error">{error}</p>}
      <button type="submit" disabled={busy || !passphrase}>{busy ? 'Checking…' : 'Continue'}</button>
    </form>
  );
}
