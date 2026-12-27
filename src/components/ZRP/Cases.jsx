// Livestock complaints: the list, a new report, and one case with everything done on it.
import React, { useEffect, useState } from 'react';
import { Plus, X } from 'lucide-react';
import { Button, StatusBadge, FilterSelect, SearchInput } from '../ui';
import { call, newKey, useData, fmtDate, fmtDay, fmtTime, zwToday } from '../DVS/lib';
import { Page, Load, Panel, Table, Notice, Field, Facts, History, Sheet, input, useAction } from '../DVS/parts';

const STAGE = { investigating: 'info', court: 'review', closed: 'neutral' };
const rrb = k => (k.rrb_no ? `RRB ${k.rrb_no}` : 'No RRB number');
const WORDS = { investigating: 'Being investigated', court: 'Waiting for trial', closed: 'Closed' };
const SHOW = [['open', 'Open'], ['mine', 'Given to me'], ['waiting', 'No action recorded'], ['untold', 'Farmer not told for 14 days'], ['held', 'Animals held here'], ['linked', 'Secured at another station'], ['court', 'Waiting for trial'], ['closed', 'Closed']];

export const caseCols = me => [
  { key: 'rrb_no', label: 'Report', render: r => <span className="whitespace-nowrap">{rrb(r)}</span> },
  ...(me.level === 'team' || me.level === 'lead' ? [] : [{ key: 'station', label: 'Station', render: r => (me.level === 'district' ? r.station : `${r.station}, ${r.district}`) }]),
  { key: 'species', label: 'Animals', render: r => <span className="whitespace-nowrap">{r.head} {r.species}</span> },
  { key: 'secured', label: 'Secured', num: true }, { key: 'returned', label: 'Handed back', num: true },
  { key: 'state', label: 'Status', render: r => (r.stage === 'investigating' && !r.acted_at ? <StatusBadge size="sm" status="No action yet" tone="sick" /> : <StatusBadge size="sm" status={WORDS[r.stage]} tone={STAGE[r.stage]} />) },
  { key: 'assignee', label: 'Given to', render: r => r.assignee || 'Nobody yet' },
  { key: 'days', label: 'Days since report', num: true },
  { key: 'told_at', label: 'Farmer last told', render: r => (r.told_at ? fmtDay(r.told_at) : 'Not yet') },
];

function NewReport({ token, lists, reports: offered, onClose, onSaved }) {
  const [skip, setSkip] = useState([]);
  const reports = offered && offered.filter(r => !skip.includes(r.id));
  const [f, setF] = useState({ kind: 'theft', rrb_no: '', cr_no: '', reporter: '', reporter_phone: '', place: '', happened_on: '', details: '' });
  const [rows, setRows] = useState([{ species: 'Cattle', head: 1, tag: '', description: '' }]);
  const [key] = useState(newKey), a = useAction(), [link, setLink] = useState(null), [ask, setAsk] = useState(null);      // ask: the server's question about whose phone number this is. link: that question's code for yes, false for no
  const set = k => e => { setF({ ...f, [k]: e.target.value }); if (['reporter', 'reporter_phone', 'kind'].includes(k)) { setLink(null); setAsk(null); a.setError(''); } };
  const put = (i, k, v) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return (
    <Sheet wide title={reports ? 'Take this report into your station' : 'New livestock report'} onClose={onClose}>
      {offered && <fieldset><legend className="text-xs font-semibold text-gray-700">Animals {offered[0].farmer} reported. Untick any that belong to a different incident.</legend>
        {offered.map(r => <label key={r.id} className="flex items-center gap-3 py-2 text-sm text-gray-900"><input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" checked={!skip.includes(r.id)} onChange={e => setSkip(e.target.checked ? skip.filter(x => x !== r.id) : [...skip, r.id])} />{r.name}{r.tag_id ? ` (${r.tag_id})` : ''}, reported {fmtTime(r.reported_utc)}{r.last_seen_place ? `, ${r.last_seen_place}` : ''}</label>)}</fieldset>}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="RRB number" hint="From your Reports Received Book"><input className={input} value={f.rrb_no} onChange={set('rrb_no')} /></Field>
        <Field label="CR number" hint="Add later if there isn't one yet"><input className={input} value={f.cr_no} onChange={set('cr_no')} /></Field>
        <Field label="What is known"><select className={input} value={f.kind} onChange={set('kind')}>{Object.entries(lists.kinds).filter(([k]) => !reports || k !== 'found').map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        <Field label="Date it happened"><input type="date" max={zwToday()} className={input} value={f.happened_on} onChange={set('happened_on')} /></Field>
        {!reports && <><Field label={f.kind === 'found' ? 'Who found them' : 'Farmer'}><input className={input} value={f.reporter} onChange={set('reporter')} /></Field>
          <Field label="Phone" hint="Matched to a PFUMA farmer when the name agrees"><input className={input} inputMode="tel" value={f.reporter_phone} onChange={set('reporter_phone')} /></Field></>}
        <Field label="Place" className="sm:col-span-2"><input className={input} value={f.place} onChange={set('place')} /></Field>
      </div>
      {!reports && <fieldset className="space-y-2"><legend className="text-xs font-semibold text-gray-700">Animals</legend>
        {rows.map((r, i) => (
          <div key={i} className="grid grid-cols-[1fr_5rem_2.5rem] sm:grid-cols-[8rem_5rem_1fr_1fr_2.5rem] gap-2">
            <select aria-label="Kind" className={input} value={r.species} onChange={e => put(i, 'species', e.target.value)}>{lists.species.map(x => <option key={x}>{x}</option>)}</select>
            <input aria-label="How many" className={input} inputMode="numeric" value={r.head} onChange={e => put(i, 'head', e.target.value)} />
            <button type="button" aria-label="Remove line" disabled={rows.length === 1} onClick={() => setRows(rows.filter((_, j) => j !== i))} className="flex h-10 w-10 items-center justify-center text-gray-500 disabled:opacity-30 sm:order-last"><X size={16} /></button>
            <input aria-label="Ear tag" placeholder="Ear tag" className={`${input} max-sm:col-span-3`} value={r.tag} onChange={e => put(i, 'tag', e.target.value)} />
            <input aria-label="Description" placeholder="Colour, brand, marks" className={`${input} max-sm:col-span-3`} value={r.description} onChange={e => put(i, 'description', e.target.value)} />
          </div>))}
        <Button size="sm" variant="secondary" icon={Plus} onClick={() => setRows([...rows, { species: 'Cattle', head: 1, tag: '', description: '' }])}>Add a line</Button></fieldset>}
      <Field label="Details"><textarea rows={2} className={input} value={f.details} onChange={set('details')} /></Field>
      {a.note}
      {ask && <label className="flex items-start gap-3 text-sm text-gray-900"><input type="checkbox" className="mt-0.5 h-5 w-5 accent-[#7A3F0B]" checked={link === ask} onChange={e => setLink(e.target.checked ? ask : null)} />Yes, they gave the same name. Send PFUMA messages to them</label>}
      {(ask || link === false || /phone number/.test(a.error)) && <label className="flex items-start gap-3 text-sm text-gray-900"><input type="checkbox" className="mt-0.5 h-5 w-5 accent-[#7A3F0B]" checked={link === false} onChange={e => setLink(e.target.checked ? false : null)} />The number is right, but don&apos;t send PFUMA messages to that account</label>}
      <Button className="w-full" disabled={a.busy || reports?.length === 0} onClick={() => a.run(async () => { const d = await call(token, '/zrp/cases', { method: 'POST', body: { ...f, client_key: key, ...(link === null ? {} : { link_account: link }), ...(reports ? { report_ids: reports.map(r => r.id) } : { animals: rows }) } }).catch(e => { if (e.data?.confirm) { setAsk(e.data.confirm); setLink(null); } throw e; }); onSaved(d.id); })}>Save report</Button>
    </Sheet>
  );
}

/** Counts per animal line, for recording animals secured or handed back. */
const Pick = ({ rows, left, value, onChange }) => (
  <ul className="divide-y divide-bark-500/8">{rows.map(a => (
    <li key={a.id} className="flex items-center justify-between gap-3 py-2.5"><span className="text-sm font-semibold text-gray-900">{a.name || a.tag || `${a.species}${a.description ? `, ${a.description}` : ''}`}</span>
      {left(a) === 1 ? <input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" aria-label={a.name || a.tag || a.species} checked={!!value[a.id]} onChange={e => onChange({ ...value, [a.id]: e.target.checked ? 1 : 0 })} />
        : <span className="flex items-center gap-2 text-sm text-gray-600"><input aria-label={`How many ${a.species}`} className={`${input} !w-20`} inputMode="numeric" value={value[a.id] ?? ''} onChange={e => onChange({ ...value, [a.id]: e.target.value })} />of {left(a)}</span>}</li>))}</ul>
);

const TITLES = { assign: 'Give to an officer', numbers: 'Numbers from the books', note: 'Record what was done', review: 'Review', secure: 'Record animals secured', handover: 'Hand animals back', court: 'Send to court', closed: 'Close the case', draft: 'Write to the farmer', ask: 'Ask another station', unmatch: 'This is a different animal', release: 'Release the animal' };

/** The first words of a message to the farmer: where the animals are, never where to collect them until that is agreed. */
const firstDraft = d => {
  const k = d.case, held = d.animals.filter(x => !x.withdrawn && x.secured > x.returned), at = [...new Set(held.map(x => x.held_at))], n = held.reduce((t, x) => t + x.secured - x.returned, 0);
  const start = `Your report${k.rrb_no ? ` RRB ${k.rrb_no}` : ''}: `;
  if (n) return `${start}${n} of your ${k.head} animals ${n === 1 ? 'is' : 'are'} held by the police at ${at.join(' and ')}. ${k.station} Police Station will tell you where and when to collect. Keep your stock card ready.`;
  return start + (k.returned ? `${k.returned} of your ${k.head} animals were handed back.` : 'the station is still working on it.');
};

function Act({ what, row, d, token, onClose, onDone }) {
  const k = d.case, a = useAction();
  const [f, setF] = useState({ rrb_no: k.rrb_no || '', cr_no: k.cr_no || '', user_id: '', note: '', place: '', received_by: '', reference: '', unit_id: '', message: what === 'draft' ? firstDraft(d) : what === 'ask' ? 'Please compare your records with ours and tell us what differs.' : '' });
  const [n, setN] = useState({});
  const units = useData(token, what === 'ask' ? '/zrp/queries' : null);
  const set = x => e => setF({ ...f, [x]: e.target.value });
  const area = (x, label, hint) => <Field label={label} hint={hint}><textarea rows={3} className={input} value={f[x]} onChange={set(x)} /></Field>;
  const line = (x, label) => <Field label={label}><input className={input} value={f[x]} onChange={set(x)} /></Field>;
  const left = what === 'secure' ? x => x.head - x.secured : x => x.secured - x.returned;
  const rows = d.animals.filter(x => !x.withdrawn && !x.farmer_has && left(x) > 0);
  const save = () => a.run(async () => {
    const post = (path, body) => call(token, path, { method: 'POST', body });
    if (what === 'ask') await post('/zrp/queries', { unit_id: f.unit_id, case_id: k.id, subject: `Compare records, ${rrb(k)}`, message: f.message });
    else await post(`/zrp/cases/${k.id}/${what === 'court' || what === 'closed' ? 'stage' : what}`, { ...f, stage: what, row_id: row, animals: Object.entries(n).filter(([, v]) => v).map(([id, v]) => ({ id: Number(id), n: v })) });
    await onDone();
  });
  return (
    <Sheet title={TITLES[what]} onClose={onClose}>
      {what === 'assign' && <Field label="Officer"><select className={input} value={f.user_id} onChange={set('user_id')}><option value="">Choose</option>{d.staff.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>}
      {what === 'numbers' && <>{line('rrb_no', 'RRB number')}{line('cr_no', 'CR number')}</>}
      {what === 'note' && area('note', 'What was done')}
      {what === 'review' && area('note', 'Comment (not required)')}
      {what === 'court' && line('note', 'Court reference')}
      {what === 'closed' && area('note', 'Outcome')}
      {(what === 'secure' || what === 'handover') && <Pick rows={rows} left={left} value={n} onChange={setN} />}
      {what === 'unmatch' && area('note', 'How you know', 'The tag stays on the report. The animal in PFUMA can be sold again.')}
      {what === 'release' && area('note', 'How you confirmed it', 'After this the animal can be sold again, and it leaves the search.')}
      {what === 'secure' && line('place', 'Where they were found')}
      {what === 'handover' && <>{line('received_by', 'Received by')}{line('reference', 'Reference from your register')}</>}
      {what === 'draft' && area('message', 'Message', `${f.message.length} of 300 letters. The Officer in Charge approves it before it goes.`)}
      {what === 'ask' && <><Field label="Office"><select className={input} value={f.unit_id} onChange={set('unit_id')}><option value="">Choose</option>{(units.data?.units || []).map(u => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Field>{area('message', 'Question')}</>}
      {a.note}
      <Button className="w-full" disabled={a.busy || (what === 'draft' && f.message.length > 300)} onClick={save}>Save</Button>
    </Sheet>
  );
}

function OneCase({ id, token, me, onBack }) {
  const s = useData(token, `/zrp/cases/${id}`), a = useAction();
  const [act, setAct] = useState(null), [row, setRow] = useState(null);
  return (
    <Load state={s}>{d => {
      const k = d.case, lead = k.own && me.level === 'lead', station = k.own && (me.level === 'team' || me.level === 'lead'), live = k.stage !== 'closed';
      const up = d.animals.filter(x => !x.withdrawn && !x.farmer_has), canSecure = up.some(x => x.head > x.secured), canBack = up.some(x => x.secured > x.returned);
      const B = ({ w, main }) => <Button size="sm" variant={main ? undefined : 'secondary'} onClick={() => setAct(w)}>{TITLES[w]}</Button>;
      const send = (u, how) => a.run(async () => { await call(token, `/zrp/cases/${id}/send`, { method: 'POST', body: { update_id: u.id, how } }); await s.reload(); });
      return (
        <Page title={`${rrb(k)}: ${k.head} ${k.species || ''}`} sub={`${k.station} Police Station, ${k.district} district`} back="All cases" onBack={onBack} action={<StatusBadge status={WORDS[k.stage]} tone={STAGE[k.stage]} />}>
          {!k.own && k.elsewhere && <Notice>Reported at {k.station}. Some of the animals were secured at {k.elsewhere}. It is counted once, at {k.station}.</Notice>}
          <dl className="flex flex-wrap gap-x-10 gap-y-3">{[['Reported', k.head], ['Secured', k.secured], ['Handed back', k.returned], ['Still held', k.secured - k.returned], ['Days since report', k.days]].map(([l, v]) => <div key={l}><dd className="pf-display text-3xl text-gray-900">{v}</dd><dt className="text-sm text-gray-600">{l}</dt></div>)}</dl>
          {(station || me.level === 'district') && <div className="flex flex-wrap gap-2">
            {station && live && <><B w="note" main />{canSecure && k.stage !== 'closed' && <B w="secure" />}<B w="numbers" /></>}
            {lead && live && <>{canBack && <B w="handover" main />}<B w="assign" /></>}
            {lead && !k.reviewed_at && <B w="review" />}
            {station && <B w="draft" />}<B w="ask" />
            {lead && live && <>{k.stage === 'investigating' && <B w="court" />}<B w="closed" /></>}</div>}
          <div className="grid gap-5 lg:grid-cols-2 items-start">
            <Panel title="Case"><Facts cols={1} rows={[['RRB number', k.rrb_no || 'Not entered'], ['CR number', k.cr_no || 'Not entered'], ['Court reference', k.court_ref || 'None'], k.reporter && ['Reported by', k.reporter], d.case.messages_to && d.case.messages_to !== k.reporter && ['PFUMA messages go to', d.case.messages_to], k.reporter_phone && ['Phone', <a key="p" className="underline" href={`tel:${k.reporter_phone}`}>{k.reporter_phone}</a>],
              ['Place', k.place], ['Received', fmtTime(k.received_at)], ['Received by', k.receiver], ['Given to', k.assignee || 'Nobody yet'], ['Reviewed', k.reviewed_at ? fmtTime(k.reviewed_at) : 'Not yet'], k.outcome && ['Outcome', k.outcome]]} />{k.details && <p className="mt-3 text-sm text-gray-800">{k.details}</p>}</Panel>
            <Panel title="Animals"><ul className="divide-y divide-bark-500/8">{d.animals.map(x => (
              <li key={x.id} className="py-3"><div className="flex items-start justify-between gap-3"><p className="text-sm font-semibold text-gray-900">{x.name || x.tag || `${x.head} ${x.species}`}{x.name && x.tag ? `, ${x.tag}` : ''}</p>
                <StatusBadge size="sm" status={x.withdrawn ? 'Report withdrawn' : x.farmer_has ? 'Farmer has it back' : x.returned === x.head ? 'Handed back' : x.secured ? (x.head > 1 ? `${x.secured} secured, ${x.returned} back` : 'Secured') : 'Missing'} tone={x.withdrawn ? 'neutral' : x.farmer_has ? 'healthy' : x.returned === x.head ? 'healthy' : x.secured ? 'review' : 'sick'} /></div>
                <p className="text-sm text-gray-700">{[x.species, x.description, x.held_at && `secured at ${x.held_at}, ${fmtTime(x.secured_at)}`].filter(Boolean).join(', ')}</p>
                {x.secured > x.returned && <p className="text-sm font-semibold text-gray-900">Held at {x.held_at} Police Station. No handover recorded yet.</p>}
                {x.animal_id && !x.theft_report_id && <p className="text-sm text-gray-700">Matched by its tag to an animal in PFUMA. It can&apos;t be sold while this case is open.{station && live && !x.secured && <button className="ml-1 font-semibold underline" onClick={() => { setRow(x.id); setAct('unmatch'); }}>Different animal?</button>}</p>}
                {x.farmer_says && !x.withdrawn && !x.farmer_has && x.returned < x.head && <p className="text-sm font-semibold text-amber-900">{x.farmer_says === 'recovered' ? 'The farmer says this animal is back.' : 'The farmer withdrew the report.'} It still can&apos;t be sold until the Officer in Charge releases it.{lead && live && x.secured === x.returned && <button className="ml-1 underline" onClick={() => { setRow(x.id); setAct('release'); }}>Release it</button>}</p>}
                {x.unmatched_animal_id && <p className="text-sm text-gray-700">The PFUMA animal with this tag was found to be a different one. A road check will say so.</p>}
                {x.retagged && <p className="text-sm text-amber-900">The ear tag was changed{x.retagged.on ? ` on ${fmtDate(x.retagged.on)}` : ''}. The old one was {x.retagged.code}.</p>}</li>))}</ul></Panel>
            <Panel title="Farmer updates" sub={k.told_at ? `Last told ${fmtTime(k.told_at)}` : 'The farmer has not been told anything yet'}>
              {a.note}<ul className="divide-y divide-bark-500/8">{d.updates.map(u => (
                <li key={u.id} className="py-3 space-y-2">{u.message && <p className="text-sm text-gray-900">{u.message}</p>}
                  {u.sent_at ? <p className="text-xs text-gray-600">{u.how === 'app' ? (u.seen ? 'Sent in PFUMA and opened by the farmer' : 'Sent in PFUMA, not opened yet') : `Told ${u.how === 'phone' ? 'by phone' : 'in person'}`}, {fmtTime(u.sent_at)}. Approved by {u.approver}</p>
                    : <><p className="text-xs text-gray-600">Written by {u.drafter}. Not sent, waiting for approval</p>{lead && <div className="flex flex-wrap gap-2">{k.has_account && <Button size="sm" disabled={a.busy} onClick={() => send(u, 'app')}>Approve and send</Button>}<Button size="sm" variant="secondary" disabled={a.busy} onClick={() => send(u, 'phone')}>Told by phone</Button><Button size="sm" variant="secondary" disabled={a.busy} onClick={() => send(u, 'in person')}>Told in person</Button></div>}</>}</li>))}</ul>
              {d.questions.length > 0 && <><p className="mt-4 text-xs font-semibold text-gray-700">Questions to other offices</p><ul className="mt-1 space-y-2 text-sm">{d.questions.map(q => <li key={q.id}><span className="font-semibold">{q.to_unit}</span>: {q.reply || (q.answered ? 'answered' : 'no answer yet')}</li>)}</ul></>}</Panel>
            <Panel title="History"><History items={d.history} /></Panel>
          </div>
          {act && <Act what={act} row={row} d={d} token={token} onClose={() => setAct(null)} onDone={async () => { await s.reload(); setAct(null); }} />}
        </Page>);
    }}</Load>
  );
}

export default function Cases({ token, me, lists, target, go }) {
  const t = target && typeof target === 'object' ? target : {};
  const [open, setOpen] = useState(typeof target === 'number' ? target : null);
  const [show, setShow] = useState(t.months ? 'period' : t.show || 'open'), [q, setQ] = useState(''), [form, setForm] = useState(t.fresh ? true : null), [year, setYear] = useState(false);
  useEffect(() => { setOpen(typeof target === 'number' ? target : null); setYear(false); if (t.months) setShow('period'); else if (t.show) setShow(t.show); if (t.fresh) setForm(true); }, [target]); // eslint-disable-line react-hooks/exhaustive-deps
  const s = useData(token, `/zrp/cases?show=${show}${show === 'period' ? `&months=${t.months}${year ? '&last_year=1' : ''}` : ''}${t.unit ? `&unit=${t.unit}` : ''}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ''}`);
  const station = me.level === 'team' || me.level === 'lead';
  if (open) return <OneCase id={open} token={token} me={me} onBack={() => { setOpen(null); s.reload(); }} />;
  return (
    <Page title={t.name ? `Cases in ${t.name}` : 'Cases'} back={t.name && 'My whole area'} onBack={() => go('cases')} action={station && <Button icon={Plus} onClick={() => setForm(true)}>New report</Button>}>
      <div className="flex flex-wrap items-center gap-3"><FilterSelect label="Show" value={show} onChange={e => setShow(e.target.value)} options={[...(t.months ? [['period', t.label]] : []), ...SHOW].filter(([k]) => station || k !== 'mine').map(([value, label]) => ({ value, label: value === 'held' && !station ? 'Animals held' : label }))} />
        <div className="w-full sm:w-72"><SearchInput value={q} onChange={e => setQ(e.target.value)} placeholder="RRB, CR or ear tag" /></div></div>
      <Load state={s}>{d => {
        const by = Object.values(d.loose.reduce((m, r) => ({ ...m, [r.incident]: [...(m[r.incident] || []), r] }), {}));
        return (
          <>
            {by.length > 0 && <Panel title="Farmers' reports with no station yet"><ul className="divide-y divide-bark-500/8">{by.map(g => (
              <li key={g[0].id} className="flex flex-wrap items-center justify-between gap-3 py-3"><div><p className="text-sm font-semibold text-gray-900">{g.map(r => r.name || r.tag_id || r.species).join(', ')}</p><p className="text-sm text-gray-700">{[g[0].farmer, g[0].district, `reported ${fmtTime(g[0].reported_utc)}`].filter(Boolean).join(', ')}</p></div>
                {station && <Button size="sm" onClick={() => setForm(g)}>Take into my station</Button>}</li>))}</ul></Panel>}
            {show === 'period' && <><div className="w-fit"><FilterSelect label="Year" value={year ? '1' : ''} onChange={e => setYear(!!e.target.value)} options={[{ value: '', label: 'This year' }, { value: '1', label: 'Same months last year' }]} /></div>
              <p className="text-sm text-gray-700">{d.signed} complaints on the signed lists.{d.cases.some(r => r.late) ? ` ${d.cases.filter(r => r.late).length} more reached the station after it signed, so they are not in the figure.` : ''}{d.unlisted ? ' At least one list was signed before PFUMA kept its case numbers, so we can\'t say which of these were on it.' : ''}</p></>}
            <Panel flush><Table rows={d.cases} onRow={r => setOpen(r.id)} cols={show === 'period' && !d.unlisted ? [...caseCols(me), { key: 'late', label: 'Signed list', render: r => (r.late ? <StatusBadge size="sm" status="Added after signing" tone="review" /> : 'On it') }] : caseCols(me)} empty="No cases here" /></Panel>
            {show !== 'period' && d.cases.length === 300 && <p className="text-sm text-gray-600">Showing the newest 300. Search for an older one.</p>}
          </>);
      }}</Load>
      {form && <NewReport token={token} lists={lists} reports={Array.isArray(form) ? form : null} onClose={() => setForm(null)} onSaved={id => { setForm(null); setOpen(id); }} />}
    </Page>
  );
}
