function errorText(data, status) {
  const d = data?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map(e => e.msg).join('; ');
  return `HTTP ${status}`;
}

/** Any 401 from the API means the session expired: tell App to show the login screen. */
function check401(r) {
  if (r.status === 401) window.dispatchEvent(new Event('auth-required'));
}

export async function getJSON(url) {
  const r = await fetch(url);
  check401(r);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(errorText(data, r.status));
  return data;
}

export async function postJSON(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  check401(r);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(errorText(data, r.status));
  return data;
}

/** POST /api/compare and call onEvent for every server-sent event. */
export async function streamCompare(body, signal, onEvent) {
  const res = await fetch('/api/compare', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  });
  check401(res);
  if (!res.ok) throw new Error(errorText(await res.json().catch(() => ({})), res.status));
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    const lines = buf.split('\n');
    buf = lines.pop();
    for (const line of lines) {
      if (line.startsWith('data:')) onEvent(JSON.parse(line.slice(5)));
    }
  }
}

export const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
};

export const fmt = {
  secs: v => (v == null ? '—' : (v / 1000).toFixed(2) + ' s'),
  int: v => (v == null ? '—' : v.toLocaleString()),
  usd: v => (v == null ? 'n/a' : v < 0.01 ? '$' + v.toFixed(5) : '$' + v.toFixed(4)),
  rate: v => (v == null ? '—' : v.toFixed(1)),
  price: p => (p ? `$${p.input} / $${p.output} per 1M` : 'no price configured'),
  time: iso => new Date(iso).toLocaleString(),
};
