// Disease reports: field alert → acknowledged → form DVFS/002 → validated → closed.
// Each step is its own event with its own time; none of them implies the next.
import React, { useEffect, useState } from 'react';
import { Check, Circle } from 'lucide-react';
import { Button, FilterSelect, StatusBadge } from '../ui';
import { useData, call, fmtDate, fmtTime, until, took, num, zwToday, FORM_WORDS, MOVE_WORDS } from './lib';
import { Page, Load, Panel, Table, Badge, Notice, History, useAction, Field, Facts, input, Sheet, Checks } from './parts';

const LAB = { none: 'No samples recorded', sent: 'Waiting for the laboratory', positive: 'Positive', negative: 'Negative' };
const CaseBadge = ({ r }) => (r.closed_at ? <StatusBadge size="sm" status="Closed" tone="neutral" /> : !r.acked_at ? <StatusBadge size="sm" status="New" tone="sick" /> : <Badge of={FORM_WORDS[r.form_status]} late={r.late} />);

export default function Disease({ token, me, go, target }) {
  const [id, setId] = useState(typeof target === 'number' ? target : null);
  const [disease, setDisease] = useState('');
  const [show, setShow] = useState('open');
  useEffect(() => { setId(typeof target === 'number' ? target : null); }, [target]);
  const s = useData(token, '/dvs/incidents');
  if (id) return <Case token={token} me={me} id={id} go={go} onBack={() => { setId(null); s.reload(); }} />;
  return (
    <Page title="Disease reports" sub="Suspected until a laboratory result is recorded">
      <Load state={s}>{rows => {
        const list = rows.filter(r => (show === 'all' || !r.closed_at) && (!disease || r.disease === disease));
        return (
          <>
            <div className="flex flex-wrap gap-2.5">
              <FilterSelect label="Status" value={show} onChange={e => setShow(e.target.value)} options={[{ value: 'open', label: `Open cases (${rows.filter(r => !r.closed_at).length})` }, { value: 'all', label: `All cases (${rows.length})` }]} />
              <FilterSelect label="Disease" value={disease} onChange={e => setDisease(e.target.value)} options={[{ value: '', label: 'All diseases' }, ...[...new Set(rows.map(r => r.disease))].sort()]} />
            </div>
            <Panel flush className="pt-px">
              <Table rows={list} onRow={r => setId(r.id)} empty="No cases" cols={[
                { key: 'ref', label: 'Case' }, { key: 'disease', label: 'Suspected' }, { key: 'st', label: 'Status', render: r => <CaseBadge r={r} /> },
                { key: 'tank', label: 'Where', render: r => `${r.tank}${me.level === 'field' || me.level === 'district' ? '' : `, ${r.district}`}` },
                ...(me.level === 'national' ? [{ key: 'province', label: 'Province' }] : []),
                { key: 'sick', label: 'Sick', num: true }, { key: 'deaths', label: 'Dead', num: true }, { key: 'received_at', label: 'Received', render: r => fmtTime(r.received_at) },
                { key: 'lab_status', label: 'Laboratory', render: r => LAB[r.lab_status] }]} />
            </Panel>
          </>);
      }}</Load>
    </Page>
  );
}

const Step = ({ done, children, sub }) => (
  <li className="flex gap-3 py-2 text-sm">
    {done ? <Check size={17} className="mt-0.5 shrink-0 text-green-700" aria-label="Done" /> : <Circle size={17} className="mt-0.5 shrink-0 text-gray-400" aria-label="Not done" />}
    <span><span className={done ? 'text-gray-900' : 'font-semibold text-gray-900'}>{children}</span>{sub && <span className="block text-xs text-gray-600">{sub}</span>}</span>
  </li>
);

function Case({ token, me, id, go, onBack }) {
  const s = useData(token, `/dvs/incidents/${id}`);
  const a = useAction();
  const [sheet, setSheet] = useState(null);
  const post = (path, body) => a.run(async () => { await call(token, `/dvs/incidents/${id}${path}`, { method: 'POST', body }); setSheet(null); await s.reload(); });
  const district = me.level === 'district', works = district || me.level === 'field';
  return (
    <Page back="All cases" onBack={onBack} title={s.data ? `${s.data.case.disease}${s.data.case.lab_status === 'positive' ? '' : ', suspected'}` : 'Case'}
      sub={s.data && `${s.data.case.ref}, ${s.data.tank.name} dip tank, ${s.data.tank.district}`} action={s.data && <CaseBadge r={s.data.case} />}>
      <Load state={s}>{d => {
        const c = d.case, f = c.form, open = !c.closed_at, order = d.orders.find(o => o.status === 'active');
        return (
          <>
            {c.form_status === 'returned' && <Notice tone="red" title="Form 002 was sent back">{c.form_reason}</Notice>}
            {a.note && !sheet && a.note}
            <div className="grid gap-5 lg:grid-cols-[1.35fr_1fr] items-start">
              <div className="space-y-5 min-w-0">
                <Panel title="What was reported">
                  <Facts rows={[['Species', c.species], ['Sick / dead', `${c.sick} / ${c.deaths}`], ['Signs', c.signs], ['Cattle at this dip tank', num(d.tank.census)],
                    d.owner && ['Stock card', `${d.owner.card_no}, ${d.owner.owner_name}`], ['Reported by', c.reporter], ['Seen', fmtTime(c.saved_at)], ['Received', `${fmtTime(c.received_at)} (${took(c.saved_at, c.received_at)})`],
                    c.phoned_at && ['District phoned', fmtTime(c.phoned_at)], ['Laboratory', `${LAB[c.lab_status]}${c.lab_ref ? `, ${c.lab_ref}` : ''}`]]} />
                  {c.outcome && <p className="mt-3 text-sm text-gray-900"><b>Outcome:</b> {c.outcome}</p>}
                </Panel>
                <Panel title="Form DVFS/002, disease investigation" sub={f ? `Version ${c.form_revision}, ${c.form_author}, ${fmtTime(c.form_at)}` : `Due ${fmtTime(c.form_due_at)}`}
                  action={works && open && ['due', 'returned'].includes(c.form_status) && <Button size="sm" onClick={() => setSheet('form')}>{f ? 'Correct the form' : 'Fill the form'}</Button>}>
                  {f ? (
                    <>
                      <Facts rows={[['Diagnosis', f.diagnosis], ['Based on', f.basis.join(', ')], ['Sick / dead', `${f.sick} / ${f.deaths}`], ['Animals at locality', num(f.census)], ['Sex / age', [f.sex, f.age_group].filter(Boolean).join(', ') || '–'],
                        ['Possible source', f.source.join(', ') || '–'], ['Samples', f.samples.length ? `${f.samples.join(', ')} (${f.sample_count})` : f.sample_count || 'None'], ['Interventions', f.interventions.join(', ') || '–'], ['First case', fmtDate(f.first_case_on)], ['Investigated', fmtDate(f.investigated_on)],
                        ['People affected', f.humans_affected], ['Outbreak', f.outbreak_status]]} />
                      <p className="mt-3 text-sm text-gray-800"><b>Clinical signs:</b> {f.signs}</p>
                      {f.post_mortem && <p className="mt-1 text-sm text-gray-800"><b>Post-mortem:</b> {f.post_mortem}</p>}
                      {f.narrative && <p className="mt-1 text-sm text-gray-800"><b>Narrative:</b> {f.narrative}</p>}
                      {c.validator && <p className="mt-3 text-sm font-semibold text-green-800">Validated by {c.validator}, {fmtTime(c.validated_at)}</p>}
                      {d.can_check && c.form_status === 'submitted' && (
                        <div className="mt-4 flex flex-wrap gap-3"><Button loading={a.busy} disabled={a.busy} onClick={() => post('/check', { action: 'validate', revision: c.form_revision })}>Validate form</Button><Button variant="secondary" onClick={() => setSheet('back')}>Send back</Button></div>)}
                    </>
                  ) : <p className={`text-sm ${c.late ? 'font-bold text-red-800' : 'text-gray-700'}`}>Not sent yet, {until(c.form_due_at)}. Receiving the alert doesn't complete this form.</p>}
                </Panel>
                {d.trace.length > 0 && <Panel title="Cattle moved in or out in the month before" flush><Table rows={d.trace.map((x, i) => ({ ...x, id: i }))} cols={[{ key: 'moved_on', label: 'Date', render: r => fmtDate(r.moved_on) }, { key: 'kind', label: 'Change', render: r => MOVE_WORDS[r.kind] }, { key: 'head', label: 'Cattle', num: true }, { key: 'note', label: 'Where' }]} /></Panel>}
              </div>
              <div className="space-y-5 min-w-0">
                <Panel title="Progress">
                  <ul className="divide-y divide-bark-500/8">
                    <Step done sub={fmtTime(c.received_at)}>Alert received</Step>
                    <Step done={!!c.acked_at} sub={c.acked_at ? `${fmtTime(c.acked_at)}, ${c.acker}` : null}>District acknowledged</Step>
                    {d.is_fmd && <Step done={d.tank.dipping_stopped || !open}>Dipping stopped</Step>}
                    <Step done={['submitted', 'validated'].includes(c.form_status)} sub={c.form_at && c.form_status !== 'returned' ? `Sent ${took(c.saved_at, c.form_at)} after the case was seen` : `Due ${fmtTime(c.form_due_at)}`}>Form 002 sent</Step>
                    {d.is_fmd && <Step done={(f?.sample_count || 0) >= 10} sub="The DVS manual asks for at least 10 blood samples">Samples taken{f ? `: ${f.sample_count}` : ''}</Step>}
                    <Step done={c.form_status === 'validated'}>Form 002 validated</Step>
                    <Step done={d.orders.length > 0} sub={d.orders.map(o => `${o.ref}, ${num(o.animals)} animals, ${o.status === 'active' ? 'in force' : 'lifted'}`).join('. ') || (d.is_fmd ? null : 'If needed')}>Quarantine order</Step>
                    <Step done={['positive', 'negative'].includes(c.lab_status)} sub={LAB[c.lab_status]}>Laboratory result</Step>
                    <Step done={!open} sub={c.closed_at && fmtTime(c.closed_at)}>Case closed</Step>
                  </ul>
                  {works && open && (
                    <div className="mt-4 grid gap-2">
                      {district && !c.acked_at && <Button loading={a.busy} disabled={a.busy} onClick={() => post('/ack')}>Acknowledge this report</Button>}
                      {me.can_sign_orders && !order && <Button variant={c.acked_at ? 'primary' : 'secondary'} onClick={() => go('orders', { case: c.id, tank: c.tank_id, disease: c.disease, tankName: d.tank.name, census: d.tank.census, species: c.species })}>Prepare a quarantine order</Button>}
                      <Button variant="secondary" onClick={() => setSheet('followup')}>Add a follow-up visit</Button>
                      {district && ['none', 'sent'].includes(c.lab_status) && <Button variant="secondary" onClick={() => setSheet('lab')}>{c.lab_status === 'none' ? 'Record samples sent' : 'Record laboratory result'}</Button>}
                      {district && c.form_status === 'validated' && <Button variant="secondary" onClick={() => setSheet('close')}>Close the case</Button>}
                    </div>)}
                  {district && <p className="mt-3 text-xs text-gray-500">None of these steps alerts farmers. That stays a separate decision.</p>}
                </Panel>
                <Panel title="History"><History items={d.history} /></Panel>
              </div>
            </div>
            {sheet === 'form' && <Form002 d={d} a={a} onClose={() => setSheet(null)} onSend={b => post('/form', b)} />}
            {sheet && sheet !== 'form' && <Small kind={sheet} c={c} a={a} onClose={() => { setSheet(null); a.setError(''); }} post={post} />}
          </>);
      }}</Load>
    </Page>
  );
}

const Small = ({ kind, c, a, onClose, post }) => {
  const [f, setF] = useState({ sick: c.sick, deaths: c.deaths, status: c.lab_status === 'none' ? 'sent' : 'positive', lab_ref: c.lab_ref || '', text: '' });
  const set = k => e => setF({ ...f, [k]: e.target.value });
  const T = { back: ['Send form 002 back', 'What must be corrected', () => post('/check', { action: 'send_back', revision: c.form_revision, reason: f.text }), 'Send back'],
    followup: ['Follow-up visit', 'What you found', () => post('/followup', { sick: f.sick, deaths: f.deaths, note: f.text }), 'Save visit'],
    lab: [c.lab_status === 'none' ? 'Samples sent' : 'Laboratory result', 'Note', () => post('/lab', { status: f.status, lab_ref: f.lab_ref, note: f.text }), 'Save'],
    close: ['Close the case', 'Outcome', () => post('/close', { outcome: f.text }), 'Close case'] }[kind];
  return (
    <Sheet title={T[0]} onClose={onClose}>
      {kind === 'followup' && <><p className="text-sm text-gray-700">Enter the totals so far, not only the new animals.</p>
        <div className="grid grid-cols-2 gap-3"><Field label="Total sick so far"><input className={input} type="number" min="0" value={f.sick} onChange={set('sick')} /></Field><Field label="Total dead so far"><input className={input} type="number" min="0" value={f.deaths} onChange={set('deaths')} /></Field></div></>}
      {kind === 'lab' && <>
        {c.lab_status === 'sent' && <Field label="Result"><select className={input} value={f.status} onChange={set('status')}><option value="positive">Positive</option><option value="negative">Negative</option></select></Field>}
        <Field label="Laboratory reference"><input className={input} value={f.lab_ref} onChange={set('lab_ref')} /></Field></>}
      <Field label={T[1]}><textarea className={input} rows={3} value={f.text} onChange={set('text')} /></Field>
      {a.note}
      <Button className="w-full" loading={a.busy} disabled={a.busy} onClick={T[2]}>{T[3]}</Button>
    </Sheet>
  );
};

const Form002 = ({ d, a, onClose, onSend }) => {
  const c = d.case, old = c.form;
  const [f, setF] = useState(() => ({ sick: c.sick, deaths: c.deaths, census: d.tank.census, signs: c.signs, diagnosis: c.disease, first_case_on: new Date(new Date(c.saved_at).getTime() + 7200e3).toISOString().slice(0, 10), investigated_on: zwToday(),
    basis: ['Clinical signs'], source: [], samples: [], sample_count: 0, interventions: [], treated: 0, sex: 'Both', age_group: 'Adult', humans_affected: 0, outbreak_status: 'Continuing', post_mortem: '', narrative: '',
    ...(old ? Object.fromEntries(Object.entries(old).filter(([, v]) => v !== null)) : {}) }));
  const bind = (k, more = {}) => ({ className: input, value: f[k], onChange: e => setF({ ...f, [k]: e.target.value }), ...more });
  const n = { type: 'number', inputMode: 'numeric', min: 0 };
  return (
    <Sheet wide title={`Form DVFS/002, ${c.ref}`} onClose={onClose}>
      <p className="text-sm text-gray-700">{c.species} at {d.tank.name}, {d.tank.ahmc}, {d.tank.district}. FMD zone: {d.tank.fmd_zone}. PFUMA has filled in what is already recorded.</p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Field label="Total sick"><input {...bind('sick', n)} /></Field><Field label="Total dead"><input {...bind('deaths', n)} /></Field>
        <Field label="Animals at locality"><input {...bind('census', n)} /></Field><Field label="People affected"><input {...bind('humans_affected', n)} /></Field>
        <Field label="Sex"><select {...bind('sex')}><option>Both</option><option>Female</option><option>Male</option></select></Field>
        <Field label="Age group"><select {...bind('age_group')}><option>Adult</option><option>Young</option><option>All ages</option></select></Field>
        <Field label="First case"><input {...bind('first_case_on', { type: 'date', max: zwToday() })} /></Field><Field label="Investigated"><input {...bind('investigated_on', { type: 'date', max: zwToday() })} /></Field>
      </div>
      <Field label="Clinical signs"><textarea {...bind('signs', { rows: 2 })} /></Field>
      <Field label="Post-mortem findings"><textarea {...bind('post_mortem', { rows: 2 })} /></Field>
      <Field label="Diagnosis"><input {...bind('diagnosis')} /></Field>
      <Checks label="Diagnosis based on" options={["Owner's claim", 'Rumour', 'Clinical signs', 'Post-mortem', 'Laboratory']} value={f.basis} onChange={v => setF({ ...f, basis: v })} />
      <Checks label="Possible source" options={['Airborne', 'Wildlife', 'Fomites', 'Feed or water', 'Vectors', 'Illegal movement', 'Legal movement', 'Animal products']} value={f.source} onChange={v => setF({ ...f, source: v })} />
      <Checks label="Samples" options={['Whole carcass', 'Tissue', 'Urine or faeces', 'Blood/serum', 'Other']} value={f.samples} onChange={v => setF({ ...f, samples: v })} />
      <Checks label="Interventions" options={['Quarantine', 'Vaccination', 'Treatment', 'Destruction', 'Slaughter']} value={f.interventions} onChange={v => setF({ ...f, interventions: v })} />
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Field label="Number of samples"><input {...bind('sample_count', n)} /></Field><Field label="Animals treated or destroyed"><input {...bind('treated', n)} /></Field>
        <Field label="Outbreak"><select {...bind('outbreak_status')}><option>Continuing</option><option>Ended</option></select></Field>
      </div>
      <Field label={d.is_fmd ? 'Narrative report (required for foot-and-mouth)' : 'Narrative report'}><textarea {...bind('narrative', { rows: 4 })} /></Field>
      {a.note}
      <Button className="w-full" loading={a.busy} disabled={a.busy} onClick={() => onSend(f)}>Sign and send to the district</Button>
    </Sheet>
  );
};
