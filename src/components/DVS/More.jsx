// Vaccination (form DVFS/005), questions between offices, and the printed report.
import React, { useEffect, useState } from 'react';
import { Printer, Download } from 'lucide-react';
import { Button, FilterSelect, StatusBadge } from '../ui';
import { useData, call, fmtDate, fmtTime, num, monthName, newKey, zwToday, downloadCsv } from './lib';
import { Page, Load, Panel, Table, Notice, useAction, Field, input, Sheet, Printable } from './parts';
import { DiseaseTable } from './Home';

const Cover = ({ done, target, goal }) => {
  const p = target ? Math.round((100 * done) / target) : 0;
  return <span className="inline-flex w-36 items-center gap-2"><span className="relative h-2 flex-1 rounded-full bg-bark-100"><span className="absolute inset-y-0 left-0 rounded-full bg-[#A65312]" style={{ width: `${Math.min(p, 100)}%` }} /><span className="absolute -inset-y-1 w-0.5 bg-gray-900" style={{ left: `${goal}%` }} aria-hidden="true" /></span><b className="w-10 text-right text-gray-900" data-tabular>{p}%</b></span>;
};

export function Vaccination({ token, me, outbox }) {
  const s = useData(token, '/dvs/vaccination');
  const [add, setAdd] = useState(null);
  const a = useAction();
  const { reload } = s;
  useEffect(() => { if (outbox.sentAt) reload(); }, [outbox.sentAt, reload]);
  return (
    <Page title="Vaccination" sub="Form DVFS/005">
      <Load state={s}>{list => (list.length === 0 ? <Notice>No campaigns cover your area.</Notice> : list.map(c => (
        <React.Fragment key={c.id}>
          <Panel title={c.disease} sub={`${c.vaccine}, ${fmtDate(c.starts_on)} to ${fmtDate(c.ends_on)}`} flush action={<div className="text-right"><p className="pf-display text-2xl text-gray-900" data-tabular>{c.coverage}%</p><p className="text-xs text-gray-600">{num(c.done)} of {num(c.target)}, target {c.target_pct}%</p></div>}>
            <Table rowKey="tank_id" rows={c.rows} onRow={me.level === 'field' ? r => setAdd({ c, r }) : undefined} cols={[
              { key: 'tank', label: 'Dip tank' }, ...(me.level === 'field' || me.level === 'district' ? [] : [{ key: 'district', label: 'District' }]),
              { key: 'cov', label: `Coverage (line marks ${c.target_pct}%)`, render: r => <Cover done={r.done} target={r.target} goal={c.target_pct} /> }, { key: 'done', label: 'Vaccinated', num: true }, { key: 'left', label: 'Missing', num: true, render: r => num(r.target - r.done) },
              { key: 'wasted', label: 'Doses wasted', num: true }, { key: 'last_on', label: 'Last visit', render: r => (r.last_on ? fmtDate(r.last_on) : 'Not started') }]} />
          </Panel>
          {c.records.length > 0 && me.level !== 'national' && <Panel title={`${c.disease}: records`} flush><div className="px-5">{a.note}</div><Table rows={c.records} cols={[
            { key: 'tank', label: 'Dip tank' }, { key: 'done_on', label: 'Date', render: r => fmtDate(r.done_on) }, { key: 'vaccinated', label: 'Vaccinated', num: true }, { key: 'doses_used', label: 'Doses', num: true }, { key: 'batch', label: 'Batch' }, { key: 'recorder', label: 'Recorded by' },
            { key: 'v', label: 'Validated', render: r => (r.validated_at ? fmtDate(r.validated_at) : me.level === 'district' && !r.mine ? <Button size="sm" variant="secondary" disabled={a.busy} onClick={() => a.run(async () => { await call(token, `/dvs/vaccination/records/${r.id}/validate`, { method: 'POST' }); reload(); })}>Validate</Button> : <StatusBadge size="sm" status="Waiting" tone="review" />) }]} /></Panel>}
        </React.Fragment>)))}</Load>
      {add && <VaccForm {...add} outbox={outbox} onClose={() => setAdd(null)} />}
    </Page>
  );
}

const VaccForm = ({ c, r, outbox, onClose }) => {
  const [f, setF] = useState({ done_on: zwToday(), vaccinated: '', doses_used: '', doses_wasted: '0', batch: '', expiry: '', team_supervisor: '' });
  const [k] = useState(newKey);
  const a = useAction();
  const bind = (x, more = {}) => ({ className: input, value: f[x], onChange: e => setF({ ...f, [x]: e.target.value, ...(x === 'vaccinated' && f.doses_used === f.vaccinated ? { doses_used: e.target.value } : {}) }), ...more });
  const n = { type: 'number', min: 0, inputMode: 'numeric' };
  return (
    <Sheet title={`${c.disease} vaccination, ${r.tank}`} onClose={onClose}>
      <p className="text-sm text-gray-700">{num(r.target - r.done)} of {num(r.target)} cattle still to vaccinate.</p>
      <div className="grid grid-cols-2 gap-3"><Field label="Date"><input {...bind('done_on', { type: 'date', max: zwToday() })} /></Field><Field label="Animals vaccinated"><input {...bind('vaccinated', n)} /></Field><Field label="Doses used"><input {...bind('doses_used', n)} /></Field><Field label="Doses wasted"><input {...bind('doses_wasted', n)} /></Field>
        <Field label="Batch number"><input {...bind('batch')} /></Field><Field label="Expiry date"><input {...bind('expiry', { type: 'date' })} /></Field></div>
      <Field label="Team supervisor"><input {...bind('team_supervisor')} /></Field>{a.note}
      <Button className="w-full" loading={a.busy} disabled={a.busy} onClick={() => a.run(async () => { await outbox.send(`/dvs/vaccination/${c.id}`, { client_key: k, tank_id: r.tank_id, ...f }, `${r.tank}: ${f.vaccinated} vaccinated`); onClose(); })}>Save record</Button>
    </Sheet>
  );
};

export function Queries({ token, me }) {
  const s = useData(token, '/dvs/queries');
  const [f, setF] = useState(null);
  const [answer, setAnswer] = useState({});
  const a = useAction();
  const post = (path, body, then) => a.run(async () => { await call(token, path, { method: 'POST', body }); then?.(); await s.reload(); });
  return (
    <Page title="Questions between offices" sub="Ask an office under yours. The answer stays on record." action={me.level !== 'field' && <Button onClick={() => setF({ unit_id: '', subject: '', message: '' })}>Ask an office</Button>}>
      <Load state={s}>{d => (
        <>
          {!f && a.note}
          {d.queries.length === 0 && <Notice>No questions yet.</Notice>}
          <div className="grid gap-5 lg:grid-cols-2 items-start">{d.queries.map(q => (
            <Panel key={q.id} title={q.subject} sub={`${q.asker} to ${q.to_unit}, ${fmtTime(q.asked_at)}`} action={<StatusBadge size="sm" status={q.replied_at ? 'Answered' : q.to_me ? 'Your answer needed' : 'Waiting'} tone={q.replied_at ? 'healthy' : 'review'} />}>
              <p className="text-sm text-gray-900">{q.message}</p>
              {q.replied_at ? <div className="mt-3 border-t border-bark-500/10 pt-3"><p className="text-sm font-semibold text-gray-900">{q.reply}</p><p className="mt-1 text-xs text-gray-600">{q.replier}, {fmtTime(q.replied_at)}</p></div>
                : q.to_me && <div className="mt-3 space-y-2"><textarea aria-label="Your answer" rows={2} className={input} value={answer[q.id] || ''} onChange={e => setAnswer({ ...answer, [q.id]: e.target.value })} /><Button size="sm" disabled={a.busy || !(answer[q.id] || '').trim()} onClick={() => post(`/dvs/queries/${q.id}/reply`, { reply: answer[q.id] })}>Send answer</Button></div>}
            </Panel>))}</div>
          {f && <Sheet title="Ask an office" onClose={() => setF(null)}>
            <Field label="Office"><select className={input} value={f.unit_id} onChange={e => setF({ ...f, unit_id: e.target.value })}><option value="">Choose</option>{d.units.map(u => <option key={u.id} value={u.id}>{u.name}{u.kind === 'ahmc' ? '' : ` ${u.kind}`}</option>)}</select></Field>
            <Field label="Subject"><input className={input} value={f.subject} onChange={e => setF({ ...f, subject: e.target.value })} /></Field><Field label="Question"><textarea rows={3} className={input} value={f.message} onChange={e => setF({ ...f, message: e.target.value })} /></Field>{a.note}
            <Button className="w-full" disabled={a.busy || !f.unit_id} onClick={() => post('/dvs/queries', f, () => setF(null))}>Send question</Button></Sheet>}
        </>)}</Load>
    </Page>
  );
}

export function Report({ token, me }) {
  const [end, setEnd] = useState(zwToday());
  const [days, setDays] = useState('7');
  const s = useData(token, `/dvs/report?end=${end}&days=${days}`);
  const csv = d => downloadCsv(`dvs-report-${d.start}-to-${d.end}.csv`, [
    [d.title, d.area, `${d.start} to ${d.end}`, d.demo ? 'DEMO DATA' : ''], [], ['Disease', 'Province', 'Reports', 'Sick', 'Dead'], ...d.diseases.flatMap(x => x.provinces.map(p => [x.disease, p.name, p.reports, p.sick, p.deaths])), [],
    [d.split === 'ahmc' ? 'Centre' : d.split, 'Dip tanks', 'Sessions', 'Cattle dipped', 'Low chemical', `${d.last_month} returns in`, 'Validated'], ...d.places.map(p => [p.name, p.tanks, p.sessions, p.dipped, p.low_chemical, p.returns_in, p.returns_validated]), [],
    ['Order', 'Place', 'District', 'Animals', 'Problem', 'From'], ...d.orders.map(o => [o.ref, o.tank || 'Whole district', o.district, o.animals, o.problem, o.starts_on])]);
  return (
    <Page title="Report" sub="Follows the headings of the DVS weekly highlights" action={
      <div className="flex flex-wrap items-center gap-2.5"><FilterSelect label="Period" value={days} onChange={e => setDays(e.target.value)} options={[{ value: '7', label: '7 days' }, { value: '14', label: '14 days' }, { value: '30', label: '30 days' }, { value: '91', label: '13 weeks' }]} />
        <input aria-label="Report end date" type="date" max={zwToday()} className={`${input} !w-40`} value={end} onChange={e => e.target.value && setEnd(e.target.value)} />
        <Button size="sm" variant="secondary" icon={Download} disabled={!s.data} onClick={() => csv(s.data)}>Excel (CSV)</Button><Button size="sm" icon={Printer} disabled={!s.data} onClick={() => window.print()}>Print or PDF</Button></div>}>
      <Load state={s}>{d => <Printable><Paper d={d} me={me} /></Printable>}</Load>
    </Page>
  );
}

const Block = ({ title, children }) => <section><h2 className="mb-1.5 text-sm font-bold text-gray-900">{title}</h2><div className="-mx-4">{children}</div></section>;
const Line = ({ children }) => <p className="px-4 text-sm text-gray-900">{children}</p>;

const Paper = ({ d, me }) => {
  const sum = k => d.places.reduce((t, p) => t + p[k], 0);
  const sick = d.diseases.reduce((t, x) => t + x.sick, 0), dead = d.diseases.reduce((t, x) => t + x.deaths, 0), waiting = d.diseases.reduce((t, x) => t + x.awaiting, 0);
  const place = d.split === 'ahmc' ? 'Centre' : d.split[0].toUpperCase() + d.split.slice(1);
  return (
    <div className="space-y-5 rounded-2xl border border-bark-500/15 bg-white p-5 sm:p-8">
      <header className="border-b-2 border-gray-900 pb-3"><div className="flex flex-wrap justify-between gap-2"><h1 className="pf-display text-2xl text-gray-900">{d.title}</h1>{d.demo && <p className="text-sm font-bold text-red-800">Demo data, not real DVS records</p>}</div>
        <p className="text-sm text-gray-700">{d.area}, {fmtDate(d.start)} to {fmtDate(d.end)}. Figures as at {fmtTime(d.as_at)}.</p></header>
      <p className="text-sm leading-relaxed text-gray-900">{num(sick)} animals were reported sick and {num(dead)} dead. {waiting ? `${waiting} of the ${d.diseases.reduce((t, x) => t + x.reports, 0)} reports are not yet validated. ` : ''}{d.orders.length ? `${d.orders.length} quarantine order${d.orders.length > 1 ? 's cover' : ' covers'} ${num(d.orders.reduce((t, o) => t + o.animals, 0))} animals. ` : 'No quarantine orders are in force. '}{num(sum('dipped'))} cattle were dipped at {num(sum('sessions'))} sessions.{sum('returns_in') < sum('tanks') ? ` ${sum('tanks') - sum('returns_in')} of ${sum('tanks')} dip tanks have not sent their ${monthName(d.last_month)} return.` : ''}</p>
      <Block title="1. Disease reports"><DiseaseTable rows={d.diseases} provinces={me.level === 'national'} /></Block>
      <Block title="2. Quarantine orders in force now">{d.orders.length ? <Table rowKey="ref" rows={d.orders} cols={[{ key: 'ref', label: 'Order' }, { key: 't', label: 'Place', render: o => `${o.tank || 'Whole district'}, ${o.district}` }, { key: 'problem', label: 'Problem' }, { key: 'animals', label: 'Animals', num: true }, { key: 'starts_on', label: 'From', render: o => fmtDate(o.starts_on) }]} /> : <Line>None.</Line>}</Block>
      <Block title="3. Movement permits"><Line>{d.movement.issued} issued in the period. {d.movement.pending} waiting now, {d.movement.held} of them on hold.</Line></Block>
      <Block title="4. Vaccination to the end of the period">{d.vaccination.length ? <Table rowKey="disease" rows={d.vaccination} cols={[{ key: 'disease', label: 'Campaign' }, { key: 'done', label: 'Vaccinated', num: true }, { key: 'target', label: 'To vaccinate', num: true }, { key: 'coverage', label: 'Coverage', num: true, render: v => `${v.coverage}%` }, { key: 'target_pct', label: 'Target', num: true, render: v => `${v.target_pct}%` }]} /> : <Line>No campaign.</Line>}</Block>
      <Block title="5. Dipping, chemical and returns"><Table rowKey="name" rows={d.places} total={{ tanks: sum('tanks'), sessions: sum('sessions'), dipped: sum('dipped'), low_chemical: sum('low_chemical'), returns_in: sum('returns_in'), returns_validated: sum('returns_validated') }} cols={[{ key: 'name', label: place }, { key: 'tanks', label: 'Dip tanks', num: true }, { key: 'sessions', label: 'Sessions', num: true }, { key: 'dipped', label: 'Cattle dipped', num: true }, { key: 'low_chemical', label: 'Low on chemical now', num: true }, { key: 'returns_in', label: `${monthName(d.last_month, false)} returns in`, num: true }, { key: 'returns_validated', label: 'Validated', num: true }]} /></Block>
      <footer className="border-t border-bark-500/20 pt-3 text-xs text-gray-600">Prepared from PFUMA records by {d.prepared_by}. Diseases are suspected unless confirmed by a laboratory.</footer>
    </div>
  );
};
