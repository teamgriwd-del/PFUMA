// Checking papers and tags on the road, and what the issuing station does about a difference.
import React, { useEffect, useState } from 'react';
import { Button, StatusBadge, FilterSelect } from '../ui';
import { call, newKey, useData, num, fmtTime } from '../DVS/lib';
import { Page, Load, Panel, Table, Notice, Field, Facts, input, useAction } from '../DVS/parts';

export const RESULT = { agrees: ['Agrees', 'healthy'], partial: ['Not every animal checked', 'review'], differs: ["Doesn't agree", 'sick'], not_found: ['Not all found', 'review'] };
const LINE = { ok: ['Agrees', 'healthy'], bad: ['Different', 'sick'], unknown: ['Not found', 'review'], extra: ['Not on the paper', 'sick'], wanted: ['Reported missing', 'sick'], held: ['Police hold it', 'sick'], unsure: ['Not settled', 'sick'], retired: ['Old tag', 'review'], review: ['Ask about this', 'review'], again: ['Same animal', 'review'] };
const Mark = ({ s, of = LINE }) => <StatusBadge size="sm" status={of[s][0]} tone={of[s][1]} />;

export const checkCols = [
  { key: 'clearance_no', label: 'Papers', render: r => r.clearance_no || r.permit_no || 'Tags only' }, { key: 'result', label: 'Result', render: r => <Mark s={r.result} of={RESULT} /> },
  { key: 'counted', label: 'Counted', num: true }, { key: 'place', label: 'Where', render: r => r.place || r.station }, { key: 'saved_at', label: 'When', render: r => fmtTime(r.saved_at) },
];

function Result({ id, token, me, go, onDone }) {
  const s = useData(token, `/zrp/checks/${id}`), a = useAction();
  const [off, setOff] = useState([]), [note, setNote] = useState(''), [place, setPlace] = useState('');
  return (
    <Load state={s}>{r => {
      const wanted = r.data.tags.filter(t => t.state === 'wanted'), free = wanted.filter(t => !r.held[t.code]), pick = free.filter(t => !off.includes(t.code));
      const cover = r.data.cover, look = [...r.data.lines, ...r.data.tags].some(x => ['review', 'retired', 'unsure'].includes(x.state)), before = r.data.tags.filter(t => t.state === 'held').map(t => t.code);
      // Animals this check secured. One that was already in police hands keeps its own warning.
      const held = Object.entries(r.held).filter(([code]) => !before.includes(code)).map(([, h]) => h), known = Object.values(r.held)[0];
      const mine = r.station_id === me.unit_id, field = me.level === 'team' || me.level === 'lead';
      const follows = me.level === 'lead' && r.result === 'differs' && !r.followed_at && me.unit_id === (r.issuing_station_id || r.station_id);
      return (
        <div className="space-y-5">
          {r.result === 'agrees' && <Notice tone="green" title="Everything agrees">{num(r.counted)} animals counted, and every one was identified by its tag.</Notice>}
          {r.result === 'partial' && <Notice title={look ? 'Some things still need checking' : 'Nothing wrong found, but not every animal was checked'}>{look ? 'Look at the lines marked below before you decide.' : 'Check more ear tags.'}</Notice>}
          {r.result === 'differs' && <Notice tone="red" title="This doesn't agree">Look closer. A difference alone doesn&apos;t prove a crime.</Notice>}
          {r.result === 'not_found' && <Notice title="Not everything was found">A paper that isn&apos;t in PFUMA may still be real.</Notice>}
          {cover && <dl className="flex flex-wrap gap-x-10 gap-y-3">{[['Counted', cover.counted], ['Identified by tag', cover.known], ['Not checked', cover.unchecked]].map(([l, v]) => <div key={l}><dd className="pf-display text-3xl text-gray-900">{num(v)}</dd><dt className="text-sm text-gray-600">{l}</dt></div>)}</dl>}
          <div className="grid gap-5 lg:grid-cols-2 items-start">
            <Panel title="Papers"><ul className="divide-y divide-bark-500/8">{r.data.lines.map(l => (
              <li key={l.label} className="py-3"><div className="flex items-center justify-between gap-3"><p className="text-sm font-semibold text-gray-900">{l.label}</p><Mark s={l.state} /></div><p className="mt-1 text-sm text-gray-700">{l.detail.replace(/\.$/, '')}.</p>{l.who && <p className="text-sm text-gray-700">{l.who}</p>}</li>))}</ul></Panel>
            <Panel title="Check"><Facts cols={1} rows={[['Clearance number', r.clearance_no], ['Permit number', r.permit_no], ['Written on the paper', r.paper_count], ['Counted', r.counted], ['Where', r.place], ['When', fmtTime(r.saved_at)], ['Checked by', r.checker], ['Clearance issued by', r.issuing && `${r.issuing} Police Station`]]} />
              {r.before.length > 0 && <div className="mt-4"><p className="text-xs font-semibold text-gray-700">This clearance was also checked</p><ul className="mt-1 text-sm text-gray-700">{r.before.map(b => <li key={b.id}>{fmtTime(b.saved_at)}, {b.place || b.station}: {b.counted} counted</li>)}</ul></div>}</Panel>
          </div>
          {r.data.tags.length > 0 && <Panel title={`Tags checked: ${r.data.tags.length}`}>
            <ul className="divide-y divide-bark-500/8">{r.data.tags.map(t => (
              <li key={t.code} className="flex items-start gap-3 py-3">
                {mine && field && free.includes(t) && <input type="checkbox" className="mt-1 h-5 w-5 accent-[#7A3F0B]" aria-label={`Secure ${t.name || t.code}`} checked={!off.includes(t.code)} onChange={e => setOff(e.target.checked ? off.filter(x => x !== t.code) : [...off, t.code])} />}
                <div className="min-w-0 flex-1"><p className="text-sm font-semibold text-gray-900 break-words">{t.name ? `${t.name}, ` : ''}{t.code}</p><p className="text-sm text-gray-700">{t.detail}</p></div>
                {r.held[t.code] && t.state !== 'held' ? <StatusBadge size="sm" status={r.held[t.code].now} tone="healthy" /> : <Mark s={t.state} />}
              </li>))}</ul>
            {mine && field && free.length > 0 && <div className="mt-3 space-y-2">{!r.place && <Field label="Where you found them"><input className={input} value={place} onChange={e => setPlace(e.target.value)} /></Field>}{a.note}<Button disabled={a.busy || !pick.length || !(r.place || place.trim())} onClick={() => a.run(async () => { await call(token, `/zrp/checks/${r.id}/secure`, { method: 'POST', body: { codes: pick.map(t => t.code), place } }); await s.reload(); })}>Record {pick.length} as secured</Button>
              <p className="text-sm text-gray-600">The station with the case is told. What happens to the driver and the load is decided outside PFUMA.</p></div>}
            {known && <div className="mt-3 space-y-2">{held.length > 0 && <Notice tone="green">{held.filter(h => h.now === 'Secured').length ? `${held.filter(h => h.now === 'Secured').length} recorded as secured.` : 'Handed back.'}</Notice>}<Button size="sm" variant="secondary" onClick={() => go('cases', known.case_id)}>Open the case</Button></div>}
          </Panel>}
          {r.followed_at && <Panel title="Follow-up"><p className="text-sm text-gray-900">{r.follow_note}</p><p className="mt-1 text-xs text-gray-600">{r.follower}, {fmtTime(r.followed_at)}</p></Panel>}
          {follows && <Panel title="Compare with your register"><Field label="What you found"><textarea rows={2} className={input} value={note} onChange={e => setNote(e.target.value)} /></Field>{a.note}
            <Button className="mt-3" disabled={a.busy || !note.trim()} onClick={() => a.run(async () => { await call(token, `/zrp/checks/${r.id}/follow`, { method: 'POST', body: { note } }); await s.reload(); })}>Record the follow-up</Button><p className="mt-2 text-sm text-gray-600">The check itself is not changed.</p></Panel>}
          {onDone && <Button variant="secondary" onClick={onDone}>Check another</Button>}
        </div>);
    }}</Load>
  );
}

const EMPTY = { clearance_no: '', permit_no: '', paper_count: '', counted: '', tags: '', place: '' };

export default function Check({ token, me, go, outbox }) {
  const [f, setF] = useState(EMPTY), [done, setDone] = useState(null), [kept, setKept] = useState(null);
  const a = useAction();
  const set = k => e => setF({ ...f, [k]: e.target.value });
  const tags = f.tags.split(/[\n,;]+/).map(x => x.trim()).filter(Boolean);
  const waiting = kept && outbox.items.some(x => x.key === kept);
  const refused = kept && outbox.items.find(x => x.key === kept)?.error;
  // Once the saved check has gone, open its result.
  useEffect(() => {
    if (!kept || waiting) return;
    call(token, `/zrp/checks?key=${kept}`).then(d => { setKept(null); if (d.checks[0]) setDone(d.checks[0].id); }).catch(() => {});
  }, [kept, waiting, token]);
  const save = () => a.run(async () => {
    const body = { ...f, tags, unit_id: me.unit_id, client_key: newKey(), saved_at: new Date().toISOString() };
    const r = await outbox.send('/zrp/checks', body, `Check of ${f.clearance_no || f.permit_no || `${tags.length} tags`}, ${f.counted} animals`);
    if (r.sent) setDone(r.data.id); else setKept(r.key);
    setF({ ...EMPTY, place: f.place });
  });
  if (done) return <Page title="Check result" back="New check" onBack={() => setDone(null)}><Result id={done} token={token} me={me} go={go} onDone={() => setDone(null)} /></Page>;
  if (kept) return <Page title="Saved on this phone"><Notice title={refused ? 'The check was refused' : 'Not verified yet'}>{refused || "There is no signal, so PFUMA can't say if these papers are good. The result opens here when signal returns."}</Notice><Button variant="secondary" onClick={() => setKept(null)}>Check another</Button></Page>;
  return (
    <Page title="Check papers" sub="Compare what you are shown with the records">
      <div className="max-w-xl"><Panel>
        <form className="space-y-4 pt-5" onSubmit={e => { e.preventDefault(); save(); }}>
          <Field label="Police clearance number"><input className={input} value={f.clearance_no} onChange={set('clearance_no')} autoCapitalize="characters" autoComplete="off" /></Field>
          <Field label="Vet movement permit number"><input className={input} value={f.permit_no} onChange={set('permit_no')} autoCapitalize="characters" autoComplete="off" /></Field>
          <div className="grid grid-cols-2 gap-3"><Field label="Animals written on the paper"><input className={input} inputMode="numeric" value={f.paper_count} onChange={set('paper_count')} /></Field>
            <Field label="Animals you count"><input required className={input} inputMode="numeric" value={f.counted} onChange={set('counted')} /></Field></div>
          <Field label={`Ear tags${tags.length ? ` (${tags.length})` : ''}`} hint="Scan with a handheld reader or type them, one on each line"><textarea rows={4} className={input} value={f.tags} onChange={set('tags')} autoComplete="off" /></Field>
          <Field label="Where"><input className={input} value={f.place} onChange={set('place')} placeholder="Roadblock, market or farm" /></Field>
          {a.note}
          <Button type="submit" className="w-full" disabled={a.busy || !f.counted || !(f.clearance_no.trim() || f.permit_no.trim() || tags.length)}>Check</Button>
        </form></Panel></div>
    </Page>
  );
}

export function Register({ token, me, go, target }) {
  const [open, setOpen] = useState(typeof target === 'number' ? target : null), [show, setShow] = useState('all');
  useEffect(() => { setOpen(typeof target === 'number' ? target : null); }, [target]);
  const s = useData(token, `/zrp/checks?show=${show}`);
  if (open) return <Page title="Check" back="All checks" onBack={() => { setOpen(null); s.reload(); }}><Result id={open} token={token} me={me} go={go} /></Page>;
  return (
    <Page title="Form and register" sub="Papers shown on the road, against the station's own record" action={<FilterSelect label="Show" value={show} onChange={e => setShow(e.target.value)} options={[{ value: 'all', label: 'All checks' }, { value: 'differs', label: "Doesn't agree" }]} />}>
      <Load state={s}>{d => <Panel flush><Table rows={d.checks} onRow={r => setOpen(r.id)} empty="No checks yet" cols={[...checkCols.slice(0, 3), { key: 'issuing', label: 'Issued by', render: r => r.issuing || '–' }, { key: 'station', label: 'Checked by' }, checkCols[4],
        { key: 'f', label: 'Follow-up', render: r => (r.result !== 'differs' ? '–' : r.followed_at ? <StatusBadge size="sm" status="Done" tone="healthy" /> : <StatusBadge size="sm" status="Waiting" tone="review" />) }]} /></Panel>}</Load>
    </Page>
  );
}
