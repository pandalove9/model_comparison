import React, { useMemo, useRef, useState } from 'react';
import { postJSON, store, streamCompare } from '../api.js';
import ResponsePanel from './ResponsePanel.jsx';
import Verdict from './Verdict.jsx';
import FeedbackBar from './FeedbackBar.jsx';

export function ModelSelect({ id, models, value, onChange }) {
  const groups = useMemo(() => {
    const g = {};
    for (const m of models) (g[m.family || 'other'] ||= []).push(m);
    return Object.entries(g);
  }, [models]);
  return (
    <select id={id} value={value} onChange={e => onChange(e.target.value)}>
      {groups.map(([fam, ms]) => (
        <optgroup key={fam} label={fam}>
          {ms.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
        </optgroup>
      ))}
    </select>
  );
}

const emptySlot = () => ({ content: '', reasoning: '', response: null });

export default function ComparePage({ config }) {
  const { models, defaults: d } = config;
  const byId = useMemo(() => Object.fromEntries(models.map(m => [m.id, m])), [models]);
  const pick = (key, fallback) => { const v = store.get(key); return v && byId[v] ? v : (byId[fallback] ? fallback : models[0]?.id); };

  const [prompt, setPrompt] = useState('');
  const [system, setSystem] = useState('');
  const [modelA, setModelA] = useState(() => pick('modelA', d.model_a));
  const [modelB, setModelB] = useState(() => pick('modelB', d.model_b));
  const [judgeModel, setJudgeModel] = useState(() => pick('judgeModel', d.judge_model));
  const [dims, setDims] = useState('');
  const [swapCheck, setSwapCheck] = useState(() => store.get('swapCheck', false));
  const [scenario, setScenario] = useState('');
  const [maxTokens, setMaxTokens] = useState(() => store.get('maxTokens', d.max_tokens));
  const [temperature, setTemperature] = useState(() => store.get('temperature', d.temperature));
  const [timeoutS, setTimeoutS] = useState(() => store.get('timeoutS', d.timeout_s));

  const [run, setRun] = useState(null);         // {status, slots, comparisonId, error, models}
  const [judgment, setJudgment] = useState({ status: 'idle' });
  const controller = useRef(null);
  const bufs = useRef(null);
  const raf = useRef(null);

  const persist = (setter, key) => v => { setter(v); store.set(key, v); };
  const name = id => byId[id]?.name ?? id;
  const scenarios = config.scenarios || [];

  function loadScenario(id) {
    setScenario(id);
    const s = scenarios.find(x => x.id === id);  // "Write my own prompt" (id '') clears the fields
    setSystem((s?.system_prompt || '').trim());
    setPrompt((s?.prompt || '').trim());
    setDims(s?.dimensions || '');
  }

  function flush() {
    raf.current = null;
    setRun(r => r && ({ ...r, slots: {
      A: { ...r.slots.A, ...bufs.current.A }, B: { ...r.slots.B, ...bufs.current.B } } }));
  }

  async function runJudge(cid) {
    setJudgment({ status: 'running', model: judgeModel, swap: swapCheck });
    try {
      const j = await postJSON('/api/judge', { comparison_id: cid, judge_model: judgeModel, user_dimensions: dims, swap_check: swapCheck });
      setJudgment({ status: 'done', data: j });
    } catch (e) {
      setJudgment({ status: 'error', error: e.message });
    }
  }

  async function start() {
    if (controller.current) { controller.current.abort(); return; }  // button doubles as Stop
    if (!prompt.trim()) return;
    const ctrl = new AbortController();
    controller.current = ctrl;
    bufs.current = { A: { content: '', reasoning: '' }, B: { content: '', reasoning: '' } };
    setRun({ status: 'running', slots: { A: emptySlot(), B: emptySlot() }, comparisonId: null, error: null,
             models: { A: modelA, B: modelB } });
    setJudgment({ status: 'idle' });

    let cid = null;
    try {
      await streamCompare(
        { prompt, system_prompt: system, model_a: modelA, model_b: modelB,
          max_tokens: +maxTokens || undefined, temperature: +temperature, timeout_s: +timeoutS || undefined },
        ctrl.signal,
        ev => {
          if (ev.type === 'content' || ev.type === 'reasoning') {
            bufs.current[ev.slot][ev.type] += ev.text;
            raf.current ??= requestAnimationFrame(flush);   // batch token updates per frame
          } else if (ev.type === 'done') {
            setRun(r => ({ ...r, slots: { ...r.slots, [ev.slot]: { ...r.slots[ev.slot], ...bufs.current[ev.slot], response: ev.response } } }));
          } else if (ev.type === 'saved') {
            cid = ev.comparison_id;
          }
        });
      flush();
      setRun(r => ({ ...r, status: 'done', comparisonId: cid }));
    } catch (e) {
      flush();
      setRun(r => ({ ...r, status: e.name === 'AbortError' ? 'stopped' : 'error', error: e.name === 'AbortError' ? null : e.message }));
    } finally {
      controller.current = null;
    }
  }

  const running = run?.status === 'running';
  const names = run ? { A: name(run.models.A), B: name(run.models.B) } : null;
  const judgeFamily = byId[judgeModel]?.family;
  const sameFamily = !!run && !!judgeFamily && ['A', 'B'].some(s => byId[run.models[s]]?.family === judgeFamily);
  const canJudge = run?.comparisonId && run.slots.A.content && run.slots.B.content && judgment.status !== 'running';

  return (
    <>
      <section className="card form">
        {scenarios.length > 0 && (
          <div className="scenario-row">
            <label htmlFor="scenario">Sample scenario</label>
            <select id="scenario" value={scenario} onChange={e => loadScenario(e.target.value)}>
              <option value="">Write my own prompt…</option>
              {scenarios.map(s => <option key={s.id} value={s.id}>{s.title}</option>)}
            </select>
            {scenario && <div className="muted small">Filled in the system prompt, prompt and judge dimensions. Edit freely.</div>}
          </div>
        )}
        <details className="sub top" open={!!system || undefined}>
          <summary>System prompt {system && '(set)'}</summary>
          <textarea rows={2} value={system} onChange={e => setSystem(e.target.value)} placeholder="Optional, sent to both models" />
        </details>
        <label htmlFor="prompt">Prompt</label>
        <textarea id="prompt" rows={5} value={prompt} placeholder="Ask both models the same thing…"
          onChange={e => setPrompt(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) start(); }} />

        <div className="grid3">
          <div>
            <label htmlFor="modelA">Model A</label>
            <ModelSelect id="modelA" models={models} value={modelA} onChange={persist(setModelA, 'modelA')} />
          </div>
          <button className="ghost swap" title="Swap A and B" aria-label="Swap models"
            onClick={() => { persist(setModelA, 'modelA')(modelB); persist(setModelB, 'modelB')(modelA); }}>⇄</button>
          <div>
            <label htmlFor="modelB">Model B</label>
            <ModelSelect id="modelB" models={models} value={modelB} onChange={persist(setModelB, 'modelB')} />
          </div>
        </div>

        <details className="sub">
          <summary>Advanced</summary>
          <div className="grid3 tight">
            <div><label htmlFor="mt">Max tokens</label>
              <input id="mt" type="number" min="1" max={d.max_tokens_limit} value={maxTokens} onChange={e => persist(setMaxTokens, 'maxTokens')(e.target.value)} /></div>
            <div><label htmlFor="temp">Temperature</label>
              <input id="temp" type="number" min="0" max="2" step="0.1" value={temperature} onChange={e => persist(setTemperature, 'temperature')(e.target.value)} /></div>
            <div><label htmlFor="to">Timeout per model (s)</label>
              <input id="to" type="number" min="5" max={d.max_timeout_s} value={timeoutS} onChange={e => persist(setTimeoutS, 'timeoutS')(e.target.value)} /></div>
          </div>
        </details>

        <div className="actions">
          <span className="muted small">⌘/Ctrl + Enter to run</span>
          <button className={running ? 'danger' : ''} disabled={!running && !prompt.trim()} onClick={start}>
            {running ? 'Stop' : 'Compare'}
          </button>
        </div>
      </section>

      {run?.error && <p className="error card">{run.error}</p>}

      {run && (
        <>
          <div className="panels">
            {['A', 'B'].map(s => (
              <ResponsePanel key={s} slot={s} name={names[s]} price={byId[run.models[s]]?.pricing}
                {...run.slots[s]} other={run.slots[s === 'A' ? 'B' : 'A'].response}
                running={running && !run.slots[s].response}
                winner={judgment.status === 'done' && judgment.data.winner === s} />
            ))}
          </div>

          {run.status === 'done' && run.comparisonId && (
            <section className="card judge-bar">
              <div className="eyebrow">LLM judge</div>
              <div className="judge-row">
                <div>
                  <label htmlFor="judgeModel">Judge model</label>
                  <ModelSelect id="judgeModel" models={models} value={judgeModel} onChange={persist(setJudgeModel, 'judgeModel')} />
                </div>
                <div className="grow">
                  <label htmlFor="dims">Extra dimensions to evaluate (optional)</label>
                  <input id="dims" value={dims} onChange={e => setDims(e.target.value)}
                    placeholder="e.g. tone for executives; includes test cases"
                    onKeyDown={e => { if (e.key === 'Enter' && canJudge) runJudge(run.comparisonId); }} />
                </div>
                <button disabled={!canJudge} onClick={() => runJudge(run.comparisonId)}>
                  {judgment.status === 'running' ? 'Judging…' : judgment.status === 'done' ? 'Re-judge' : 'Judge'}
                </button>
              </div>
              <div className="muted small">The judge picks relevant rubrics itself and always adds yours. Separate with ;</div>
              <label className="check swap-check">
                <input type="checkbox" checked={swapCheck} onChange={e => persist(setSwapCheck, 'swapCheck')(e.target.checked)} />
                <span>Swap check: judge twice with the response order swapped, to catch position bias <span className="muted">(2× judge cost)</span></span>
              </label>
              {sameFamily && <div className="warn small">The judge is from the same family as one of the models, so it may favour that model.</div>}
              {!(run.slots.A.content && run.slots.B.content) && (
                <div className="warn small">Both models need an answer before judging.</div>
              )}
            </section>
          )}
          {judgment.status === 'running' && (
            <section className="card verdict pending" role="status" aria-live="polite">
              <span className="spinner" aria-hidden="true" />
              {judgment.swap ? `Judging twice with ${name(judgment.model)} (both orders, in parallel)…` : `Judging with ${name(judgment.model)}…`} this usually takes 15–60 s.
            </section>
          )}
          {judgment.status === 'done' && <Verdict judgment={judgment.data} names={names} judgeName={name(judgment.data.judge_model)} />}
          {judgment.status === 'error' && <p className="error card">{judgment.error}</p>}

          {run.comparisonId && <FeedbackBar comparisonId={run.comparisonId} names={names} />}
          {run.status === 'stopped' && <p className="muted">Stopped. Stopped runs aren't saved.</p>}
        </>
      )}
    </>
  );
}
