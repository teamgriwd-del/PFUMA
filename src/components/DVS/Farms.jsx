// Registered PFUMA farms in the officer's area: the desk on the overview (farms,
// movement permits, clearances, group visits, outbreaks, messages) and the farm page.
import React, { useRef, useState } from 'react';
import { MessageSquare, PhoneCall, Search } from 'lucide-react';
import { Button, StatCard, StatusBadge, cx } from '../ui';
import SignaturePad from '../SignaturePad';
import { DOSAGE_RATES } from '../HealthManagement/dosageData';
import { call, useData, num, fmtDate, fmtDay, zwToday } from './lib';
import { Page, Load, Panel, Table, Field, Facts, Notice, Sheet, useAction, input } from './parts';
import { animals, STATE } from './Control';

const Contact = ({ id, phone, subject, message }) => (id || phone ? (
  <span className="flex flex-wrap gap-x-4">
    {id && <button onClick={() => message({ startConversationWith: id, subject })} className="inline-flex min-h-10 items-center gap-1.5 text-sm font-semibold text-bark-600 hover:underline"><MessageSquare size={14} aria-hidden="true" />Message</button>}
    {phone && <a href={`tel:${phone}`} className="inline-flex min-h-10 items-center gap-1.5 text-sm font-semibold text-bark-600 hover:underline"><PhoneCall size={14} aria-hidden="true" />{phone}</a>}
  </span>) : null);

const Rows = ({ items, empty, children, max = 5, more }) => {
  const [all, setAll] = useState(false);
  if (!items.length) return <p className="px-5 pb-5 text-sm text-gray-500">{empty}</p>;
  return <ul className="divide-y divide-bark-500/8 border-t border-bark-500/8">{items.slice(0, all ? items.length : max).map(children)}
    {items.length > max && !all && <li><button onClick={more || (() => setAll(true))} className="min-h-11 w-full px-5 py-3 text-sm font-semibold text-bark-500 hover:bg-bark-50">Show all {items.length}</button></li>}</ul>;
};

const farmCols = (me) => [
  { key: 'farm', label: 'Farm' },
  me.level !== 'national' && { key: 'owner', label: 'Farmer' },
  { key: 'district', label: 'District', render: r => (me.level === 'national' ? `${r.district || '–'}, ${r.province || '–'}` : r.district || '–') },
  { key: 'animals', label: 'Animals', num: true },
  { key: 'cattle', label: 'Cattle', num: true },
  { key: 'last_record', label: 'Last record', render: r => (r.last_record ? fmtDay(r.last_record) : 'None yet') },
  { key: 'permits_waiting', label: 'Permits waiting', num: true },
].filter(Boolean);

export const FarmStats = ({ d, me, go }) => {
  const live = d.outbreaks.filter(o => o.verified_status === 'verified').length, asked = d.outbreaks.length - live;
  const stopped = d.permits.filter(p => p.state === 'stopped' || p.state === 'held').length;
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
      <StatCard label="Registered farms" value={num(d.totals.farms)} sub={`${num(d.totals.animals)} animals`} onClick={() => go('farms')} />
      <StatCard label="Permits waiting" value={d.permits.length} sub={stopped ? `${stopped} stopped or on hold` : 'None stopped'} onClick={['district', 'province'].includes(me.level) ? () => go('movement') : undefined} />
      <StatCard label="Clearances to witness" value={d.clearances.length} sub="ZRP Form 392, Part D" />
      <StatCard label="Outbreak alerts" value={live} sub={asked ? `${asked} waiting for head office` : 'Sent to farmers'} tone={live ? 'alert' : 'neutral'} />
    </div>
  );
};

export function FarmDesk({ d, me, token, go, message, reload }) {
  const [sheet, setSheet] = useState(null);      // { kind, x }
  const claim = useAction();
  const national = me.level === 'national', decides = ['district', 'province'].includes(me.level);
  const done = () => { setSheet(null); reload(); };
  const live = d.outbreaks.filter(o => o.verified_status === 'verified'), asked = d.outbreaks.filter(o => o.verified_status === 'pending');
  return (
    <>
      <div className="grid gap-5 lg:grid-cols-2 items-start">
        <Panel title={national ? 'Registered farms by province' : 'Registered farms'} sub={`${d.totals.recording} of ${d.totals.farms} made a record in the last 7 days`} flush
          action={<Button size="sm" variant="secondary" onClick={() => go('farms')}>{national ? 'See the farms' : 'All farms'}</Button>}>
          {national
            ? <Table rowKey="name" rows={d.groups} onRow={r => go('farms', { group: r.name })} total={{ farms: d.totals.farms, animals: d.totals.animals, permits: d.permits.length }} cols={[{ key: 'name', label: 'Province' }, { key: 'farms', label: 'Farms', num: true }, { key: 'animals', label: 'Animals', num: true }, { key: 'permits', label: 'Permits waiting', num: true }]} />
            : <Rows items={[...d.farms].sort((a, b) => b.permits_waiting - a.permits_waiting || b.animals - a.animals)} max={6} empty="No farms are registered in your area yet." more={() => go('farms')}>{f => (
              <li key={f.id}><button onClick={() => go('farms', { farm: f.id })} className="flex min-h-14 w-full items-center gap-3 px-5 py-3 text-left hover:bg-bark-50/70">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-bark-50 text-sm font-bold text-bark-600" aria-hidden="true">{f.farm[0]}</span>
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-semibold text-gray-900">{f.farm}</span>
                  <span className="block text-sm text-gray-600">{f.farm === f.owner ? '' : `${f.owner}, `}{f.district}</span></span>
                <span className="shrink-0 text-right text-sm text-gray-700">{num(f.animals)} animals{f.permits_waiting > 0 && <span className="block text-xs font-semibold text-orange-800">{f.permits_waiting} permit{f.permits_waiting > 1 ? 's' : ''} waiting</span>}</span>
              </button></li>)}</Rows>}
        </Panel>

        <Panel title="Movement permits waiting" sub={decides ? undefined : national ? 'Provinces and districts decide these' : 'The district office decides these'} flush
          action={decides && d.permits.length > 0 && <Button size="sm" onClick={() => go('movement')}>Check and sign</Button>}>
          <Rows items={d.permits} empty="No requests are waiting." more={decides ? () => go('movement') : undefined}>{p => (
            <li key={p.id} className="px-5 py-3.5">
              <span className="flex flex-wrap items-center justify-between gap-2"><span className="text-sm font-semibold text-gray-900">{animals(p)}</span><StatusBadge size="sm" status={STATE[p.state][0]} tone={STATE[p.state][1]} /></span>
              <span className="block text-sm text-gray-700">{p.from_district} to {p.to_district}{p.owner ? `, ${p.owner}` : ''}. Asked {fmtDay(p.created_at)}.</span>
              {p.why && <span className="block text-sm text-gray-600">{p.why}</span>}
              <Contact id={p.owner_id} phone={p.phone} subject="Movement permit" message={message} />
            </li>)}</Rows>
        </Panel>

        <Panel title="Outbreak alerts to farmers" sub="Head office confirms a report before farmers are alerted" flush
          action={!national && <Button size="sm" variant="secondary" onClick={() => setSheet({ kind: 'outbreak' })}>Ask for an alert</Button>}>
          <Rows items={[...asked, ...live]} empty="No outbreak alerts are active.">{o => (
            <li key={o.id} className="px-5 py-3.5">
              <span className="flex flex-wrap items-center justify-between gap-2"><span className="text-sm font-semibold text-gray-900">{o.disease_name}, {o.district ? `${o.district}, ` : ''}{o.province}</span>
                <StatusBadge size="sm" status={o.verified_status === 'verified' ? 'Farmers alerted' : 'Waiting for head office'} tone={o.verified_status === 'verified' ? 'sick' : 'review'} /></span>
              {o.details && <span className="block text-sm text-gray-700">{o.details}</span>}
              <span className="block text-xs text-gray-500">{o.reporter}, {fmtDate(o.created_at)}</span>
              {national && o.verified_status === 'pending' && <Button size="sm" className="mt-2" onClick={() => setSheet({ kind: 'verify', x: o })}>Decide</Button>}
            </li>)}</Rows>
        </Panel>

        <Panel title="Message farmers" sub={`Goes to every registered farmer in ${national ? 'the country, or in one province' : me.level === 'province' ? 'the province, or in one district' : 'your district'}`}>
          <Button size="sm" variant="secondary" disabled={!d.totals.farms} onClick={() => setSheet({ kind: 'broadcast' })}>Write a message</Button>
        </Panel>

        <Panel title="Sale clearances to witness" sub="The vet line on ZRP Form 392, Part D" flush>
          <Rows items={d.clearances} empty="Nothing is waiting for a vet's signature.">{x => (
            <li key={x.id} className="px-5 py-3.5">
              <span className="block text-sm font-semibold text-gray-900">{x.animal}, {x.species.toLowerCase()}{x.tag_id ? `, tag ${x.tag_id}` : ''}</span>
              <span className="block text-sm text-gray-700">{x.seller ? `${x.seller}, ` : ''}{x.district}. Asked {fmtDay(x.created_at)}.</span>
              {!national && <span className="mt-1 flex flex-wrap items-center gap-4"><Button size="sm" variant="secondary" onClick={() => setSheet({ kind: 'witness', x })}>Witness and sign</Button><Contact id={x.seller_id} phone={x.phone} subject={x.animal} message={message} /></span>}
            </li>)}</Rows>
        </Panel>

        <Panel title="Group visits asked for" sub="One trip can serve a whole farmer group" flush>
          {claim.note && <div className="px-5 pb-3">{claim.note}</div>}
          <Rows items={d.visits} empty="No farmer group is waiting for a visit.">{v => (
            <li key={v.id} className="px-5 py-3.5">
              <span className="block text-sm font-semibold text-gray-900">{v.reason}</span>
              <span className="block text-sm text-gray-700">{v.cooperative}, {v.district || v.province}{v.dip_tank_location ? `, ${v.dip_tank_location}` : ''}{v.preferred_date ? `. Wanted ${fmtDate(v.preferred_date)}` : ''}.</span>
              {!national && <span className="mt-1 flex flex-wrap items-center gap-4">
                <Button size="sm" variant="secondary" disabled={claim.busy} onClick={() => claim.run(async () => { await call(token, `/vet-requests/${v.id}/${v.mine ? 'complete' : 'claim'}`, { method: 'PATCH' }); reload(); })}>{v.mine ? 'Mark visit done' : 'Take this visit'}</Button>
                <Contact id={v.requested_by} subject={v.cooperative} message={message} /></span>}
            </li>)}</Rows>
        </Panel>
      </div>
      {sheet?.kind === 'witness' && <Witness token={token} me={me} x={sheet.x} onClose={() => setSheet(null)} onDone={done} />}
      {sheet?.kind === 'outbreak' && <AskAlert token={token} me={me} onClose={() => setSheet(null)} onDone={done} />}
      {sheet?.kind === 'verify' && <Decide token={token} o={sheet.x} onClose={() => setSheet(null)} onDone={done} />}
      {sheet?.kind === 'broadcast' && <Broadcast token={token} d={d} national={national} onClose={() => setSheet(null)} />}
    </>
  );
}

const Witness = ({ token, me, x, onClose, onDone }) => {
  const a = useAction(), sig = useRef(null), [ok, setOk] = useState(false);
  return (
    <Sheet title="Witness this sale clearance" onClose={onClose}>
      <Facts cols={1} rows={[['Animal', `${x.animal}, ${x.species.toLowerCase()}`], ['Tag', x.tag_id], ['Brand', x.brand_id], ['Seller', x.seller], ['Farm', x.farm], x.buyer_name && ['Buyer', x.buyer_name], x.buyer_destination && ['Going to', x.buyer_destination]]} />
      <p className="text-sm text-gray-900">Signed as {me.label}. The police make the final decision.</p>
      <SignaturePad height={130} onChange={b => { sig.current = b; setOk(!!b); }} />{a.note}
      <Button className="w-full" loading={a.busy} disabled={!ok || a.busy} onClick={() => a.run(async () => {
        const form = new FormData(); form.append('role', 'vet'); form.append('signature', sig.current, 'signature.png');
        await call(token, `/clearances/${x.id}/signature`, { method: 'POST', form }); onDone();
      })}>Sign as witness</Button>
    </Sheet>
  );
};

const AskAlert = ({ token, me, onClose, onDone }) => {
  const a = useAction();
  const [f, setF] = useState({ disease_name: '', district: me.level === 'province' ? '' : me.level === 'district' ? me.unit_name : '', affected_farms: '', animals_at_risk: '', details: '' });
  const b = k => ({ className: input, value: f[k], onChange: e => setF({ ...f, [k]: e.target.value }) });
  return (
    <Sheet title="Ask head office to alert farmers" onClose={onClose}>
      <p className="text-sm text-gray-700">Farmers see nothing until head office confirms it. A sick animal still needs a disease report and form 002.</p>
      <Field label="Disease"><input {...b('disease_name')} /></Field>
      <Field label="District"><input {...b('district')} /></Field>
      <div className="grid grid-cols-2 gap-3"><Field label="Farms affected"><input type="number" min={0} inputMode="numeric" {...b('affected_farms')} /></Field><Field label="Animals at risk"><input {...b('animals_at_risk')} /></Field></div>
      <Field label="What farmers should do"><textarea rows={3} {...b('details')} /></Field>{a.note}
      <Button className="w-full" loading={a.busy} disabled={a.busy || !f.disease_name.trim()} onClick={() => a.run(async () => { await call(token, '/outbreaks', { method: 'POST', body: { ...f, affected_farms: Number(f.affected_farms) || 0 } }); onDone(); })}>Send to head office</Button>
    </Sheet>
  );
};

const Decide = ({ token, o, onClose, onDone }) => {
  const a = useAction();
  const go = action => a.run(async () => { await call(token, `/outbreaks/${o.id}/verify`, { method: 'PATCH', body: { action } }); onDone(); });
  return (
    <Sheet title={`${o.disease_name}, ${o.province}`} onClose={onClose}>
      <Facts cols={1} rows={[['District', o.district || '–'], ['Farms affected', o.affected_farms || '–'], ['Animals at risk', o.animals_at_risk || '–'], ['Reported by', o.reporter], ['Reported', fmtDate(o.created_at)]]} />
      {o.details && <p className="text-sm text-gray-900">{o.details}</p>}
      <Notice>If you confirm, every registered farmer in {o.province} gets this alert straight away.</Notice>{a.note}
      <div className="grid grid-cols-2 gap-3"><Button variant="secondary" disabled={a.busy} onClick={() => go('reject')}>Don't alert</Button><Button loading={a.busy} disabled={a.busy} onClick={() => go('verify')}>Confirm and alert</Button></div>
    </Sheet>
  );
};

const Broadcast = ({ token, d, national, onClose }) => {
  const a = useAction(), [f, setF] = useState({ part: '', title: '', message: '' }), [sent, setSent] = useState(null);
  const to = f.part ? d.groups.find(g => g.name === f.part)?.farms : d.totals.farms;
  const b = k => ({ className: input, value: f[k], onChange: e => setF({ ...f, [k]: e.target.value }) });
  if (sent !== null) return <Sheet title="Message farmers" onClose={onClose}><Notice tone="green">Sent to {sent} farmer{sent === 1 ? '' : 's'} in PFUMA.</Notice><Button className="w-full" onClick={onClose}>Done</Button></Sheet>;
  return (
    <Sheet title="Message farmers" onClose={onClose}>
      {d.groups.length > 1 && <Field label="Who gets it"><select {...b('part')}><option value="">{national ? 'Every province' : 'My whole area'}</option>{d.groups.map(g => <option key={g.name} value={g.name}>{g.name}</option>)}</select></Field>}
      <Field label="Title"><input maxLength={120} {...b('title')} /></Field>
      <Field label="Message" hint={`${f.message.length} of 300`}><textarea rows={4} maxLength={300} {...b('message')} /></Field>{a.note}
      <Button className="w-full" loading={a.busy} disabled={a.busy || !f.message.trim()} onClick={() => a.run(async () => { setSent((await call(token, '/dvs/broadcast', { method: 'POST', body: f })).sent); })}>Send to {to} farmer{to === 1 ? '' : 's'}</Button>
    </Sheet>
  );
};

const Medicine = ({ token, farm, list, onClose }) => {
  const names = Object.keys(DOSAGE_RATES);
  const a = useAction(), [f, setF] = useState({ animal: '', medicine: names[0], frequency: '', notes: '' }), [sent, setSent] = useState(false);
  const x = list.find(i => i.id === Number(f.animal)), med = DOSAGE_RATES[f.medicine];
  const dose = x?.current_weight ? Math.min(med.maxDose || Infinity, (Number(x.current_weight) / med.per) * med.rate) : null;
  const b = k => ({ className: input, value: f[k], onChange: e => setF({ ...f, [k]: e.target.value }) });
  return (
    <Sheet title="Recommend medicine" onClose={onClose}>
      {sent ? <><Notice tone="green">Sent to {farm.owner}.</Notice><Button className="w-full" onClick={onClose}>Done</Button></> : <>
        <Field label="Animal"><select {...b('animal')}><option value="">Choose</option>{list.map(i => <option key={i.id} value={i.id}>{i.name}, {i.species.toLowerCase()}, {i.current_weight ? `${num(i.current_weight)} kg` : 'no weight'}</option>)}</select></Field>
        <Field label="Medicine"><select {...b('medicine')}>{names.map(n => <option key={n}>{n}</option>)}</select></Field>
        {x && (dose === null ? <Notice>This animal has no weight recorded, so PFUMA can't work out a dose.</Notice> : <Notice title={`${dose.toFixed(1)} ml`}>Worked out from its last recorded weight. Check it before you send.</Notice>)}
        <Field label="How often"><input placeholder={med.frequency} {...b('frequency')} /></Field>
        <Field label="Notes for the farmer"><textarea rows={2} {...b('notes')} /></Field>{a.note}
        <Button className="w-full" loading={a.busy} disabled={a.busy || dose === null} onClick={() => a.run(async () => { await call(token, '/medication-recommendations', { method: 'POST', body: { animal_id: x.id, medicine_name: f.medicine, dose_ml: Number(dose.toFixed(1)), frequency: f.frequency || med.frequency, notes: f.notes } }); setSent(true); })}>Send to the farmer</Button></>}
    </Sheet>
  );
};

function FarmPage({ token, me, id, go, message }) {
  const s = useData(token, `/dvs/farms/${id}`), [med, setMed] = useState(false);
  const national = me.level === 'national';
  return (
    <Load state={s}>{({ farm: f, animals: list, events, permits }) => (
      <Page title={f.farm} sub={`${f.owner && f.owner !== f.farm ? `${f.owner}, ` : ''}${f.district || ''}, ${f.province}`} back="All farms" onBack={() => go('farms')}
        action={!national && list.length > 0 && <Button variant="secondary" onClick={() => setMed(true)}>Recommend medicine</Button>}>
        <Contact id={national ? null : f.id} phone={f.phone} subject="Consultation" message={message} />
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
          <StatCard label="Animals" value={num(f.animals)} sub={`${num(f.cattle)} cattle`} />
          <StatCard label="Vaccination overdue" value={list.filter(a => a.due && a.due < zwToday()).length} sub="By the farm's own records" />
          <StatCard label="Permits waiting" value={f.permits_waiting} sub={`${permits.length} asked for in total`} />
          <StatCard label="Last record" value={f.last_record ? fmtDay(f.last_record) : 'None'} sub={f.verification_status === 'verified' ? 'Farmer verified' : 'Farmer not yet verified'} />
        </div>
        <Panel title="Animals" flush><Table rows={list} empty="No animals are registered" cols={[
          { key: 'name', label: 'Name' }, { key: 'species', label: 'Species' }, { key: 'breed', label: 'Breed' }, { key: 'tag_id', label: 'Tag' }, { key: 'brand_id', label: 'Brand' },
          { key: 'current_weight', label: 'Weight', num: true, render: r => (r.current_weight ? `${num(r.current_weight)} kg` : '–') },
          { key: 'last_event', label: 'Last record', render: r => (r.last_event ? `${r.last_event.event_type}, ${fmtDay(r.last_event.event_date)}` : 'None') },
          { key: 'due', label: 'Next vaccination', render: r => (r.due ? <span className={cx(r.due < zwToday() && 'font-bold text-red-800')}>{fmtDate(r.due)}{r.due < zwToday() ? ', overdue' : ''}</span> : '–') }]} /></Panel>
        <div className="grid gap-5 lg:grid-cols-2 items-start">
          <Panel title="Movement permits" flush><Table rows={permits} empty="No permits asked for" cols={[
            { key: 'a', label: 'Animals', render: animals }, { key: 'r', label: 'Route', render: p => `${p.from_district} to ${p.to_district}` },
            { key: 'status', label: 'Status', render: p => <StatusBadge size="sm" status={{ pending: 'Waiting', issued: 'Issued', rejected: 'Refused' }[p.status] || p.status} tone={{ pending: 'review', issued: 'healthy' }[p.status] || 'neutral'} /> },
            { key: 'created_at', label: 'Asked', render: p => fmtDay(p.created_at) }]} /></Panel>
          <Panel title="Latest health records" flush><Table rows={events} empty="No health records yet" cols={[
            { key: 'event_type', label: 'Record' }, { key: 'animal', label: 'Animal' }, { key: 'event_date', label: 'Date', render: e => fmtDay(e.event_date) }]} /></Panel>
        </div>
        {med && <Medicine token={token} farm={f} list={list} onClose={() => setMed(false)} />}
      </Page>)}</Load>
  );
}

export default function Farms({ token, me, go, target, message }) {
  const s = useData(token, target?.farm ? null : '/dvs/farms');
  const [q, setQ] = useState(''), [group, setGroup] = useState(target?.group || '');
  if (target?.farm) return <FarmPage key={target.farm} token={token} me={me} id={target.farm} go={go} message={message} />;
  const by = me.level === 'national' ? 'province' : 'district';
  return (
    <Page title="Farms" sub={`Farms registered on PFUMA in ${me.level === 'national' ? 'the country' : me.level === 'province' ? me.station : `${me.level === 'district' ? me.unit_name : 'your'} district`}`}>
      <Load state={s}>{d => {
        const w = q.trim().toLowerCase();
        const rows = d.farms.filter(f => (!group || (f[by] || 'Not given') === group) && (!w || [f.farm, f.owner, f.district, f.phone].some(v => v?.toLowerCase().includes(w))));
        return (
          <Panel flush className="pt-4">
            <div className="flex flex-wrap items-center gap-3 px-5 pb-4">
              <label className="relative min-w-0 flex-1 sm:max-w-sm"><span className="sr-only">Search farms</span><Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" aria-hidden="true" />
                <input className={cx(input, '!pl-9')} placeholder={me.level === 'national' ? 'Farm or district' : 'Farm, farmer, district or phone'} value={q} onChange={e => setQ(e.target.value)} /></label>
              {d.groups.length > 1 && <select aria-label={by === 'province' ? 'Province' : 'District'} className={cx(input, '!w-auto')} value={group} onChange={e => setGroup(e.target.value)}><option value="">All {by}s</option>{d.groups.map(g => <option key={g.name}>{g.name}</option>)}</select>}
              <span className="text-sm text-gray-600">{rows.length} farm{rows.length === 1 ? '' : 's'}</span>
            </div>
            <Table rows={rows} empty="No farm matches" onRow={r => go('farms', { farm: r.id })} cols={farmCols(me)} />
          </Panel>);
      }}</Load>
    </Page>
  );
}
