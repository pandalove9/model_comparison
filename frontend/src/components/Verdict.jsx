import React from 'react';
import { fmt } from '../api.js';

const WEIGHT_LABEL = { high: 'High', medium: 'Med', low: 'Low' };

export default function Verdict({ judgment, names, judgeName }) {
  const r = judgment.result;
  const ws = r.weighted_score;
  const cons = r.consistency;
  const label = w => (w === 'tie' ? 'Tie' : `${names[w]} (${w})`);
  const title = r.winner === 'inconclusive' ? 'Inconclusive' : r.winner === 'tie' ? 'Tie' : `Winner: ${label(r.winner)}`;

  return (
    <section className={'card verdict' + (r.winner === 'inconclusive' ? ' inconclusive' : '')}>
      <div className="verdict-head">
        <div>
          <div className="eyebrow">Judge verdict</div>
          <div className="verdict-winner">{title}</div>
        </div>
        <div className="verdict-meta">
          {cons && (cons.consistent
            ? <span className="badge win">✓ Same verdict in both orders</span>
            : <span className="badge warn">Verdict flipped when the order was swapped</span>)}
          <span className={'badge conf-' + r.confidence}>{r.confidence} confidence</span>
          {ws && <span className="muted small">Weighted score A {ws.A} · B {ws.B}{cons ? ' (avg of both orders)' : ''}</span>}
        </div>
      </div>
      {cons && !cons.consistent && (
        <div className="flip">
          <p>The judge's pick depended on which response it read first. That's position bias, so treat the two answers as close and decide yourself.</p>
          <ul>
            {cons.runs.map((x, i) => (
              <li key={i}><strong>Shown {x.order.join(' then ')}:</strong> {label(x.winner)}, {x.confidence} confidence. <span className="muted">{x.summary}</span></li>
            ))}
          </ul>
        </div>
      )}
      {r.summary && <p className="summary">{r.summary}</p>}
      {r.rationale && <p className="muted">{r.rationale}</p>}
      {cons && !cons.consistent && <p className="muted small">The rubric scores below are from the first order (A shown first).</p>}

      <div className="table-wrap">
        <table className="rubrics">
          <thead>
            <tr><th>Rubric</th><th>Weight</th><th className="num">A</th><th className="num">B</th><th>Notes</th></tr>
          </thead>
          <tbody>
            {r.rubrics.map((x, i) => (
              <tr key={i}>
                <td>
                  <strong>{x.name}</strong>
                  {x.source === 'user' && <span className="badge user">yours</span>}
                  {x.why_relevant && <div className="muted small">{x.why_relevant}</div>}
                </td>
                <td>{WEIGHT_LABEL[x.weight]}</td>
                <td className={'num' + (x.score_a > x.score_b ? ' better' : '')}>{x.score_a ?? '—'}</td>
                <td className={'num' + (x.score_b > x.score_a ? ' better' : '')}>{x.score_b ?? '—'}</td>
                <td className="small">{x.comment}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        Judged by {judgeName}{cons ? ' twice (both orders)' : ''} · {fmt.secs(judgment.latency_ms)} · {fmt.usd(judgment.cost_usd)} ·
        {cons ? ' responses were anonymised' : ' responses were anonymised and shown in random order'}
      </p>
    </section>
  );
}
