import React, { useEffect, useMemo, useState } from 'react';
import { fmt, getJSON } from '../api.js';
import ResponsePanel from './ResponsePanel.jsx';
import Verdict from './Verdict.jsx';
import FeedbackBar from './FeedbackBar.jsx';

const PICK = { A: 'A', B: 'B', tie: 'Tie', both_bad: 'Both bad', inconclusive: 'Inconclusive' };

function withRate(r) {
  return r && { ...r, tokens_per_s: r.output_tokens && r.latency_ms ? r.output_tokens / (r.latency_ms / 1000) : null };
}

function Detail({ id, byId, onChanged, onClose }) {
  const [c, setC] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => { setC(null); getJSON(`/api/comparisons/${id}`).then(setC).catch(e => setError(e.message)); }, [id]);
  if (error) return <p className="error card">{error}</p>;
  if (!c) return <p className="muted">Loading…</p>;

  const name = m => byId[m]?.name ?? m;
  const names = { A: name(c.model_a), B: name(c.model_b) };
  const j = c.judgments[0];
  return (
    <div className="detail">
      <div className="actions left"><button className="ghost" onClick={onClose}>← Back to list</button>
        <span className="muted small">{fmt.time(c.created_at)} · max tokens {c.params.max_tokens} · temp {c.params.temperature} · timeout {c.params.timeout_s}s</span></div>
      <section className="card">
        <div className="eyebrow">Prompt</div>
        {c.system_prompt && <pre className="raw muted">[system] {c.system_prompt}</pre>}
        <pre className="raw">{c.prompt}</pre>
      </section>
      <div className="panels">
        {['A', 'B'].map(s => {
          const r = c.responses[s];
          return <ResponsePanel key={s} slot={s} name={names[s]} price={byId[r.model]?.pricing} content={r.content}
            reasoning={r.reasoning} response={withRate(r)} other={withRate(c.responses[s === 'A' ? 'B' : 'A'])}
            winner={j?.winner === s} />;
        })}
      </div>
      {j && <Verdict judgment={j} names={names} judgeName={name(j.judge_model)} />}
      {c.judgments.length > 1 && <p className="muted small">{c.judgments.length - 1} earlier judgment(s) also stored.</p>}
      <FeedbackBar comparisonId={c.id} names={names} initial={c.feedback} onSaved={onChanged} />
    </div>
  );
}

export default function HistoryPage({ config }) {
  const byId = useMemo(() => Object.fromEntries(config.models.map(m => [m.id, m])), [config]);
  const name = m => byId[m]?.name ?? m;
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('all');
  const [open, setOpen] = useState(null);

  const load = () => getJSON('/api/history').then(setRows).catch(e => setError(e.message));
  useEffect(() => { load(); }, []);

  const shown = useMemo(() => (rows || []).filter(r => {
    const text = `${r.prompt} ${r.model_a} ${r.model_b} ${name(r.model_a)} ${name(r.model_b)} ${r.comment ?? ''}`.toLowerCase();
    if (q && !text.includes(q.toLowerCase())) return false;
    if (filter === 'agree') return r.agrees_with_judge === 1;
    if (filter === 'disagree') return r.agrees_with_judge === 0;
    if (filter === 'feedback') return !!r.preferred;
    if (filter === 'no_feedback') return !r.preferred;
    return true;
  }), [rows, q, filter]); // eslint-disable-line react-hooks/exhaustive-deps

  if (open) return <Detail id={open} byId={byId} onChanged={load} onClose={() => { setOpen(null); load(); }} />;
  if (error) return <p className="error card">{error}</p>;
  if (!rows) return <p className="muted">Loading…</p>;

  const judged = rows.filter(r => r.judge_winner).length;
  const withFb = rows.filter(r => r.preferred).length;
  const comparable = rows.filter(r => r.agrees_with_judge != null);
  const agreeRate = comparable.length ? Math.round(100 * comparable.filter(r => r.agrees_with_judge).length / comparable.length) : null;

  return (
    <>
      <div className="stats">
        <div className="stat"><div className="stat-v">{rows.length}</div><div className="muted small">comparisons</div></div>
        <div className="stat"><div className="stat-v">{judged}</div><div className="muted small">judged</div></div>
        <div className="stat"><div className="stat-v">{withFb}</div><div className="muted small">with feedback</div></div>
        <div className="stat"><div className="stat-v">{agreeRate == null ? '—' : agreeRate + '%'}</div>
          <div className="muted small">human–judge agreement{comparable.length ? ` (n=${comparable.length})` : ''}</div></div>
      </div>

      <div className="toolbar">
        <input placeholder="Search prompt, model or comment" value={q} onChange={e => setQ(e.target.value)} />
        <select value={filter} onChange={e => setFilter(e.target.value)} aria-label="Filter">
          <option value="all">All</option>
          <option value="feedback">With feedback</option>
          <option value="no_feedback">Without feedback</option>
          <option value="agree">Agrees with judge</option>
          <option value="disagree">Disagrees with judge</option>
        </select>
        <a className="button ghost" href="/api/export.jsonl" download>Export JSONL</a>
      </div>
      <p className="muted small">Data is stored in SQLite on the app's disk and is cleared on redeploy.</p>

      {shown.length === 0 ? <p className="muted">No comparisons yet.</p> : (
        <div className="table-wrap card flush">
          <table className="history">
            <thead>
              <tr><th>When</th><th>Prompt</th><th>A</th><th>B</th><th>Judge pick</th><th>User pick</th><th>Agree</th><th className="num">Cost</th></tr>
            </thead>
            <tbody>
              {shown.map(r => (
                <tr key={r.id} onClick={() => setOpen(r.id)} tabIndex={0} onKeyDown={e => e.key === 'Enter' && setOpen(r.id)}>
                  <td className="nowrap small">{fmt.time(r.created_at)}</td>
                  <td className="prompt-cell" title={r.prompt}>{r.prompt}</td>
                  <td className="small">{name(r.model_a)}</td>
                  <td className="small">{name(r.model_b)}</td>
                  <td>{r.judge_winner ? PICK[r.judge_winner] : <span className="muted">—</span>}</td>
                  <td>{r.preferred ? PICK[r.preferred] : <span className="muted">—</span>}
                    {r.comment && <div className="muted small clip" title={r.comment}>{r.comment}</div>}</td>
                  <td>{r.agrees_with_judge == null ? <span className="muted">—</span> : r.agrees_with_judge ? '✓' : '✗'}</td>
                  <td className="num small">{fmt.usd(r.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
