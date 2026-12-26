// First screen after login. Same layout for every level; the figures, the list and
// the work waiting come from the officer's posting.
import React from 'react';
import { ArrowRight, CheckCircle2 } from 'lucide-react';
import { Button, StatCard, StatusBadge, EmptyState, Hero } from '../ui';
import { roleHero } from '../../theme/imagery';
import { FarmStats, FarmDesk } from './Farms';
import { useData, num, monthName, until, fmtTime, fmtDay } from './lib';
import { Page, Load, Panel, Table, MonthBars, Badge, Notice } from './parts';
import { RETURN_WORDS } from './lib';

const TITLES = { field: 'My dip tanks', district: 'District desk', province: 'Provincial desk', national: 'State of animal health' };
const CHILD = { district: 'Animal health centres', province: 'Districts', national: 'Provinces' };

export const areaCols = (lastMonth, first) => [
  { key: 'name', label: first },
  { key: 'dipped', label: 'Dipped', num: true },
  { key: 'turnup', label: 'Turn-up', num: true, render: r => (r.turnup === null || r.turnup === undefined ? '–' : `${r.turnup}%`) },
  { key: 'reports', label: 'Disease reports', num: true },
  { key: 'sick', label: 'Sick', num: true },
  { key: 'deaths', label: 'Dead', num: true },
  { key: 'quarantined', label: 'In quarantine', num: true },
  { key: 'low_chemical', label: 'Low chemical', num: true, render: r => (r.low_chemical ? <span className="font-bold text-orange-800">{r.low_chemical} of {r.tanks}</span> : '0') },
  { key: 'returns_in', label: `${monthName(lastMonth, false)} returns`, num: true, render: r => <span className={r.returns_in < r.tanks ? 'font-bold text-red-800' : ''}>{r.returns_in} of {r.tanks}</span> },
];

export const TankStatus = ({ t }) => (t.orders ? <StatusBadge size="sm" status="Quarantine" tone="sick" /> : t.dipping_stopped ? <StatusBadge size="sm" status="Dipping stopped" tone="sick" />
  : t.low_chemical ? <StatusBadge size="sm" status="Low chemical" tone="quarantine" /> : t.open_cases ? <StatusBadge size="sm" status={`${t.open_cases} open case${t.open_cases > 1 ? 's' : ''}`} tone="review" /> : <StatusBadge size="sm" status="Open" tone="healthy" />);

export const Attention = ({ items, go }) => (items.length ? (
  <ul className="divide-y divide-bark-500/8">
    {items.slice(0, 9).map((x, i) => (
      <li key={i}>
        <button onClick={() => go(x.go.tab, x.go.id)} className="flex w-full items-center gap-3 px-5 py-3.5 text-left hover:bg-bark-50/70">
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-center gap-2"><StatusBadge size="sm" status={x.tag} tone={x.tone} />
              {x.at && <span className="text-xs text-gray-500">{x.tag.startsWith('Form 002') || x.tag === 'Fix form' ? until(x.at) : fmtTime(x.at)}</span>}</span>
            <span className="mt-1 block text-sm font-semibold text-gray-900">{x.title}</span>
            {x.detail && <span className="block text-sm text-gray-600">{x.detail}</span>}
          </span>
          <ArrowRight size={16} className="shrink-0 text-gray-400" aria-hidden="true" />
        </button>
      </li>
    ))}
    {items.length > 9 && <li className="px-5 py-3 text-sm text-gray-600">{items.length - 9} more under Disease reports and Returns.</li>}
  </ul>
) : <EmptyState icon={CheckCircle2} title="Nothing is waiting" className="!py-8" />);

export const DiseaseTable = ({ rows, provinces }) => (
  <Table rowKey="disease" rows={rows} empty="No disease reports in this period" cols={[
    { key: 'disease', label: 'Disease (suspected unless confirmed)' },
    { key: 'reports', label: 'Reports', num: true }, { key: 'sick', label: 'Sick', num: true }, { key: 'deaths', label: 'Dead', num: true },
    { key: 'awaiting', label: 'Not yet validated', num: true }, { key: 'lab_positive', label: 'Lab confirmed', num: true },
    ...(provinces ? [{ key: 'provinces', label: 'Where', render: r => r.provinces.map(p => `${p.name} ${p.sick}`).join(', ') }] : []),
  ]} />
);

const Section = ({ title }) => <h2 className="pf-display pt-3 text-xl text-gray-900">{title}</h2>;
const greeting = () => { const h = (new Date().getUTCHours() + 2) % 24; return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'; };
const called = n => (/^Dr\.? /.test(n) ? `Dr ${n.split(' ').pop()}` : n.split(' ')[0]);

export default function Home({ token, me, go, message }) {
  const s = useData(token, '/dvs/overview'), farms = useData(token, '/dvs/farms');
  const desk = (
    <>
      <Section title="Farms and movement" />
      <Load state={farms}>{f => <FarmDesk d={f} me={me} token={token} go={go} message={message} reload={farms.reload} />}</Load>
    </>
  );
  return (
    <>
    <Hero size="sm" image={roleHero('Veterinarian', { w: 1800, q: 74 })} eyebrow={`${me.post}, ${me.station}`} title={`${greeting()}, ${called(me.full_name)}`} sub={TITLES[me.level]}
      actions={me.level === 'field' ? <Button onClick={() => go('record')}>Record a dip session</Button> : <Button onClick={() => go('report')}>Weekly report</Button>} />
    <Page>
      <Load state={s}>{d => {
        const t = d.totals, month = monthName(d.month);
        return (
          <>
            {t.returns_in < t.tanks && me.level !== 'field' && <Notice>{t.tanks - t.returns_in} of {t.tanks} dip tanks have not sent their {monthName(d.last_month)} return, so older totals may be incomplete.</Notice>}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
              <StatCard label="Cattle dipped" value={num(t.dipped)} sub={`${month}, ${num(t.sessions)} sessions`} onClick={() => go('area')} />
              <StatCard label="Sick / dead" value={`${num(t.sick)} / ${num(t.deaths)}`} sub={`${t.reports} reports, ${t.awaiting} not yet validated`} onClick={() => go('disease')} />
              <StatCard label="In quarantine" value={num(t.quarantined)} sub={`${t.orders} order${t.orders === 1 ? '' : 's'} in force`} tone={t.quarantined ? 'alert' : 'neutral'} onClick={() => go('orders')} />
              <StatCard label={`${monthName(d.last_month, false)} returns`} value={`${t.returns_in} of ${t.tanks}`} sub={`${t.returns_validated} validated`} onClick={() => go('returns')} />
            </div>
            {farms.data && <FarmStats d={farms.data} me={me} go={go} />}
            <div className="grid gap-5 lg:grid-cols-2 items-start">
              <Panel title="Needs attention" flush><Attention items={d.attention} go={go} /></Panel>
              <div className="space-y-5"><MonthBars title="Cattle dipped by month" data={d.trend} field="dipped" unit="cattle dipped" />
                <MonthBars title="Disease reports by month" data={d.trend} field="reports" unit="reports" /></div>
            </div>
            {me.level !== 'field' && desk}
            <Section title="Dipping and disease" />
            {me.level === 'field' ? (
              <Panel title="Dip tanks I cover" flush>
                <Table rows={d.tanks} onRow={r => go('area', r.id)} cols={[
                  { key: 'name', label: 'Dip tank' }, { key: 'state', label: 'Status', render: r => <TankStatus t={r} /> },
                  { key: 'last_session', label: 'Last session', render: r => fmtDay(r.last_session) },
                  { key: 'census', label: 'Cattle', num: true }, { key: 'dipped', label: 'Dipped this month', num: true },
                  { key: 'sessions_left', label: 'Chemical left', num: true, render: r => (r.sessions_left === null ? `${r.litres} L` : `${r.litres} L, ${r.sessions_left} session${r.sessions_left === 1 ? '' : 's'}`) },
                  { key: 'last_return', label: `${monthName(d.last_month, false)} return`, render: r => <Badge of={RETURN_WORDS[r.last_return]} /> },
                ]} />
              </Panel>
            ) : (
              <Panel title={`${CHILD[me.level]}, ${month} so far`} flush>
                <Table rows={d.children} total={t} onRow={r => go('area', { unit: r.id })} cols={areaCols(d.last_month, CHILD[me.level].replace(/s$/, ''))} />
              </Panel>
            )}
            <Panel title={`Disease reports, ${month} so far`} flush><DiseaseTable rows={d.diseases} provinces={me.level === 'national'} /></Panel>
            {me.level === 'field' && desk}
          </>
        );
      }}</Load>
    </Page>
    </>
  );
}
