// Data access for the DVS workspace, including the phone's outbox.
//
// Records made without signal wait in localStorage and are sent when the network
// returns. The outbox holds card ids and counts, never owners' names. Each record
// carries a key made on the phone, so sending it twice can't count it twice.
import { useCallback, useEffect, useRef, useState } from 'react';
import { API } from '../../config';

export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`);
export const zwToday = () => new Date(Date.now() + 2 * 3600e3).toISOString().slice(0, 10);

const cache = new Map();   // last good answer per path, this session only
export const clearCache = () => cache.clear();

export async function call(token, path, { method = 'GET', body, form } = {}) {
  let r;
  try {
    r = await fetch(`${API}${path}`, {
      method,
      headers: { Authorization: `Bearer ${token}`, ...(form ? {} : { 'Content-Type': 'application/json' }) },
      body: form || (method === 'GET' ? undefined : JSON.stringify(body || {})),
    });
  } catch {
    throw Object.assign(new Error('No signal. Nothing was sent.'), { offline: true });
  }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(d.error || 'Something went wrong. Try again.'), { status: r.status, data: d });
  return d;
}

/** GET with reload. Without signal it keeps showing the last answer, marked stale. */
export function useData(token, path) {
  const [s, set] = useState(() => ({ data: path ? cache.get(token + path) : null, error: '', stale: false }));
  const latest = useRef(path);
  latest.current = path;
  const reload = useCallback(async () => {
    if (!path) return;
    try {
      const data = await call(token, path);
      cache.set(token + path, data);
      if (latest.current === path) set({ data, error: '', stale: false });
    } catch (e) {
      const kept = cache.get(token + path);
      if (latest.current === path) set({ data: e.offline ? kept : null, error: e.offline && kept ? '' : e.message, stale: !!kept });
    }
  }, [token, path]);
  useEffect(() => { set({ data: path ? cache.get(token + path) : null, error: '', stale: false }); reload(); }, [token, path, reload]);
  return { ...s, reload };
}

export async function preload(token, paths) {
  for (const p of paths) {
    try { cache.set(token + p, await call(token, p)); } catch { return; }
  }
}

export function useOutbox(token, userId) {
  const store = `pfuma-dvs-outbox-${userId}`;
  const read = useCallback(() => { try { return JSON.parse(localStorage.getItem(store)) || []; } catch { return []; } }, [store]);
  const [items, setItems] = useState(read);
  const [sentAt, setSentAt] = useState(0);      // changes after each delivery, so screens reload
  const busy = useRef(false);
  const save = useCallback((list) => { localStorage.setItem(store, JSON.stringify(list)); setItems(list); }, [store]);

  const flush = useCallback(async () => {
    if (busy.current) return;
    busy.current = true;
    try {
      for (const it of read().filter(x => !x.error)) {
        try {
          await call(token, it.path, { method: 'POST', body: it.body });
          save(read().filter(x => x.key !== it.key));
          setSentAt(Date.now());
        } catch (e) {
          if (e.offline || e.status === 401 || e.status === 429 || e.status >= 500) break;   // try again later
          save(read().map(x => (x.key === it.key ? { ...x, error: e.message } : x)));
        }
      }
    } finally { busy.current = false; }
  }, [read, save, token]);

  useEffect(() => {
    flush();
    const t = setInterval(flush, 15000);
    window.addEventListener('online', flush);
    return () => { clearInterval(t); window.removeEventListener('online', flush); };
  }, [flush]);

  /** Sends now if there is signal, otherwise keeps it on the phone. */
  const send = useCallback(async (path, body, label) => {
    try {
      const d = await call(token, path, { method: 'POST', body });
      setSentAt(Date.now());
      return { sent: true, data: d };
    } catch (e) {
      if (!e.offline) throw e;
      save([...read(), { key: body.client_key, path, body, label, savedAt: new Date().toISOString() }]);
      return { sent: false, key: body.client_key };
    }
  }, [read, save, token]);
  const remove = (key) => save(read().filter(x => x.key !== key));
  return { items, send, remove, flush, sentAt };
}

// ── words and numbers ──
const T = { timeZone: 'Africa/Harare' };
export const num = (n) => (n === null || n === undefined ? '–' : Number(n).toLocaleString('en-US'));
export const fmtDate = (d) => (d ? new Date(d.length > 10 ? d : `${d}T12:00:00Z`).toLocaleDateString('en-GB', { ...T, day: 'numeric', month: 'short', year: 'numeric' }) : '–');
export const fmtDay = (d) => (d ? new Date(d.length > 10 ? d : `${d}T12:00:00Z`).toLocaleDateString('en-GB', { ...T, day: 'numeric', month: 'short' }) : '–');
export const fmtTime = (d) => (d ? new Date(d).toLocaleString('en-GB', { ...T, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '–');
export const monthName = (m, long = true) => (m ? new Date(`${m}-15T12:00:00Z`).toLocaleDateString('en-GB', { ...T, month: long ? 'long' : 'short', ...(long ? { year: 'numeric' } : {}) }) : '');
export const until = (d) => {
  const h = (new Date(d) - Date.now()) / 3600e3, a = Math.abs(h);
  const t = a < 1 ? `${Math.max(1, Math.round(a * 60))} min` : a < 48 ? `${Math.round(a)} hours` : `${Math.round(a / 24)} days`;
  return h < 0 ? `${t} late` : `${t} left`;
};
export const took = (a, b) => {
  const m = Math.round((new Date(b) - new Date(a)) / 60000);
  return m < 1 ? 'under a minute' : m < 90 ? `${m} minutes` : m < 2880 ? `${Math.round(m / 60)} hours` : `${Math.round(m / 1440)} days`;
};
export const RETURN_WORDS = { validated: ['Validated', 'healthy'], submitted: ['To validate', 'review'], returned: ['Sent back', 'sick'], missing: ['Not sent', 'sick'], open: ['Month still open', 'neutral'] };
export const FORM_WORDS = { due: ['Form 002 due', 'review'], submitted: ['Form to validate', 'review'], returned: ['Form sent back', 'sick'], validated: ['Form validated', 'healthy'] };
export const MOVE_WORDS = { moved_in: 'Moved in', birth: 'Born', moved_out: 'Moved out', death_disease: 'Died, disease', death_starvation: 'Died, starvation', slaughter: 'Slaughtered' };

export function downloadCsv(name, rows) {
  // A leading = + - @ would run as a formula in Excel, so text gets a quote in front.
  const cell = (v) => {
    let s = v === null || v === undefined ? '' : String(v);
    if (typeof v === 'string' && /^[=+\-@\t\r]/.test(s)) s = `'${s}`;
    return `"${s.replace(/"/g, '""')}"`;
  };
  const url = URL.createObjectURL(new Blob(['\ufeff' + rows.map(r => r.map(cell).join(',')).join('\r\n')], { type: 'text/csv' }));
  const a = Object.assign(document.createElement('a'), { href: url, download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
