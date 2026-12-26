// Field officer: one dip session, card by card, and the sick-animal report.
// Works without signal; the outbox sends it later.
import React, { useEffect, useMemo, useState } from 'react';
import { Button } from '../ui';
import { useData, newKey, zwToday, num, fmtTime } from './lib';
import { Page, Load, Panel, Field, input, useAction, Notice, Checks } from './parts';

const SIGNS = ['Lame', 'Drooling', 'Mouth blisters', 'Fever', 'Swollen lymph nodes', 'Difficult breathing', 'Skin lumps', 'Red urine', 'Pale gums', 'Nervous signs', 'Diarrhoea', 'Sudden death'];
const EMPTY_CASE = { species: 'Cattle', disease: '', sick: '', deaths: '0', signs: [], more: '', card_id: '', phoned: false };

const caseBody = (c, keyId, savedAt) => ({ client_key: keyId, species: c.species, disease: c.disease, sick: c.sick, deaths: c.deaths, card_id: c.card_id || null,
  signs: [...c.signs, c.more.trim()].filter(Boolean).join(', '), saved_at: savedAt, phoned_at: c.phoned || null });

const CaseFields = ({ c, set, cards, lists }) => {
  const fmd = c.disease === lists.fmd;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Suspected disease"><select className={input} value={c.disease} onChange={e => set({ ...c, disease: e.target.value })}><option value="">Choose</option>{lists.diseases.map(d => <option key={d}>{d}</option>)}</select></Field>
        <Field label="Stock card"><select className={input} value={c.card_id} onChange={e => set({ ...c, card_id: e.target.value })}><option value="">Not known</option>{cards.map(k => <option key={k.id} value={k.id}>{k.card_no}, {k.owner_name}</option>)}</select></Field>
        <Field label="Species"><select className={input} value={c.species} onChange={e => set({ ...c, species: e.target.value })}>{lists.species.map(d => <option key={d}>{d}</option>)}</select></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Sick"><input className={input} type="number" inputMode="numeric" min="0" value={c.sick} onChange={e => set({ ...c, sick: e.target.value })} /></Field>
          <Field label="Dead"><input className={input} type="number" inputMode="numeric" min="0" value={c.deaths} onChange={e => set({ ...c, deaths: e.target.value })} /></Field>
        </div>
      </div>
      <Checks label="What you see" options={SIGNS} value={c.signs} onChange={signs => set({ ...c, signs })} />
      <Field label="Anything else"><input className={input} value={c.more} onChange={e => set({ ...c, more: e.target.value })} /></Field>
      {fmd && (
        <Notice tone="red" title="Stop dipping now">
          <ol className="list-decimal pl-4 space-y-0.5"><li>Keep the herds apart and let no animals leave.</li><li>Phone the district vet.</li><li>Form 002 and a short written report are due within 24 hours.</li></ol>
          <p className="mt-1 text-xs">From the 2021 DVS field manual.</p>
        </Notice>
      )}
      <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm font-semibold text-gray-900">
        <input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" checked={!!c.phoned} onChange={e => set({ ...c, phoned: e.target.checked ? new Date().toISOString() : false })} />I have phoned the district office
      </label>
    </div>
  );
};

// Follows the outbox: a record saved without signal turns to "Received" only once it is delivered.
const Done = ({ result, tank, again, go, outbox }) => {
  const waiting = !result.sent && outbox.items.find(x => x.key === result.key);
  const ref = result.data?.incident_ref || result.data?.ref;
  return (
    <Page title={!waiting ? 'Received' : waiting.error ? 'Not accepted' : 'Saved on this phone'}>
      {waiting?.error ? <Notice tone="red" title="PFUMA did not accept this record">{waiting.error}</Notice>
        : waiting ? <Notice title="Not sent yet: there is no signal">PFUMA will send it when the signal comes back. Keep this phone signed in to the same account. If the case is urgent, phone the district office now.</Notice>
          : <Notice tone="green" title={result.sent ? `The district has it, ${fmtTime(result.data.received_at)}` : 'Signal came back and the district has it'}>
            {ref ? `Disease report ${ref}. Form 002 is now waiting for you.` : 'The records and the monthly return are up to date.'}</Notice>}
      <div className="flex flex-wrap gap-3">
        <Button onClick={() => go('area', tank)}>Open the dip tank</Button>
        {!waiting && (ref || result.sick) && <Button variant="secondary" onClick={() => go('disease')}>Fill form 002</Button>}
        <Button variant="secondary" onClick={again}>Record another</Button>
      </div>
    </Page>
  );
};

const PickTank = ({ token, value, onChange }) => {
  const s = useData(token, '/dvs/area');
  return <Field label="Dip tank"><select className={input} value={value || ''} onChange={e => onChange(Number(e.target.value))}><option value="">Choose</option>{(s.data?.tanks || []).map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>;
};

export default function Record({ token, target, outbox, lists, go }) {
  const [tank, setTank] = useState(target || null);
  const [result, setResult] = useState(null);
  const [round, setRound] = useState(0);
  const s = useData(token, tank ? `/dvs/tanks/${tank}` : null);
  if (result) return <Done result={result} outbox={outbox} tank={tank} go={go} again={() => { setResult(null); setTank(null); setRound(round + 1); }} />;
  return (
    <Page title="Record a dip session">
      <Panel className="pt-5"><PickTank token={token} value={tank} onChange={setTank} /></Panel>
      {tank && <Load state={s}>{d => (d.stopped_reason ? <Notice tone="red" title="Dipping is stopped">{d.stopped_reason}</Notice>
        : <SessionForm key={`${tank}-${round}`} d={d} outbox={outbox} lists={lists} onDone={setResult} />)}</Load>}
    </Page>
  );
}

function SessionForm({ d, outbox, lists, onDone }) {
  const [keys] = useState(() => [newKey(), newKey()]);
  const [heldOn, setHeldOn] = useState(zwToday());
  const [rows, setRows] = useState({});            // card id → { brought, dipped, goats, note }
  const [litres, setLitres] = useState('');
  const [fees, setFees] = useState('');
  const [status, setStatus] = useState('complete');
  const [reason, setReason] = useState('');
  const [sick, setSick] = useState(null);
  const [find, setFind] = useState('');
  const a = useAction();
  const fmd = sick?.disease === lists.fmd;
  const finalStatus = fmd ? 'stopped' : status;
  const patch = (id, p) => setRows(r => ({ ...r, [id]: { ...(r[id] || {}), ...p } }));
  const total = useMemo(() => Object.values(rows).reduce((t, r) => ({ dipped: t.dipped + Number(r.dipped || 0), goats: t.goats + Number(r.goats || 0), owners: t.owners + (Number(r.brought || 0) + Number(r.goats || 0) > 0 ? 1 : 0) }), { dipped: 0, goats: 0, owners: 0 }), [rows]);
  const shown = d.cards.filter(c => !find || `${c.card_no} ${c.owner_name}`.toLowerCase().includes(find.toLowerCase()));

  const save = () => a.run(async () => {
    const savedAt = new Date().toISOString();
    const body = {
      client_key: keys[0], tank_id: d.tank.id, held_on: heldOn, status: finalStatus, saved_at: savedAt, litres_used: litres, fees,
      reason: reason || (fmd ? 'Suspected foot-and-mouth disease' : ''),
      rows: Object.entries(rows).filter(([, r]) => Number(r.brought || 0) || Number(r.goats || 0) || r.note).map(([id, r]) => ({ card_id: Number(id), brought: r.brought || 0, dipped: r.dipped || 0, goats: r.goats || 0, note: r.note })),
      ...(sick ? { incident: caseBody(sick, keys[1], savedAt) } : {}),
    };
    onDone({ sick: !!sick, ...await outbox.send('/dvs/sessions', body, `${d.tank.name}: ${finalStatus === 'cancelled' ? 'session cancelled' : `${total.dipped} cattle dipped`}${sick ? `, ${sick.sick || 0} sick` : ''}`) });
  });

  return (
    <>
      <Panel title="Stock cards" sub="Enter what each owner brought. Dipped follows brought until you change it." flush
        action={<input aria-label="Find a card or owner" placeholder="Find card or owner" className={`${input} !w-44`} value={find} onChange={e => setFind(e.target.value)} />}>
        <ul className="divide-y divide-bark-500/8">
          {shown.map(c => {
            const r = rows[c.id] || {};
            return (
              <li key={c.id} className="px-5 py-3 sm:flex sm:items-center sm:gap-4">
                <div className="min-w-0 flex-1 flex items-center justify-between sm:block">
                  <p className="text-sm font-semibold text-gray-900">{c.card_no} {c.owner_name}</p>
                  <p className="text-xs text-gray-600">{c.cattle} cattle, {c.goats} goats</p>
                </div>
                <div className="mt-2 sm:mt-0 grid grid-cols-[1fr_1fr_1fr_auto] items-end gap-2 sm:w-[22rem]">
                  {[['brought', 'Brought', c.cattle], ['dipped', 'Dipped', Number(r.brought || 0)], ['goats', 'Goats', c.goats]].map(([k, label, max]) => (
                    <Field key={k} label={label}><input className={`${input} !py-2 ${Number(r[k] || 0) > max ? '!border-red-600' : ''}`} type="number" inputMode="numeric" min="0" max={max} value={r[k] ?? ''} aria-label={`${label}, card ${c.card_no}`}
                      onChange={e => patch(c.id, k === 'brought' ? { brought: e.target.value, ...(r.edited ? {} : { dipped: e.target.value }) } : { [k]: e.target.value, ...(k === 'dipped' ? { edited: true } : {}) })} /></Field>
                  ))}
                  <button type="button" onClick={() => patch(c.id, { brought: c.cattle, dipped: c.cattle })} aria-label={`All cattle dipped, card ${c.card_no}`} className="h-10 rounded-lg border border-bark-500/20 px-3 text-xs font-semibold text-bark-600 hover:bg-bark-50">All</button>
                </div>
              </li>
            );
          })}
        </ul>
      </Panel>
      <Panel title="Sick animals" action={<Button size="sm" variant={sick ? 'ghost' : 'secondary'} onClick={() => setSick(sick ? null : EMPTY_CASE)}>{sick ? 'Remove' : 'Report sick animals'}</Button>}>
        {sick ? <CaseFields c={sick} set={setSick} cards={d.cards} lists={lists} /> : <p className="text-sm text-gray-600">None reported at this session.</p>}
      </Panel>
      <Panel title="Session">
        <div className="grid gap-3 grid-cols-2 lg:grid-cols-4">
          <Field label="Date"><input className={input} type="date" max={zwToday()} value={heldOn} onChange={e => setHeldOn(e.target.value)} /></Field>
          <Field label="How it ended"><select className={input} disabled={fmd} value={finalStatus} onChange={e => setStatus(e.target.value)}><option value="complete">Completed</option><option value="stopped">Stopped early</option><option value="cancelled">Cancelled</option></select></Field>
          <Field label="Chemical used, litres" hint={`${num(d.tank.litres)} L in stock`}><input className={input} type="number" inputMode="decimal" step="0.1" min="0" value={litres} onChange={e => setLitres(e.target.value)} /></Field>
          <Field label="Fees collected, US$"><input className={input} type="number" inputMode="decimal" step="0.01" min="0" value={fees} onChange={e => setFees(e.target.value)} /></Field>
          {finalStatus !== 'complete' && <Field label="Reason" className="col-span-2 lg:col-span-4"><input className={input} value={reason} placeholder={fmd ? 'Suspected foot-and-mouth disease' : ''} onChange={e => setReason(e.target.value)} /></Field>}
        </div>
      </Panel>
      {a.note}
      <div className="sticky bottom-3 z-10 mr-16 sm:mr-20 flex items-center justify-between gap-4 rounded-2xl border border-bark-500/15 bg-white px-5 py-3 shadow-lg">
        <p className="text-sm text-gray-700"><b className="text-lg text-gray-900" data-tabular>{num(total.dipped)}</b> cattle dipped, {total.owners} owners</p>
        <Button loading={a.busy} disabled={a.busy} onClick={save}>{finalStatus === 'stopped' ? 'Stop session and send' : 'Save session'}</Button>
      </div>
    </>
  );
}

export function SickReport({ token, target, outbox, lists, go }) {
  const [tank, setTank] = useState(target || null);
  const [c, setC] = useState(EMPTY_CASE);
  const [k, setK] = useState(newKey);
  const [result, setResult] = useState(null);
  const s = useData(token, tank ? `/dvs/tanks/${tank}` : null);
  const a = useAction();
  useEffect(() => { setC(x => ({ ...x, card_id: '' })); }, [tank]);
  if (result) return <Done result={result} outbox={outbox} tank={tank} go={go} again={() => { setResult(null); setC(EMPTY_CASE); setK(newKey()); }} />;
  return (
    <Page title="Report sick animals">
      <Panel className="pt-5"><div className="space-y-4">
        <PickTank token={token} value={tank} onChange={setTank} />
        {tank && <CaseFields c={c} set={setC} cards={s.data?.cards || []} lists={lists} />}
        {a.note}
        {tank && <Button loading={a.busy} disabled={a.busy} onClick={() => a.run(async () => setResult({ sick: true, ...await outbox.send('/dvs/incidents', { tank_id: tank, ...caseBody(c, k, new Date().toISOString()) }, `${s.data?.tank.name || 'Dip tank'}: ${c.sick || 0} sick, ${c.disease}`) }))}>Send report</Button>}
      </div></Panel>
    </Page>
  );
}
