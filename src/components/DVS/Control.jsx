// Quarantine orders (form DVFS/009), movement requests and the rules in force.
import React, { useEffect, useRef, useState } from 'react';
import { Check, X as Cross, Clock, Printer } from 'lucide-react';
import { Button, StatusBadge } from '../ui';
import SignaturePad from '../SignaturePad';
import { useData, call, fmtDate, fmtTime, num, zwToday } from './lib';
import { Page, Load, Panel, Notice, History, useAction, Field, Facts, input, Sheet, Printable, Table } from './parts';

export function Orders({ token, me, go, target }) {
  const s = useData(token, '/dvs/orders');
  const [draft, setDraft] = useState(target?.case ? target : null);
  const [view, setView] = useState(null);
  const [lift, setLift] = useState(null);
  const a = useAction();
  useEffect(() => { setDraft(target?.case ? target : null); }, [target]);
  if (draft) return <NewOrder token={token} me={me} d={draft} onBack={() => setDraft(null)} onDone={() => { setDraft(null); s.reload(); }} />;
  return (
    <Page title="Quarantine orders" sub="Form DVFS/009" action={me.can_sign_orders && <Button variant="secondary" onClick={() => go('disease')}>Start from a disease case</Button>}>
      <Load state={s}>{rows => (
        <>
          <Panel title="In force" flush><OrderTable me={me} rows={rows.filter(o => o.in_force)} onRow={setView} empty="No orders in force" /></Panel>
          {rows.some(o => !o.in_force) && <Panel title="Lifted or ended" flush><OrderTable me={me} rows={rows.filter(o => !o.in_force)} onRow={setView} /></Panel>}
          {view && (
            <Sheet wide title={`Order ${view.ref}`} onClose={() => { setView(null); setLift(null); a.setError(''); }}>
              <Printable><OrderPaper o={view} me={me} /></Printable>
              <div className="flex flex-wrap gap-3"><Button size="sm" variant="secondary" icon={Printer} onClick={() => window.print()}>Print</Button>
                {me.can_sign_orders && view.status === 'active' && lift === null && <Button size="sm" variant="secondary" onClick={() => setLift('')}>Lift this order</Button>}</div>
              {lift !== null && <><Field label="Reason for lifting"><textarea className={input} rows={2} value={lift} onChange={e => setLift(e.target.value)} /></Field>{a.note}
                <Button disabled={!lift.trim() || a.busy} onClick={() => a.run(async () => { await call(token, `/dvs/orders/${view.id}/lift`, { method: 'POST', body: { reason: lift } }); setView(null); setLift(null); s.reload(); })}>Lift order as {me.full_name || me.label.split(',')[0]}</Button></>}
            </Sheet>)}
        </>
      )}</Load>
    </Page>
  );
}

const OrderTable = ({ rows, onRow, empty, me }) => <Table rows={rows} onRow={onRow} empty={empty} cols={[
  { key: 'ref', label: 'Order' }, { key: 'tank', label: 'Covers', render: r => `${r.tank || 'Whole district'}, ${r.district}` }, ...(me.level === 'national' ? [{ key: 'province', label: 'Province' }] : []),
  { key: 'problem', label: 'Problem' }, { key: 'animals', label: 'Animals', num: true }, { key: 'starts_on', label: 'From', render: r => fmtDate(r.starts_on) }, { key: 'ends_on', label: 'Until', render: r => (r.ends_on ? fmtDate(r.ends_on) : 'Lifted by order') }]} />;

const OrderPaper = ({ o, me }) => (
  <div className="space-y-3 rounded-xl border border-bark-500/20 p-5">
    <div className="flex justify-between gap-3 border-b border-bark-500/15 pb-3"><div><p className="text-lg font-bold text-gray-900">Quarantine order</p><p className="text-xs text-gray-600">Animal Health Act, section 21, as named on form DVFS/009</p></div><div className="text-right text-sm"><p className="font-bold text-gray-900">{o.ref}</p>{me.is_demo && <p className="text-xs text-gray-600">Demo data</p>}</div></div>
    <Facts rows={[['Property', o.property_name], o.responsible && ['Responsible person', o.responsible], o.contact && ['Contact', o.contact], ['Animals covered', `${num(o.animals)} ${o.species.toLowerCase()}`], ['Land', o.land], ['District', `${o.district}, ${o.province}`],
      ['Problem', o.problem], ['Period', `${fmtDate(o.starts_on)} to ${o.ends_on ? fmtDate(o.ends_on) : 'when lifted by order'}`], ['Dipping', o.stops_dipping ? 'Stopped' : 'May continue'], o.case_ref && ['Case', o.case_ref]]} />
    <div><p className="text-xs text-gray-600">Conditions</p><p className="whitespace-pre-line text-sm text-gray-900">{o.conditions}</p></div>
    <p className="border-t border-bark-500/15 pt-3 text-sm text-gray-900"><b>{o.signer}</b>, {o.designation}, {o.station}<br />Signed {fmtTime(o.signed_at)}</p>
    {o.lifted_at && <p className="text-sm text-gray-900"><b>Lifted</b> {fmtTime(o.lifted_at)} by {o.lifter}. {o.lift_reason}</p>}
  </div>
);

function NewOrder({ token, me, d, onBack, onDone }) {
  const [f, setF] = useState({ property_name: `${d.tankName} communal dip tank`, responsible: '', contact: '', land: '', animals: '', species: d.species || 'Cattle', problem: `Suspected ${d.disease.toLowerCase()}`, starts_on: zwToday(), ends_on: '',
    conditions: 'No cloven-hoofed animals may enter or leave.\nNo dipping or gathering of herds.\nReport new cases the same day.', stops_dipping: true });
  const [confirm, setConfirm] = useState(false);
  const a = useAction();
  const bind = (k, more = {}) => ({ className: input, value: f[k], onChange: e => setF({ ...f, [k]: e.target.value }), ...more });
  return (
    <Page back="Orders" onBack={onBack} title={`Quarantine order for ${d.tankName}`} sub="Form DVFS/009. Record what the order actually covers.">
      <Panel className="pt-5"><div className="grid gap-4 sm:grid-cols-2">
        <Field label="Property"><input {...bind('property_name')} /></Field><Field label="Responsible person"><input {...bind('responsible')} /></Field>
        <Field label="Contact number"><input {...bind('contact', { inputMode: 'tel' })} /></Field><Field label="Land covered"><input {...bind('land', { placeholder: 'For example: grazing used by this dip tank' })} /></Field>
        <Field label="Animals covered" hint={`${num(d.census)} cattle are registered at this dip tank. Enter the number the order covers.`}><input {...bind('animals', { type: 'number', min: 1, inputMode: 'numeric' })} /></Field><Field label="Problem"><input {...bind('problem')} /></Field>
        <Field label="From"><input {...bind('starts_on', { type: 'date', min: zwToday() })} /></Field><Field label="Until" hint="Leave empty if it stays until lifted"><input {...bind('ends_on', { type: 'date', min: f.starts_on })} /></Field>
        <Field label="Conditions" className="sm:col-span-2"><textarea {...bind('conditions', { rows: 4 })} /></Field>
        <label className="flex min-h-11 items-center gap-3 text-sm text-gray-900 sm:col-span-2"><input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" checked={f.stops_dipping} onChange={e => setF({ ...f, stops_dipping: e.target.checked })} />Dipping stops while this order is in force</label>
      </div></Panel>
      <Panel title="Sign">
        <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-gray-900"><input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" checked={confirm} onChange={e => setConfirm(e.target.checked)} />I sign this order as {me.label}.</label>
        <p className="mb-3 text-xs text-gray-600">Movement requests from this dip tank will be stopped as soon as you sign.</p>{a.note}
        <Button className="mt-3" loading={a.busy} disabled={!confirm || a.busy} onClick={() => a.run(async () => { await call(token, '/dvs/orders', { method: 'POST', body: { ...f, tank_id: d.tank, incident_id: d.case, confirm } }); onDone(); })}>Sign order</Button>
      </Panel>
    </Page>
  );
}

// ── movement requests ──
export const STATE = { held: ['On hold', 'quarantine'], stopped: ['Stopped by a check', 'sick'], checks: ['Checks to finish', 'review'], ready: ['Ready to sign', 'healthy'], issued: ['Issued', 'healthy'], rejected: ['Refused', 'neutral'] };
export const animals = p => [...['bulls', 'cows', 'oxen', 'steers', 'calves', 'goats', 'sheep', 'pigs'].filter(k => p[k]).map(k => `${p[k]} ${p[k] === 1 && !['sheep'].includes(k) ? { oxen: 'ox', calves: 'calf' }[k] || k.slice(0, -1) : k}`), p.other_count ? `${p.other_count} ${p.other_description || 'other'}` : null].filter(Boolean).join(', ') || p.species;
const Mark = ({ s }) => (s === 'ok' ? <Check size={17} className="shrink-0 text-green-700" aria-label="Clear" /> : s === 'stop' ? <Cross size={17} className="shrink-0 text-red-700" aria-label="Stops the movement" /> : <Clock size={17} className="shrink-0 text-amber-700" aria-label="Not finished" />);

export function Movement({ token, me }) {
  const s = useData(token, '/dvs/permits');
  const [sheet, setSheet] = useState(null);     // { kind, p }
  return (
    <Page title="Movement requests" sub="Farmers' requests, checked against the orders and rules in force. An officer decides.">
      <Load state={s}>{d => {
        const waiting = d.permits.filter(p => p.status === 'pending'), done = d.permits.filter(p => p.status !== 'pending');
        return (
          <>
            {waiting.length === 0 && <Notice tone="green">No requests are waiting.</Notice>}
            <div className="grid gap-5 lg:grid-cols-2 items-start">
              {waiting.map(p => (
                <Panel key={p.id} title={animals(p)} sub={`${p.from_district} to ${p.to_district}, ${p.period_days} days. ${p.route_method || ''}`} action={<StatusBadge size="sm" status={STATE[p.state][0]} tone={STATE[p.state][1]} />}>
                  <p className="text-sm text-gray-700">{p.owner_name}, {p.owner_phone}. Asked {fmtDate(p.created_at)}{p.review.purpose ? `, for ${p.review.purpose}` : ''}.</p>
                  <ul className="mt-3 divide-y divide-bark-500/8 border-y border-bark-500/8">{p.checks.map(c => <li key={c.label} className="flex gap-3 py-2.5 text-sm"><Mark s={c.state} /><span><b className="text-gray-900">{c.label}</b><span className="block text-gray-700">{c.detail}</span></span></li>)}</ul>
                  <div className="mt-4 flex flex-wrap gap-2">
                    {p.state === 'ready' && d.can_sign && <Button size="sm" onClick={() => setSheet({ kind: 'sign', p })}>Sign permit</Button>}
                    <Button size="sm" variant="secondary" onClick={() => setSheet({ kind: 'origin', p })}>{p.review.origin_tank_id ? 'Change origin' : 'Record origin'}</Button>
                    <Button size="sm" variant="secondary" onClick={() => setSheet({ kind: 'inspect', p })}>Record inspection</Button>
                    <Button size="sm" variant="secondary" onClick={() => setSheet({ kind: p.review.held ? 'release' : 'hold', p })}>{p.review.held ? 'Remove hold' : 'Put on hold'}</Button>
                    <Button size="sm" variant="ghost" onClick={() => setSheet({ kind: 'refuse', p })}>Refuse</Button>
                  </div>
                  {p.history.length > 0 && <details className="mt-3"><summary className="min-h-10 cursor-pointer py-2 text-sm font-semibold text-bark-600">History</summary><History items={p.history} /></details>}
                </Panel>))}
            </div>
            {done.length > 0 && <Panel title="Decided in the last 60 days" flush><Table rows={done} cols={[{ key: 'a', label: 'Animals', render: animals }, { key: 'state', label: 'Decision', render: p => <StatusBadge size="sm" status={STATE[p.state][0]} tone={STATE[p.state][1]} /> }, { key: 'permit_number', label: 'Permit' },
              { key: 'r', label: 'Route', render: p => `${p.from_district} to ${p.to_district}` }, { key: 'owner_name', label: 'Owner' }, { key: 'vet_name', label: 'By' }]} /></Panel>}
            <Rules token={token} me={me} />
            {sheet && <PermitSheet token={token} me={me} {...sheet} tanks={d.tanks} onClose={() => setSheet(null)} onDone={() => { setSheet(null); s.reload(); }} />}
          </>);
      }}</Load>
    </Page>
  );
}

const PermitSheet = ({ token, me, kind, p, tanks, onClose, onDone }) => {
  const a = useAction();
  const here = tanks.filter(t => t.district.toLowerCase() === p.from_district.trim().toLowerCase());
  const [f, setF] = useState({ tank_id: p.review.origin_tank_id || '', purpose: p.review.purpose || '', inspected_on: zwToday(), result: 'pass', cull_confirmed: false, note: '', reason: kind === 'hold' ? (p.checks.find(c => c.state === 'stop')?.detail || '') : '' });
  const sig = useRef(null);
  const [signed, setSigned] = useState(false);
  const set = k => e => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });
  const review = body => call(token, `/dvs/permits/${p.id}/review`, { method: 'POST', body });
  const go = () => a.run(async () => {
    if (kind === 'refuse') await call(token, `/movement-permits/${p.id}/reject`, { method: 'PATCH', body: { reason: f.reason } });
    else if (kind === 'sign') {
      const form = new FormData();
      form.append('signature', sig.current, 'signature.png'); form.append('vet_rank', 'POSTING');
      await call(token, `/movement-permits/${p.id}/issue`, { method: 'POST', form });
    } else await review({ action: kind, ...f });
    onDone();
  });
  const T = { origin: ['Where the animals come from', 'Save'], inspect: ['Inspection', 'Save inspection'], hold: ['Put on hold', 'Hold and tell the farmer'], release: ['Remove the hold', 'Remove hold'], refuse: ['Refuse the request', 'Refuse and tell the farmer'], sign: ['Sign the permit', 'Sign and issue'] }[kind];
  return (
    <Sheet title={T[0]} onClose={onClose}>
      <p className="text-sm text-gray-700">{animals(p)}, {p.from_district} to {p.to_district}</p>
      {kind === 'origin' && <>
        <Field label="Dip tank of origin"><select className={input} value={f.tank_id} onChange={set('tank_id')}><option value="">Choose</option>{here.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
        <Field label="Reason for the movement"><select className={input} value={f.purpose} onChange={set('purpose')}><option value="">Choose</option>{['breeding', 'slaughter', 'sale', 'grazing', 'other'].map(x => <option key={x} value={x}>{x[0].toUpperCase() + x.slice(1)}</option>)}</select></Field>
        {p.review.inspection && <Notice>Changing the origin clears the inspection already recorded.</Notice>}</>}
      {kind === 'inspect' && <>
        <div className="grid grid-cols-2 gap-3"><Field label="Date"><input type="date" max={zwToday()} className={input} value={f.inspected_on} onChange={set('inspected_on')} /></Field><Field label="Result"><select className={input} value={f.result} onChange={set('result')}><option value="pass">Passed</option><option value="fail">Failed</option></select></Field></div>
        {p.review.purpose === 'slaughter' && <label className="flex min-h-11 items-center gap-3 text-sm text-gray-900"><input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" checked={f.cull_confirmed} onChange={set('cull_confirmed')} />I confirm any breeding animals are culls</label>}
        <Field label={f.result === 'fail' ? 'Why it failed' : 'Note'}><textarea rows={2} className={input} value={f.note} onChange={set('note')} /></Field></>}
      {['hold', 'release', 'refuse'].includes(kind) && <Field label="Reason" hint={kind === 'hold' ? 'The farmer sees this. A hold is not a refusal.' : kind === 'refuse' ? 'The farmer sees this. The request is closed.' : undefined}><textarea rows={3} className={input} value={f.reason} onChange={set('reason')} /></Field>}
      {kind === 'sign' && <><p className="text-sm text-gray-900">Signed as {me.label}, rank {me.permit_rank}.</p><SignaturePad height={130} onChange={b => { sig.current = b; setSigned(!!b); }} /></>}
      {a.note}
      <Button className="w-full" variant={kind === 'refuse' ? 'danger' : 'primary'} loading={a.busy} disabled={a.busy || (kind === 'sign' && !signed) || (['hold', 'release', 'refuse'].includes(kind) && !f.reason.trim())} onClick={go}>{T[1]}</Button>
    </Sheet>
  );
};

export function Rules({ token, me, page }) {
  const s = useData(token, '/dvs/rules');
  const [edit, setEdit] = useState(null);
  const [reason, setReason] = useState('');
  const a = useAction();
  const list = (
    <Load state={s}>{rows => (
      <div className="grid gap-5 lg:grid-cols-2 items-start">{rows.map(r => (
        <Panel key={r.id} title={r.title} action={<StatusBadge size="sm" status={r.active ? 'In force' : 'Off'} tone={r.active ? 'sick' : 'neutral'} />}>
          <p className="text-sm text-gray-800">{r.detail}</p><p className="mt-2 text-xs text-gray-600">{r.active && r.starts_on ? `Since ${fmtDate(r.starts_on)}. ` : ''}{r.source}</p>
          {me.level === 'national' && <Button size="sm" variant="secondary" className="mt-3" onClick={() => { setEdit(r); setReason(''); }}>{r.active ? 'Switch off' : 'Switch on'}</Button>}
          {page && <div className="mt-4"><History items={r.history} /></div>}
        </Panel>))}
        {rows.length === 0 && <p className="text-sm text-gray-600">No movement rules are set.</p>}
      </div>)}</Load>);
  return (
    <>
      {page ? <Page title="Movement rules" sub="Every movement request in the country is checked against the rules in force.">{list}</Page> : <div className="space-y-3"><h2 className="text-base font-bold text-gray-900">Movement rules</h2>{list}</div>}
      {edit && <Sheet title={edit.active ? 'Switch this rule off' : 'Switch this rule on'} onClose={() => setEdit(null)}>
        <p className="text-sm text-gray-800">{edit.title}</p><Notice>This changes the checks for every province and district at once, and tells their offices.</Notice>
        <Field label="Directive number or reason"><input className={input} value={reason} onChange={e => setReason(e.target.value)} /></Field>{a.note}
        <Button className="w-full" disabled={!reason.trim() || a.busy} onClick={() => a.run(async () => { await call(token, `/dvs/rules/${edit.id}`, { method: 'POST', body: { active: !edit.active, reason } }); setEdit(null); s.reload(); })}>{edit.active ? 'Switch off' : 'Switch on'}</Button>
      </Sheet>}
    </>
  );
}
