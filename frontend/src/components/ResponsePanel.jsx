import React, { useState } from 'react';
import Markdown from './Markdown.jsx';
import { fmt } from '../api.js';

// [key, label, formatter, which is better]
const METRICS = [
  ['ttft_ms', 'Time to first token', fmt.secs, 'low'],
  ['latency_ms', 'Total latency', fmt.secs, 'low'],
  ['input_tokens', 'Input tokens', fmt.int, null],
  ['output_tokens', 'Output tokens (incl. reasoning)', fmt.int, null],
  ['reasoning_tokens', '↳ Reasoning tokens', fmt.int, null],
  ['tokens_per_s', 'Output tokens / s', fmt.rate, 'high'],
  ['cost_usd', 'Cost', fmt.usd, 'low'],
  ['finish_reason', 'Finish reason', v => v ?? '—', null],
];

const STATUS = { ok: null, running: 'Streaming…', timeout: 'Timed out', error: 'Error' };

export default function ResponsePanel({ slot, name, price, content, reasoning, response, other, running, winner }) {
  const [raw, setRaw] = useState(false);
  const status = response?.status ?? (running ? 'running' : null);
  const truncated = response?.finish_reason === 'length';
  const thinkingOnly = response && !content && reasoning;

  return (
    <section className={'card panel' + (winner ? ' winner' : '')}>
      <div className="panel-head">
        <div>
          <span className="slot">{slot}</span> <strong>{name}</strong>
          {winner && <span className="badge win">Judge's pick</span>}
          {STATUS[status] && <span className={'badge ' + status}>{STATUS[status]}</span>}
          {truncated && <span className="badge warn">Hit max tokens</span>}
          <div className="muted small">{fmt.price(price)}</div>
        </div>
        {content && <button className="link" onClick={() => setRaw(r => !r)}>{raw ? 'Rendered' : 'Raw'}</button>}
      </div>

      {response?.error && <p className="error">{response.error}</p>}
      {reasoning && (
        <details className="reasoning" open={running && !content}>
          <summary>Reasoning ({reasoning.length.toLocaleString()} chars)</summary>
          <pre>{reasoning}</pre>
        </details>
      )}
      <div className="output">
        {content
          ? raw ? <pre className="raw">{content}</pre> : <Markdown text={content} />
          : <p className="muted">{running ? (reasoning ? 'Thinking…' : 'Waiting for first token…')
              : thinkingOnly ? 'No answer: the model used all its tokens on reasoning. Raise max tokens.' : '—'}</p>}
      </div>

      {response && (
        <table className="metrics">
          <tbody>
            {METRICS.map(([k, label, f, better]) => {
              const v = response[k], o = other?.[k];
              const win = better && v != null && o != null && v !== o && (better === 'low' ? v < o : v > o);
              return <tr key={k}><td>{label}</td><td className={win ? 'better' : ''}>{f(v)}</td></tr>;
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
