import React, { useEffect, useState } from 'react';
import { postJSON } from '../api.js';

export default function FeedbackBar({ comparisonId, names, initial, onSaved }) {
  const [preferred, setPreferred] = useState(initial?.preferred ?? null);
  const [comment, setComment] = useState(initial?.comment ?? '');
  const [saved, setSaved] = useState(initial ?? null);
  const [state, setState] = useState({ busy: false, error: null });

  useEffect(() => {
    setPreferred(initial?.preferred ?? null); setComment(initial?.comment ?? ''); setSaved(initial ?? null);
  }, [comparisonId]); // eslint-disable-line react-hooks/exhaustive-deps

  const options = [['A', `${names.A} is better`], ['tie', 'Tie'], ['B', `${names.B} is better`], ['both_bad', 'Both bad']];

  async function save() {
    setState({ busy: true, error: null });
    try {
      const fb = await postJSON('/api/feedback', { comparison_id: comparisonId, preferred, comment });
      setSaved(fb); onSaved?.(fb); setState({ busy: false, error: null });
    } catch (e) { setState({ busy: false, error: e.message }); }
  }

  const dirty = !saved || saved.preferred !== preferred || (saved.comment ?? '') !== comment.trim();

  return (
    <section className="card feedback">
      <div className="eyebrow">Your verdict</div>
      <div className="choice-row" role="radiogroup" aria-label="Which response is better?">
        {options.map(([v, label]) => (
          <button key={v} role="radio" aria-checked={preferred === v} className={'choice' + (preferred === v ? ' on' : '')}
            onClick={() => setPreferred(v)}>{label}</button>
        ))}
      </div>
      <div className="row">
        <input placeholder="Why? (optional)" value={comment} onChange={e => setComment(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && preferred) save(); }} />
        <button disabled={!preferred || state.busy || !dirty} onClick={save}>{saved && !dirty ? 'Saved' : 'Save feedback'}</button>
      </div>
      {state.error && <p className="error">{state.error}</p>}
      {saved && !dirty && saved.agrees_with_judge != null && (
        <p className="muted small">{saved.agrees_with_judge ? 'You agree with the judge.' : 'You disagree with the judge. Noted.'}</p>
      )}
    </section>
  );
}
