// Country → province → district → dip tank → session. Every total opens down to the records.
import React, { useEffect, useState } from 'react';
import { Button, FilterSelect, StatCard } from '../ui';
import { useData, num, monthName, fmtDate, fmtDay, fmtTime, took, newKey, zwToday, RETURN_WORDS, FORM_WORDS, MOVE_WORDS } from './lib';
import { Page, Load, Panel, Table, Facts, Sheet, Field, input, useAction, Badge, Notice } from './parts';
import { areaCols, TankStatus } from './Home';

const SESSION = { complete: ['Completed', 'healthy'], stopped: ['Stopped early', 'sick'], cancelled: ['Cancelled', 'neutral'] };
const NEXT = { national: 'Province', province: 'District' };

export default function Area({ token, me, go, target, outbox }) {
  const [unit, setUnit] = useState(target?.unit || null);
  const [tank, setTank] = useState(typeof target === 'number' ? target : null);
  const [month, setMonth] = useState('');
  useEffect(() => { setUnit(target?.unit || null); setTank(typeof target === 'number' ? target : null); }, [target]);
  const s = useData(token, tank ? null : `/dvs/area?${unit ? `unit=${unit}&` : ''}${month ? `month=${month}` : ''}`);
  if (tank) return <Tank token={token} me={me} id={tank} go={go} outbox={outbox} onBack={() => setTank(null)} />;
  const now = zwToday().slice(0, 7);
  const months = Array.from({ length: 7 }, (_, i) => { const d = new Date(`${now}-15T12:00:00Z`); d.setUTCMonth(d.getUTCMonth() - i); return d.toISOString().slice(0, 7); });
  return (
    <Page title={s.data?.trail.length ? s.data.name : me.level === 'field' ? 'My dip tanks' : me.level === 'national' ? 'All provinces' : me.station}
      sub={s.data && `${num(s.data.totals.tanks)} dip tanks, ${num(s.data.totals.census)} cattle on the registers`}
      action={<FilterSelect label="Month" value={month || now} onChange={e => setMonth(e.target.value)} options={months.map(m => ({ value: m, label: monthName(m) }))} />}>
      <Load state={s}>{d => (
        <>
          {d.trail.length > 0 && (
            <nav aria-label="Area" className="flex flex-wrap items-center gap-1.5 text-sm">
              <button className="min-h-10 font-semibold text-bark-500 hover:underline" onClick={() => setUnit(null)}>{me.level === 'national' ? 'Zimbabwe' : me.unit_name}</button>
              {d.trail.map((x, i) => <React.Fragment key={x.id}><span className="text-gray-400">›</span>
                {i < d.trail.length - 1 ? <button className="min-h-10 font-semibold text-bark-500 hover:underline" onClick={() => setUnit(x.id)}>{x.name}</button> : <span className="font-semibold text-gray-900">{x.name}</span>}</React.Fragment>)}
            </nav>
          )}
          <Panel title={d.tanks.length ? `Dip tanks, ${monthName(d.month)}` : `${NEXT[d.kind]}s, ${monthName(d.month)}`} flush>
            {d.tanks.length ? (
              <Table rows={d.tanks} total={me.level === 'field' ? undefined : d.totals} onRow={r => setTank(r.id)} cols={[
                { key: 'name', label: 'Dip tank' }, { key: 'state', label: 'Now', render: r => <TankStatus t={r} /> },
                ...(me.level === 'field' ? [] : [{ key: 'ahmc', label: 'Centre' }]),
                { key: 'census', label: 'Cattle', num: true }, { key: 'sessions', label: 'Sessions', num: true }, { key: 'dipped', label: 'Dipped', num: true },
                { key: 'turnup', label: 'Turn-up', num: true, render: r => (r.turnup === null || r.turnup === undefined ? '–' : `${r.turnup}%`) },
                { key: 'sick', label: 'Sick', num: true }, { key: 'deaths', label: 'Dead', num: true },
                { key: 'litres', label: 'Chemical, L', num: true, render: r => (r.low_chemical ? <b className="text-orange-800">{num(r.litres)}</b> : num(r.litres)) },
                { key: 'last_return', label: `${monthName(d.last_month, false)} return`, render: r => <Badge of={RETURN_WORDS[r.last_return]} /> },
              ]} />
            ) : <Table rows={d.children} total={d.totals} onRow={r => setUnit(r.id)} cols={areaCols(d.last_month, NEXT[d.kind])} />}
          </Panel>
          <p className="text-xs text-gray-500">Turn-up is the average share of the herd dipped at each session. PFUMA works it out; it isn't a box on the DVS form.</p>
        </>
      )}</Load>
    </Page>
  );
}

export function Tank({ token, me, id, go, outbox, onBack }) {
  const s = useData(token, `/dvs/tanks/${id}`);
  const [session, setSession] = useState(null);
  const [form, setForm] = useState(null);    // 'chemical' or a stock card
  const { reload } = s;
  useEffect(() => { if (outbox.sentAt) reload(); }, [outbox.sentAt, reload]);
  const field = me.level === 'field';
  return (
    <Page back={field ? 'My dip tanks' : 'Dip tanks'} onBack={onBack} title={s.data ? `${s.data.tank.name} dip tank` : 'Dip tank'}
      sub={s.data && `${s.data.tank.ahmc}, ${s.data.tank.district}, ward ${s.data.tank.ward}`}
      action={field && s.data && <div className="flex flex-wrap gap-2"><Button disabled={!!s.data.stopped_reason} onClick={() => go('record', id)}>Record a dip session</Button><Button variant="secondary" onClick={() => go('sick', id)}>Report sick animals</Button></div>}>
      <Load state={s}>{d => (
        <>
          {d.stopped_reason && <Notice tone="red" title="Dipping is stopped">{d.stopped_reason}</Notice>}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <StatCard label="Cattle on register" value={num(d.tank.census)} sub={`${d.tank.stock_owners} stock owners`} />
            <StatCard label="Dipped this month" value={num(d.tank.dipped)} sub={`${d.tank.sessions} sessions${d.tank.turnup === null ? '' : `, ${d.tank.turnup}% turn-up`}`} />
            <StatCard label="Dip chemical" value={`${num(d.tank.litres)} L`} sub={d.tank.sessions_left === null ? 'No use recorded yet' : `About ${d.tank.sessions_left} more session${d.tank.sessions_left === 1 ? '' : 's'}`} tone={d.tank.low_chemical ? 'alert' : 'neutral'} />
            <StatCard label="Open disease cases" value={d.tank.open_cases} sub={`${d.tank.reports} reported this month`} tone={d.tank.open_cases ? 'alert' : 'neutral'} />
          </div>
          <div className="grid gap-5 lg:grid-cols-[1.5fr_1fr] items-start">
            <Panel title="Dip sessions" flush>
              <Table rows={d.sessions} onRow={r => setSession(r.id)} empty="No sessions recorded" cols={[
                { key: 'held_on', label: 'Date', render: r => fmtDate(r.held_on) }, { key: 'status', label: 'Status', render: r => <Badge of={SESSION[r.status]} /> },
                { key: 'owners_seen', label: 'Owners', num: true }, { key: 'cattle_dipped', label: 'Cattle', num: true }, { key: 'goats_dipped', label: 'Goats', num: true }, { key: 'sheep_dipped', label: 'Sheep', num: true }]} />
            </Panel>
            <div className="space-y-5 min-w-0">
              <Panel title="Monthly returns" flush>
                <Table rows={d.returns} rowKey="month" onRow={r => go('returns', { tank: id, month: r.month })} empty="None sent yet" cols={[
                  { key: 'month', label: 'Month', render: r => monthName(r.month) }, { key: 'status', label: 'Status', render: r => <Badge of={RETURN_WORDS[r.status]} /> }]} />
              </Panel>
              <Panel title="Disease reports" flush>
                <Table rows={d.cases} onRow={r => go('disease', r.id)} empty="None reported" cols={[
                  { key: 'ref', label: 'Case' }, { key: 'disease', label: 'Suspected' }, { key: 'sick', label: 'Sick', num: true },
                  { key: 'st', label: 'Status', render: r => (r.closed_at ? 'Closed' : <Badge of={FORM_WORDS[r.form_status]} />) }]} />
              </Panel>
            </div>
          </div>
          {d.cards.length > 0 && (
            <Panel title="Stock cards" sub={`${d.cards.length} owners`} flush>
              <Table rows={d.cards} onRow={field ? r => setForm(r) : undefined} cols={[
                { key: 'card_no', label: 'Card' }, { key: 'owner_name', label: 'Owner' }, { key: 'village', label: 'Village' },
                { key: 'cattle', label: 'Cattle', num: true }, { key: 'goats', label: 'Goats', num: true }, { key: 'sheep', label: 'Sheep', num: true }]} />
            </Panel>
          )}
          <div className="grid gap-5 lg:grid-cols-3 items-start">
            <Panel title="Dip chemical record" flush action={field && <Button size="sm" variant="secondary" onClick={() => setForm('chemical')}>Record a delivery</Button>}>
              <Table rows={d.chemical.map((x, i) => ({ ...x, id: i }))} empty="No entries" cols={[
                { key: 'on_date', label: 'Date', render: r => fmtDay(r.on_date) }, { key: 'kind', label: 'Entry', render: r => ({ opening: 'Opening stock', received: 'Received', used: 'Used' }[r.kind]) }, { key: 'litres', label: 'Litres', num: true }]} />
            </Panel>
            <Panel title="Herd changes" flush>
              <Table rows={d.moves.map((x, i) => ({ ...x, id: i }))} empty="No changes" cols={[
                { key: 'moved_on', label: 'Date', render: r => fmtDay(r.moved_on) }, { key: 'kind', label: 'Change', render: r => MOVE_WORDS[r.kind] }, { key: 'head', label: 'Cattle', num: true }]} />
            </Panel>
            <Panel title="About this dip tank">
              <Facts cols={1} rows={[['Brand code', d.tank.brand_code], ['Sector', d.tank.sector], ['Facility', d.tank.facility], ['FMD zone', d.tank.fmd_zone], ['Dip chemical', d.tank.product], ['Goats / sheep', `${num(d.tank.goats)} / ${num(d.tank.sheep)}`]]} />
            </Panel>
          </div>
          {session && <SessionSheet token={token} id={session} onClose={() => setSession(null)} go={go} />}
          {form === 'chemical' && <ChemicalForm tank={d.tank} outbox={outbox} onClose={() => setForm(null)} />}
          {form && form !== 'chemical' && <HerdForm card={form} outbox={outbox} onClose={() => setForm(null)} />}
        </>
      )}</Load>
    </Page>
  );
}

const SessionSheet = ({ token, id, onClose, go }) => {
  const s = useData(token, `/dvs/sessions/${id}`);
  return (
    <Sheet wide title={s.data ? `${s.data.tank.name}, ${fmtDate(s.data.session.held_on)}` : 'Dip session'} onClose={onClose}>
      <Load state={s}>{({ session: x, rows }) => (
        <>
          {x.reason && <Notice tone={x.status === 'stopped' ? 'red' : 'amber'} title={SESSION[x.status][0]}>{x.reason}</Notice>}
          <Facts rows={[['Cattle brought / dipped', `${num(x.cattle_brought)} / ${num(x.cattle_dipped)}`], ['Goats / sheep dipped', `${num(x.goats_dipped)} / ${num(x.sheep_dipped)}`], ['Owners seen', x.owners_seen],
            ['Chemical used', `${num(x.litres_used)} L`], ['Fees collected', `US$${Number(x.fees_usd).toFixed(2)}`], ['Recorded by', x.recorder], ['Saved on phone', fmtTime(x.saved_at)],
            ['Received', `${fmtTime(x.received_at)} (${took(x.saved_at, x.received_at)})`]]} />
          {x.cases.map(k => <button key={k.id} onClick={() => go('disease', k.id)} className="block w-full rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-left text-sm font-semibold text-red-900">{k.ref}: {k.disease}, {k.sick} sick, {k.deaths} dead ›</button>)}
          <div className="-mx-5"><Table rowKey="card_no" rows={rows} empty="Only the session totals were recorded" cols={[
            { key: 'card_no', label: 'Card' }, ...(rows[0]?.owner_name ? [{ key: 'owner_name', label: 'Owner' }] : []),
            { key: 'registered', label: 'On card', num: true }, { key: 'brought', label: 'Brought', num: true }, { key: 'dipped', label: 'Dipped', num: true }, { key: 'goats', label: 'Goats', num: true }, { key: 'note', label: 'Note' }]} /></div>
        </>
      )}</Load>
    </Sheet>
  );
};

const HerdForm = ({ card, outbox, onClose }) => {
  const [f, setF] = useState({ kind: 'birth', head: '', moved_on: zwToday(), note: '' });
  const [k] = useState(newKey);
  const a = useAction();
  const set = x => e => setF({ ...f, [x]: e.target.value });
  return (
    <Sheet title={`Card ${card.card_no}, ${card.owner_name}`} onClose={onClose}>
      <p className="text-sm text-gray-700">{card.cattle} cattle on this card.</p>
      <Field label="What changed"><select className={input} value={f.kind} onChange={set('kind')}>{Object.entries(MOVE_WORDS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Number of cattle"><input className={input} type="number" inputMode="numeric" min="1" value={f.head} onChange={set('head')} /></Field>
        <Field label="Date"><input className={input} type="date" max={zwToday()} value={f.moved_on} onChange={set('moved_on')} /></Field>
      </div>
      <Field label="Note (where to or from)"><input className={input} value={f.note} onChange={set('note')} /></Field>
      {a.note}
      <Button loading={a.busy} disabled={a.busy || !f.head} className="w-full" onClick={() => a.run(async () => { await outbox.send(`/dvs/cards/${card.id}/moves`, { client_key: k, ...f }, `Card ${card.card_no}: ${MOVE_WORDS[f.kind]} ${f.head}`); onClose(); })}>Save change</Button>
    </Sheet>
  );
};

const ChemicalForm = ({ tank, outbox, onClose }) => {
  const [f, setF] = useState({ litres: '', on_date: zwToday(), note: '' });
  const [k] = useState(newKey);
  const a = useAction();
  return (
    <Sheet title={`Chemical received, ${tank.name}`} onClose={onClose}>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Litres received"><input className={input} type="number" inputMode="decimal" min="0" step="0.1" value={f.litres} onChange={e => setF({ ...f, litres: e.target.value })} /></Field>
        <Field label="Date"><input className={input} type="date" max={zwToday()} value={f.on_date} onChange={e => setF({ ...f, on_date: e.target.value })} /></Field>
      </div>
      <Field label="Delivery note number"><input className={input} value={f.note} onChange={e => setF({ ...f, note: e.target.value })} /></Field>
      {a.note}
      <Button loading={a.busy} disabled={a.busy || !f.litres} className="w-full" onClick={() => a.run(async () => { await outbox.send(`/dvs/tanks/${tank.id}/chemical`, { client_key: k, ...f }, `${tank.name}: ${f.litres} L received`); onClose(); })}>Save delivery</Button>
    </Sheet>
  );
};
