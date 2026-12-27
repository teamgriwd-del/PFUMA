// Month-end lists signed by each station, and the comparison and printed report built on them.
import React, { useState } from 'react';
import { Download, Printer } from 'lucide-react';
import { Button, StatusBadge, FilterSelect } from '../ui';
import { call, useData, num, fmtDate, fmtTime, monthName, downloadCsv } from '../DVS/lib';
import { Page, Load, Panel, Table, Notice, Printable, useAction } from '../DVS/parts';

const caseList = [{ key: 'rrb_no', label: 'RRB' }, { key: 'cr_no', label: 'CR', render: r => r.cr_no || 'None yet' }, { key: 'head', label: 'Animals', render: r => `${r.head} ${r.species || ''}` }, { key: 'received_at', label: 'Received', render: r => fmtDate(r.received_at) }];

export function MonthEnd({ token, me, go }) {
  const [month, setMonth] = useState(''), [unit, setUnit] = useState(null), a = useAction();
  const s = useData(token, `/zrp/month-end?month=${month}${unit ? `&unit=${unit.id}` : ''}`);
  return (
    <Page title="Month-end lists" sub={unit ? `${unit.name} Police Station` : 'Cases as they stood on the last day of the month'} back={unit && 'All stations'} onBack={() => setUnit(null)}
      action={s.data && <FilterSelect label="Month" value={s.data.month} onChange={e => setMonth(e.target.value)} options={s.data.months.map(m => ({ value: m, label: monthName(m) }))} />}>
      <Load state={s}>{d => (d.lists ? (
        <>
          {d.signed_at ? <Notice tone="green">Signed by {d.signer}, {fmtTime(d.signed_at)}. These lists are fixed.</Notice> : <Notice>{d.late ? 'Late. ' : ''}Not signed yet, so {d.station} is left out of the comparisons.</Notice>}
          <p className="text-sm text-gray-700">{d.lists.new} new complaint{d.lists.new === 1 ? '' : 's'} in {monthName(d.month)}, counted separately.</p>
          <div className="grid gap-5 lg:grid-cols-2 items-start">
            <Panel flush title={`Being investigated: ${d.lists.investigating.length}`}><Table rows={d.lists.investigating} cols={caseList} onRow={r => go('cases', r.id)} empty="None" /></Panel>
            <Panel flush title={`Waiting for trial: ${d.lists.court.length}`}><Table rows={d.lists.court} cols={[...caseList, { key: 'court_ref', label: 'Court reference' }]} onRow={r => go('cases', r.id)} empty="None" /></Panel>
          </div>
          {d.unlisted && <Notice>This list was signed before PFUMA kept its case numbers, so we can&apos;t show what was added after signing.</Notice>}
          {d.added.length > 0 && <Panel flush title={`Added after signing: ${d.added.length}`} sub="Dated in this month, but recorded after the lists were signed. The signed lists and the comparison don't change."><Table rows={d.added} cols={caseList} onRow={r => go('cases', r.id)} /></Panel>}
          {a.note}{d.can_sign && <Button disabled={a.busy} onClick={() => a.run(async () => { await call(token, '/zrp/month-end', { method: 'POST', body: { month: d.month } }); await s.reload(); })}>Sign these lists</Button>}
        </>
      ) : (
        <Panel flush title={`${d.stations.filter(x => x.signed).length} of ${d.stations.length} stations signed`}>
          <Table rows={[...d.stations].sort((x, y) => x.signed - y.signed)} onRow={setUnit} cols={[{ key: 'name', label: 'Station' }, { key: 'district', label: 'District', render: r => (me.level === 'national' ? `${r.district}, ${r.province}` : r.district) },
            { key: 'signed', label: 'Lists', render: r => <StatusBadge size="sm" status={r.signed ? 'Signed' : d.late ? 'Late' : 'Not signed'} tone={r.signed ? 'healthy' : d.late ? 'sick' : 'review'} /> },
            { key: 'new', label: 'New', num: true }, { key: 'investigating', label: 'Being investigated', num: true }, { key: 'court', label: 'Waiting for trial', num: true }]} />
        </Panel>))}</Load>
    </Page>
  );
}

const change = (a, b) => { if (a === undefined || !b) return '–'; const p = Math.round(((a - b) / b) * 100); return p ? `${p > 0 ? 'Up' : 'Down'} ${Math.abs(p)}%` : 'Same'; };
const PLACE = { province: 'Province', district: 'District', station: 'Station' };
const span = (a, b) => (a === b ? monthName(a) : `${monthName(a)} to ${monthName(b)}`);

export function Compare({ token, go }) {
  const [months, setMonths] = useState('3'), [path, setPath] = useState([]);
  const unit = path[path.length - 1];
  const s = useData(token, `/zrp/compare?months=${months}${unit ? `&unit=${unit.id}` : ''}`);
  const csv = d => downloadCsv(`livestock-theft-${d.from}-to-${d.to}.csv`, [['Livestock theft summary', d.title, span(d.from, d.to), d.demo ? 'DEMO DATA' : ''], [],
    [PLACE[d.split], 'Stations', 'Stations counted', 'Complaints on signed lists', 'Added after signing', 'Same months last year', 'Animals reported', 'Of those secured so far', 'Of those handed back so far'], ...d.places.map(p => [p.name, p.stations, p.signed, p.now, p.late, p.before, p.head, p.secured, p.returned]), [],
    ['Animal', 'Reported', 'Secured', 'Handed back'], ...d.species.map(x => [x.species, x.head, x.secured, x.returned]), [], [`${d.total.stations - d.total.signed} of ${d.total.stations} stations had not signed every month and are left out`], ...(d.total.corrected < 0 ? [[`${-d.total.corrected} reported animals withdrawn since signing`]] : []), ...(d.total.old ? [[`${d.total.old} stations signed before animal numbers were kept; their animals are not included`]] : []), [`Secured and handed back as at ${fmtTime(d.as_at)}`]]);
  return (
    <Page title="Compare and report" sub="The same months this year and last year" back={unit && (path.length > 1 ? path[path.length - 2].name : 'My whole area')} onBack={() => setPath(path.slice(0, -1))} action={
      <div className="flex flex-wrap items-center gap-2.5"><FilterSelect label="Period" value={months} onChange={e => setMonths(e.target.value)} options={[{ value: '1', label: 'Last month' }, { value: '3', label: 'Last 3 months' }, { value: '6', label: 'Last 6 months' }]} />
        <Button size="sm" variant="secondary" icon={Download} disabled={!s.data} onClick={() => csv(s.data)}>Excel (CSV)</Button><Button size="sm" icon={Printer} disabled={!s.data} onClick={() => window.print()}>Print or PDF</Button></div>}>
      <Load state={s}>{d => <Printable><Paper d={d} onOpen={r => (d.split !== 'station' ? setPath([...path, r]) : r.signed ? go('cases', { unit: r.id, name: r.name, months: d.months, label: `Reported ${span(d.from, d.to)}` }) : go('monthend'))} /></Printable>}</Load>
    </Page>
  );
}

const Block = ({ title, children }) => <section><h2 className="mb-1.5 text-sm font-bold text-gray-900">{title}</h2><div className="-mx-4">{children}</div></section>;

const Paper = ({ d, onOpen }) => {
  const t = d.total, out = t.stations - t.signed, c = d.checks;
  const known = k => r => (r[k] === undefined ? <span className="text-gray-500">Not known</span> : num(r[k]));
  return (
    <div className="space-y-5 rounded-2xl border border-bark-500/15 bg-white p-5 sm:p-8">
      <header className="border-b-2 border-gray-900 pb-3"><div className="flex flex-wrap justify-between gap-2"><h1 className="pf-display text-2xl text-gray-900">Livestock theft summary</h1>{d.demo && <p className="text-sm font-bold text-red-800">Demo data, not real police records</p>}</div>
        <p className="text-sm text-gray-700">{d.title}, {span(d.from, d.to)}, against {span(d.before_from, d.before_to)}. Complaints and animals reported are from the signed month-end lists. Animals secured and handed back are as at {fmtTime(d.as_at)}.</p></header>
      {t.signed ? <p className="text-sm leading-relaxed text-gray-900">{num(t.now)} complaints, compared with {num(t.before)} in the same months last year. {num(t.head)} animals were reported. So far {num(t.secured)} of them were secured, and {num(t.returned)} of those were handed back.</p> : <p className="text-sm text-gray-900">No station here has signed all of these months yet, so there is nothing to compare.</p>}
      {out > 0 && <Notice>{out} of {t.stations} stations have not signed every month. They are left out of both years.</Notice>}
      {t.late > 0 && <Notice>{t.late} more complaint{t.late === 1 ? '' : 's'} from these months reached a station after it signed. {t.late === 1 ? 'It is' : 'They are'} not in the figures. Open a station to see {t.late === 1 ? 'it' : 'them'}.</Notice>}
      {t.corrected < 0 && <Notice>Since signing, {num(-t.corrected)} of the reported animals {t.corrected === -1 ? 'was' : 'were'} withdrawn. The signed number is not changed.</Notice>}
      {t.old > 0 && <Notice>{t.old} station{t.old === 1 ? '' : 's'} signed before PFUMA kept animal numbers with the list. {t.old === 1 ? 'Its' : 'Their'} complaints are counted, but not {t.old === 1 ? 'its' : 'their'} animals.</Notice>}
      <Block title="1. Complaints and animals"><Table rows={d.places} onRow={onOpen} total={t} cols={[{ key: 'name', label: PLACE[d.split] }, { key: 'now', label: 'Complaints', num: true, render: known('now') }, { key: 'before', label: 'Last year', num: true, render: known('before') }, { key: 'change', label: 'Change', render: r => <span className="whitespace-nowrap">{change(r.now, r.before)}</span> },
        { key: 'head', label: 'Animals reported', num: true, render: known('head') }, { key: 'secured', label: 'Of those, secured', num: true, render: known('secured') }, { key: 'returned', label: 'Of those, handed back', num: true, render: known('returned') }, { key: 'signed', label: 'Stations counted', num: true, render: r => (r.missing ? <span className="font-bold text-red-800">Not signed: {r.missing.map(m => monthName(m)).join(', ')}</span> : `${r.signed} of ${r.stations}`) }]} /></Block>
      <Block title="2. By kind of animal"><Table rowKey="species" rows={d.species} empty="No animals" total={{ head: t.head, secured: t.secured, returned: t.returned }} cols={[{ key: 'species', label: 'Animal' }, { key: 'head', label: 'Reported', num: true }, { key: 'secured', label: 'Secured', num: true }, { key: 'returned', label: 'Handed back', num: true }]} /></Block>
      <Block title="3. Papers checked on the road"><p className="px-4 text-sm text-gray-900">{num((c.agrees || 0) + (c.partial || 0) + (c.differs || 0) + (c.not_found || 0))} checks by the stations counted above: {num(c.agrees || 0)} agreed, {num(c.partial || 0)} found nothing wrong but didn&apos;t cover every animal, {num(c.differs || 0)} did not agree and {num(c.not_found || 0)} had something that was not found. Checks are not offences.</p></Block>
      <footer className="border-t border-bark-500/20 pt-3 text-xs text-gray-600">Prepared from PFUMA records by {d.prepared_by}. This is not the official police return.</footer>
    </div>
  );
};
