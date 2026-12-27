// One record for many animals: describe the job once, choose the animals, check, save.
//
// Without signal the exact job stays on this device and is sent again unchanged, with
// the same key, so the server can tell a retry from a new job. It holds animal ids and
// the job's details, never names or phone numbers.
import React, { useMemo, useRef, useState } from 'react';
import { HEALTH_PROTOCOLS } from '../HealthManagement/healthData';
import { Button, cx } from '../ui';
import { Sheet, Field, Notice, Facts, useAction, input } from '../DVS/parts';
import { call, newKey, zwToday, fmtDate, num } from '../DVS/lib';

const KINDS = [['dipping', 'Dipping'], ['vaccination', 'Vaccination'], ['treatment', 'Treatment'], ['other', 'Other']];
const OTHER = 'Another vaccine';
const plural = (n) => `${num(n)} animal${n === 1 ? '' : 's'}`;
const addDays = (day, n) => { const d = new Date(`${day}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
const dayOf = (v) => { const d = new Date(v || ''); return Number.isNaN(d.getTime()) ? null : d; };

const slot = (userId) => `pfuma-herd-job-${userId}`;
export const unsentJob = (userId) => { try { return JSON.parse(localStorage.getItem(slot(userId))); } catch { return null; } };
const names = (list, n = 30) => list.slice(0, n).map(a => (a.tagId ? `${a.name} (${a.tagId})` : a.name)).join(', ') + (list.length > n ? ` and ${num(list.length - n)} more` : '');

const GroupRecord = ({ animals, userId, token, onClose, onSaved }) => {
  const [unsent, setUnsent] = useState(() => unsentJob(userId));
  const [checking, setChecking] = useState(false);
  const herd = useMemo(() => animals.filter(a => a.marketplaceStatus !== 'sold' && !a.theftReport)
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })), [animals]);
  const species = useMemo(() => ['Cattle', 'Goat', 'Sheep', 'Pig'].filter(s => herd.some(a => a.species === s)), [herd]);
  const [sp, setSp] = useState(species[0] || 'Cattle');
  const [kind, setKind] = useState('dipping');
  const [vaccine, setVaccine] = useState('');
  const [what, setWhat] = useState('');
  const [f, setF] = useState({ product: '', batch: '', notes: '', day: zwToday(), next: null });
  const [picked, setPicked] = useState(() => new Set());
  const [q, setQ] = useState('');
  const [done, setDone] = useState(null);
  const key = useRef(newKey());
  const act = useAction();
  const set = (k) => (e) => setF(p => ({ ...p, [k]: e.target.value }));

  const vaccines = HEALTH_PROTOCOLS[sp]?.vaccines || [];
  const rule = kind === 'vaccination' ? vaccines.find(v => v.name === vaccine)
    : kind === 'dipping' ? HEALTH_PROTOCOLS[sp]?.dips?.[0] : null;
  const suggested = rule?.intervalDays && f.day ? addDays(f.day, rule.intervalDays) : '';
  const next = f.next === null ? suggested : f.next;
  const eventType = kind === 'dipping' ? 'Dipping' : kind === 'vaccination' && vaccine !== OTHER ? vaccine : what.trim();

  const inSpecies = herd.filter(a => a.species === sp);
  const t = q.trim().toLowerCase();
  const shown = t ? inSpecies.filter(a => `${a.name} ${a.tagId || ''} ${a.rfid || ''} ${a.breed || ''}`.toLowerCase().includes(t)) : inSpecies;
  const chosen = inSpecies.filter(a => picked.has(a.id));
  const left = inSpecies.filter(a => !picked.has(a.id));
  const allShown = shown.length > 0 && shown.every(a => picked.has(a.id));
  const young = rule && f.day ? chosen.filter(a => { const b = dayOf(a.birthDate); return b && (new Date(f.day) - b) / 864e5 < rule.age; }) : [];
  const toggle = (id) => setPicked(p => { const n = new Set(p); if (!n.delete(id)) n.add(id); return n; });
  const toggleAll = () => setPicked(p => { const n = new Set(p); shown.forEach(a => (allShown ? n.delete(a.id) : n.add(a.id))); return n; });

  const hidden = t ? chosen.length - shown.filter(a => picked.has(a.id)).length : 0;

  const send = (body, leftOut) => act.run(async () => {
    try {
      const r = await call(token, '/herd/jobs', { method: 'POST', body });
      localStorage.removeItem(slot(userId)); setUnsent(null);
      setDone({ ...r, left: leftOut });
      onSaved?.();
    } catch (e) {
      if (e.offline || e.status >= 500) { localStorage.setItem(slot(userId), JSON.stringify(body)); setUnsent(body); return; }
      localStorage.removeItem(slot(userId)); setUnsent(null);
      throw e;
    }
  });
  const save = () => send({
      client_key: key.current, kind, event_type: eventType, product: f.product, batch: f.batch, notes: f.notes,
      event_date: f.day, next_due_date: next || null, animal_ids: chosen.map(a => a.id) }, left);

  if (done) return (
    <Sheet title="Saved" onClose={onClose}>
      <Notice tone="green" title={`${done.repeat ? 'Already saved' : 'Saved'} for ${plural(done.animals)}`}>
        {done.event_type}, {fmtDate(done.event_date)}.{done.next_due_date && ` Next: ${fmtDate(done.next_due_date)}.`}
        {done.cases_closed > 0 && ` ${num(done.cases_closed)} overdue vaccination${done.cases_closed === 1 ? '' : 's'} cleared.`}
      </Notice>
      {done.awaiting_vet > 0 && <Notice title={`${plural(done.awaiting_vet)} still blocked from sale`}>A vet must certify the vaccination first.</Notice>}
      {done.left.length > 0 && <div>
        <p className="text-sm font-bold text-gray-900">Left out: {plural(done.left.length)}</p>
        <p className="mt-1 text-sm text-gray-700">{names(done.left)}</p>
      </div>}
      <Button onClick={onClose}>Done</Button>
    </Sheet>
  );

  if (unsent) return (
    <Sheet title="Not sent yet" onClose={onClose}>
      <Notice title={`${unsent.kind === 'dipping' ? 'Dipping' : unsent.event_type} for ${plural(unsent.animal_ids.length)}, ${fmtDate(unsent.event_date)}`}>
        PFUMA got no answer, so this job is kept on this device. Send it when there is signal. If it did arrive the first time, it won't be saved twice.
      </Notice>
      {act.note}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => send(unsent, [])} loading={act.busy} disabled={act.busy}>Send now</Button>
        <Button variant="secondary" disabled={act.busy} onClick={onClose}>Later</Button>
      </div>
      <button className="min-h-10 text-sm font-semibold text-gray-600 underline" disabled={act.busy} onClick={() => { localStorage.removeItem(slot(userId)); key.current = newKey(); setUnsent(null); setChecking(false); }}>Remove it from this device</button>
    </Sheet>
  );

  if (checking) return (
    <Sheet title="Check before saving" onClose={onClose}>
      <p className="pf-display text-2xl text-gray-900">{eventType}, {plural(chosen.length)}</p>
      <Facts cols={1} rows={[['Date done', fmtDate(f.day)], f.product && ['Product', f.product], f.batch && ['Batch', f.batch], ['Next due', next ? fmtDate(next) : 'Not set'], ['Left out', left.length ? plural(left.length) : 'None'], f.notes && ['Notes', f.notes]]} />
      {left.length > 0 && <p className="text-sm text-gray-700">Left out: {names(left)}.</p>}
      {young.length > 0 && <Notice>{plural(young.length)} may be too young: {names(young, 5)}.</Notice>}
      <p className="text-sm text-gray-700">Save only if this was done for every animal chosen. A saved group can't be undone here.</p>
      {act.note}
      <div className="flex flex-wrap gap-2">
        <Button onClick={save} loading={act.busy} disabled={act.busy}>Save for {plural(chosen.length)}</Button>
        <Button variant="secondary" onClick={() => { setChecking(false); act.setError(''); }} disabled={act.busy}>Go back</Button>
      </div>
    </Sheet>
  );

  return (
    <Sheet wide title="Record for many animals" onClose={onClose}>
      <fieldset>
        <legend className="mb-1.5 text-xs font-semibold text-gray-700">What was done</legend>
        <div className="flex flex-wrap gap-2">{KINDS.map(([k, label]) => (
          <button key={k} type="button" aria-pressed={kind === k} onClick={() => { if (k === kind) return; setKind(k); setPicked(new Set()); setF(p => ({ ...p, product: '', batch: '', next: null })); }}
            className={cx('min-h-10 rounded-lg border px-4 text-sm font-semibold', kind === k ? 'border-bark-500 bg-bark-500 text-white' : 'border-bark-500/20 bg-white text-gray-700')}>{label}</button>
        ))}</div>
      </fieldset>

      <div className="grid gap-4 sm:grid-cols-2">
        {species.length > 1 && <Field label="Animals">
          <select className={input} value={sp} onChange={e => { setSp(e.target.value); setVaccine(''); setPicked(new Set()); }}>{species.map(s => <option key={s}>{s}</option>)}</select>
        </Field>}
        {kind === 'vaccination' && <Field label="Vaccine" hint={rule?.notes}>
          <select className={input} value={vaccine} onChange={e => { setVaccine(e.target.value); setF(p => ({ ...p, next: null })); }}>
            <option value="">Choose</option>{vaccines.filter(v => v.type !== 'Protocol').map(v => <option key={v.name}>{v.name}</option>)}<option>{OTHER}</option>
          </select>
        </Field>}
        {(kind === 'treatment' || kind === 'other' || (kind === 'vaccination' && vaccine === OTHER)) && <Field label={kind === 'treatment' ? 'Treatment' : kind === 'other' ? 'What was done' : 'Vaccine name'}>
          <input className={input} maxLength={200} value={what} onChange={e => setWhat(e.target.value)} placeholder={kind === 'treatment' ? 'For example, deworming' : ''} />
        </Field>}
        {kind !== 'other' && <Field label={kind === 'dipping' ? 'Dip chemical' : 'Product (optional)'}><input className={input} maxLength={100} value={f.product} onChange={set('product')} /></Field>}
        {(kind === 'vaccination' || kind === 'treatment') && <Field label="Batch number (optional)"><input className={input} maxLength={60} value={f.batch} onChange={set('batch')} /></Field>}
        <Field label="Date done"><input type="date" className={input} max={zwToday()} value={f.day} onChange={set('day')} /></Field>
        <Field label="Next due (optional)" hint={f.next === null && suggested && rule?.type === 'Recurring' ? rule.notes : undefined}><input type="date" className={input} min={f.day} value={next} onChange={set('next')} /></Field>
        <Field label="Notes (optional)" className="sm:col-span-2"><input className={input} maxLength={300} value={f.notes} onChange={set('notes')} /></Field>
      </div>

      <div>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm font-bold text-gray-900" aria-live="polite">{num(chosen.length)} of {num(inSpecies.length)} chosen{hidden > 0 && `, ${num(hidden)} hidden by the search`}</p>
          <Button size="sm" variant="secondary" onClick={toggleAll} disabled={!shown.length}>{allShown ? 'Clear' : 'Choose all'}{t ? ' found' : ''}</Button>
        </div>
        <input className={input} value={q} onChange={e => setQ(e.target.value)} placeholder="Search by name, ear tag or breed" aria-label="Search animals" />
        <div className="mt-2 max-h-72 overflow-y-auto rounded-lg border border-bark-500/15 divide-y divide-bark-500/10">
          {shown.map(a => (
            <label key={a.id} className="flex min-h-11 cursor-pointer items-center gap-3 px-3 py-2 text-sm hover:bg-bark-50" style={{ contentVisibility: 'auto', containIntrinsicSize: '44px' }}>
              <input type="checkbox" className="h-4 w-4 accent-[#7A3F0B]" checked={picked.has(a.id)} onChange={() => toggle(a.id)} />
              <span className="min-w-0 flex-1 truncate font-semibold text-gray-900">{a.name}</span>
              <span className="text-xs text-gray-600" data-tabular>{a.tagId || 'No tag'}</span>
            </label>
          ))}
          {!shown.length && <p className="p-4 text-sm text-gray-600">No animals found.</p>}
        </div>
      </div>

      {young.length > 0 && <Notice>{plural(young.length)} may be too young for this ({rule.age} days is the usual minimum): {young.slice(0, 3).map(a => a.name).join(', ')}{young.length > 3 && ' and others'}.</Notice>}
      <Button onClick={() => setChecking(true)} disabled={!chosen.length || !eventType || !f.day}>
        {!eventType ? 'Say what was done' : !chosen.length ? 'Choose the animals' : `Check ${plural(chosen.length)}`}
      </Button>
    </Sheet>
  );
};

export default GroupRecord;
