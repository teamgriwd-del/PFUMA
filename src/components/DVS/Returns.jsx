// Form DVFS/001, the monthly dipping return: worked out, signed, checked, corrected.
import React, { useEffect, useState } from 'react';
import { Printer } from 'lucide-react';
import { Button, FilterSelect } from '../ui';
import { useData, call, monthName, fmtDate, fmtTime, num, RETURN_WORDS } from './lib';
import { Page, Load, Panel, Table, Badge, Notice, History, useAction, Field, input, Printable } from './parts';

export default function Returns({ token, me, target }) {
  const [month, setMonth] = useState(target?.month || '');
  const [tank, setTank] = useState(target?.tank || null);
  const [show, setShow] = useState('all');
  useEffect(() => { setTank(target?.tank || null); if (target?.month) setMonth(target.month); }, [target]);
  const s = useData(token, `/dvs/returns${month ? `?month=${month}` : ''}`);
  if (tank) return <OneReturn token={token} me={me} tank={tank} month={month || s.data?.month} onBack={() => { setTank(null); s.reload(); }} />;
  const count = (d, k) => d.rows.filter(r => r.status === k).length;
  return (
    <Page title="Monthly dipping returns" sub="Form DVFS/001, one for each dip tank"
      action={s.data && <FilterSelect label="Month" value={s.data.month} onChange={e => setMonth(e.target.value)} options={s.data.months.map(m => ({ value: m, label: monthName(m) }))} />}>
      <Load state={s}>{d => (
        <>
          <div className="flex flex-wrap gap-2" role="group" aria-label="Filter">
            {[['all', `All ${d.rows.length}`], ...['missing', 'returned', 'submitted', 'validated', 'open'].filter(k => count(d, k)).map(k => [k, `${RETURN_WORDS[k][0]} ${count(d, k)}`])].map(([k, l]) => (
              <button key={k} onClick={() => setShow(k)} aria-pressed={show === k} className={`min-h-10 rounded-full border px-4 text-sm font-semibold ${show === k ? 'border-bark-500 bg-bark-500 text-white' : 'border-bark-500/20 bg-white text-gray-700'}`}>{l}</button>))}
          </div>
          <Panel flush className="pt-px">
            <Table rowKey="tank_id" rows={d.rows.filter(r => show === 'all' || r.status === show)} empty="None with this status" onRow={r => { setMonth(d.month); setTank(r.tank_id); }} cols={[
              { key: 'tank', label: 'Dip tank' }, { key: 'status', label: 'Status', render: r => <Badge of={RETURN_WORDS[r.status]} late={r.late} /> },
              ...(me.level === 'national' ? [{ key: 'province', label: 'Province' }] : []), ...(['national', 'province'].includes(me.level) ? [{ key: 'district', label: 'District' }] : [{ key: 'ahmc', label: 'Centre' }]),
              { key: 'sessions', label: 'Sessions', num: true }, { key: 'dipped', label: 'Cattle dipped', num: true }, { key: 'submitted_at', label: 'Sent', render: r => fmtDate(r.submitted_at) }]} />
          </Panel>
          <p className="text-xs text-gray-500">Due {fmtDate(d.due_on)}. The due date is a PFUMA setting, seven days after the month ends.</p>
        </>
      )}</Load>
    </Page>
  );
}

const Box = ({ label, v, auto }) => (
  <div className={`rounded-lg border px-3 py-2 ${auto ? 'border-blue-300 bg-blue-50' : 'border-bark-500/15 bg-white'}`}>
    <p className="text-[11px] leading-tight text-gray-600">{label}</p><p className="mt-0.5 text-base font-bold text-gray-900" data-tabular>{v ?? '–'}</p>
  </div>
);
const Part = ({ letter, title, children }) => (
  <section><h3 className="mb-2 text-sm font-bold text-gray-900">{letter}. {title}</h3><div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2">{children}</div></section>
);

const Form001 = ({ r, me }) => {
  const { place: p, cattle: c, chemical: h, goats, sheep, fees } = r.data;
  const L = v => (v === null || v === undefined ? '–' : `${num(v)} L`);
  return (
    <div className="space-y-5 rounded-2xl border border-bark-500/15 bg-white p-5">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-bark-500/15 pb-3">
        <div><p className="text-lg font-bold text-gray-900">Monthly dipping return</p><p className="text-sm text-gray-600">{p.name} dip tank, {monthName(r.data.month)}</p></div>
        <div className="text-right text-xs text-gray-600"><p className="font-bold text-gray-900">DVFS/001{r.revision ? `, version ${r.revision}` : ', draft'}</p>{me.is_demo && <p>Demo data</p>}</div>
      </div>
      <Part letter="A" title="Dip tank"><Box label="Province" v={p.province} /><Box label="District" v={p.district} /><Box label="AHMC" v={p.ahmc} /><Box label="FMD zone" v={p.fmd_zone} /><Box label="Sector" v={p.sector} /><Box label="Brand code / ward" v={`${p.brand_code} / ${p.ward}`} /></Part>
      <Part letter="B" title="Cattle"><Box label="Stock owners" v={c.owners} /><Box label="Census last month" v={num(c.previous)} /><Box label="Moved in" v={c.moved_in} /><Box label="Moved out" v={c.moved_out} /><Box label="Births" v={c.birth} /><Box label="Died, disease" v={c.death_disease} />
        <Box label="Died, starvation" v={c.death_starvation} /><Box label="Slaughtered" v={c.slaughter} /><Box label="Sessions" v={c.sessions} /><Box label="Total dipped" v={num(c.dipped)} /><Box auto label="Average per session" v={c.average} /><Box auto label="Census this month" v={num(c.census)} /></Part>
      {c.stopped_sessions > 0 && <p className="text-xs text-gray-700">Includes {c.stopped_sessions} session{c.stopped_sessions > 1 ? 's' : ''} stopped early.</p>}
      <Part letter="C" title={`Dip chemical, ${h.product}`}><Box label="Brought forward" v={L(h.brought_forward)} /><Box label="Received" v={L(h.received)} /><Box auto label="Available" v={L(h.available)} /><Box label="Used" v={L(h.used)} /><Box auto label="Balance" v={L(h.balance)} /></Part>
      <Part letter="D" title="Goats and sheep"><Box label="Goats, census" v={goats.census} /><Box label="Goats dipped" v={goats.dipped} /><Box auto label="Goats, average" v={goats.average} /><Box label="Sheep, census" v={sheep.census} /><Box label="Sheep dipped" v={sheep.dipped} /><Box auto label="Sheep, average" v={sheep.average} /></Part>
      <Part letter="E" title="Dipping fees"><Box label="This month" v={`US$${fees.month.toFixed(2)}`} /><Box label="Year so far" v={`US$${fees.year.toFixed(2)}`} /><Box label="Percent collected" v="Not set" /></Part>
      <section className="grid gap-4 border-t border-bark-500/15 pt-3 text-sm sm:grid-cols-2">
        <div><p className="text-xs text-gray-600">F. Compiled by</p><p className="font-semibold text-gray-900">{r.compiler || 'Not signed yet'}</p>{r.submitted_at && <p className="text-xs text-gray-600">{fmtTime(r.submitted_at)}</p>}</div>
        <div><p className="text-xs text-gray-600">Validated by</p><p className="font-semibold text-gray-900">{r.validator || 'Not validated yet'}</p>{r.validated_at && <p className="text-xs text-gray-600">{fmtTime(r.validated_at)}</p>}</div>
      </section>
    </div>
  );
};

function OneReturn({ token, me, tank, month, onBack }) {
  const url = `/dvs/returns/${tank}/${month}`;
  const s = useData(token, month ? url : null);
  const a = useAction();
  const [agree, setAgree] = useState(false);
  const [reason, setReason] = useState(null);
  const act = (path, body) => a.run(async () => { await call(token, url + path, { method: 'POST', body }); setReason(null); setAgree(false); await s.reload(); });
  return (
    <Page back="All returns" onBack={onBack} title={s.data ? `${s.data.data.place.name}, ${monthName(month)}` : 'Dipping return'}
      action={s.data && <div className="flex items-center gap-3"><Badge of={RETURN_WORDS[s.data.status]} /><Button size="sm" variant="secondary" icon={Printer} onClick={() => window.print()}>Print</Button></div>}>
      <Load state={s}>{d => (
        <>
          {d.status === 'returned' && <Notice tone="red" title="Sent back for correction">{d.return_reason}</Notice>}
          {d.status === 'open' && <Notice>{monthName(month)} is not over. These figures update after every session, and the return can be signed from the 1st.</Notice>}
          {d.differences.length > 0 && d.status !== 'returned' && (
            <Notice title="The dip records changed after this return was signed">
              {d.differences.slice(0, 6).map(x => `${x.field.replace('.', ', ').replace(/_/g, ' ')}: signed ${x.signed ?? 'blank'}, records now ${x.records ?? 'blank'}`).join('. ')}.
            </Notice>)}
          <Printable><Form001 r={d} me={me} /></Printable>
          <p className="text-xs text-gray-500">Blue boxes are the ones the DVS form calculates. The form doesn't say what the fee percentage is measured against, so it is left unset.</p>
          {a.note}
          {d.can_submit && (
            <Panel title="Sign and send">
              <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-gray-900"><input type="checkbox" className="h-5 w-5 accent-[#7A3F0B]" checked={agree} onChange={e => setAgree(e.target.checked)} />I have checked these figures. Sign as {me.label}.</label>
              <Button className="mt-3" loading={a.busy} disabled={!agree || a.busy} onClick={() => act('/submit')}>Send to the district</Button>
            </Panel>)}
          {d.can_check && ['submitted', 'validated'].includes(d.status) && (
            <Panel title={d.status === 'submitted' ? 'Check this return' : 'Reopen this return'}>
              {reason === null ? (
                <div className="flex flex-wrap gap-3">
                  {d.status === 'submitted' && <Button loading={a.busy} disabled={a.busy || d.differences.length > 0} onClick={() => act('/check', { action: 'validate', revision: d.revision })}>Validate</Button>}
                  <Button variant="secondary" onClick={() => setReason('')}>Send back for correction</Button>
                </div>
              ) : (
                <div className="space-y-3">
                  <Field label="What must be corrected"><textarea className={input} rows={2} value={reason} onChange={e => setReason(e.target.value)} /></Field>
                  <div className="flex gap-3"><Button disabled={!reason.trim() || a.busy} onClick={() => act('/check', { action: 'send_back', revision: d.revision, reason })}>Send back</Button><Button variant="ghost" onClick={() => setReason(null)}>Cancel</Button></div>
                </div>)}
            </Panel>)}
          <div className="grid gap-5 lg:grid-cols-2 items-start">
            <Panel title="Sessions behind these figures" flush><Table rows={d.data.sessions} empty="No sessions this month" cols={[
              { key: 'held_on', label: 'Date', render: r => fmtDate(r.held_on) }, { key: 'status', label: 'Status', render: r => ({ complete: 'Completed', stopped: 'Stopped early', cancelled: 'Cancelled, not counted' }[r.status]) }, { key: 'cattle_dipped', label: 'Cattle', num: true }]} /></Panel>
            {d.history.length > 0 && <Panel title="History"><History items={d.history} /></Panel>}
          </div>
        </>
      )}</Load>
    </Page>
  );
}
