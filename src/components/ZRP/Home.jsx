// First screen after login. Same layout at every level; the officer's post decides the figures.
import React from 'react';
import { Button, StatCard, Hero } from '../ui';
import { photo } from '../../theme/imagery';
import { useData, num, monthName, fmtDay } from '../DVS/lib';
import { Attention } from '../DVS/Home';
import { Page, Load, Panel, Table, MonthBars } from '../DVS/parts';
import { caseCols } from './Cases';
import { checkCols } from './Check';

const SUB = { team: 'Your cases and checks', lead: 'What your station has waiting', district: 'Which station needs help', province: 'Your districts', national: 'Livestock theft, all provinces' };
const PLACE = { station: 'Station', district: 'District', province: 'Province' };
const greeting = () => { const h = (new Date().getUTCHours() + 2) % 24; return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'; };
const called = n => n.replace(/^(Sgt|Insp|Cst|Supt|Constable|Officer)\.?( Maj\.?)? /, '').split(' ')[0];

export default function Home({ token, me, go, setActiveTab }) {
  const s = useData(token, '/zrp/overview');
  const station = me.level === 'team' || me.level === 'lead';
  return (
    <>
      <Hero size="sm" image={photo('cattleGolden', { w: 1800, q: 74 })} eyebrow={`${me.post}, ${me.station}`} title={`${greeting()}, ${called(me.full_name)}`} sub={SUB[me.level]}
        actions={station ? <><Button onClick={() => go('check')}>Check papers</Button><Button variant="onImage" onClick={() => go('cases', { fresh: true })}>New report</Button></> : <Button onClick={() => go('compare')}>Compare and report</Button>} />
      <Page>
        <Load state={s}>{d => {
          const t = d.total, last = monthName(d.last_month, false);
          return (
            <>
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
                <StatCard label="Open cases" value={num(t.open)} sub={`${num(t.waiting)} with no action recorded`} tone={t.waiting ? 'alert' : 'neutral'} onClick={() => go('cases', { show: 'open' })} />
                <StatCard label="Farmers waiting for news" value={num(t.untold)} sub="Not told for 14 days" onClick={() => go('cases', { show: 'untold' })} />
                <StatCard label="Animals held" value={num(t.held)} sub={station ? 'At this station, not handed back yet' : 'Secured, not handed back yet'} onClick={() => go('cases', { show: 'held' })} />
                <StatCard label="Sale clearances" value={num(d.clearances.n)} sub="Waiting in this area" onClick={() => setActiveTab('zrp:queue')} />
              </div>
              <div className="grid gap-5 lg:grid-cols-2 items-start">
                <Panel title="Needs attention" flush><Attention items={d.attention} go={go} /></Panel>
                <MonthBars title="Complaints by month" data={d.trend} field="complaints" unit="complaints" />
              </div>
              {station ? (
                <>
                  <Panel title="Newest open cases" flush action={<Button size="sm" variant="secondary" onClick={() => go('cases')}>All cases</Button>}>
                    <Table rows={d.cases} onRow={r => go('cases', r.id)} cols={caseCols(me)} empty="No open cases" /></Panel>
                  <Panel title="Latest checks from this station" flush><Table rows={d.checks} onRow={r => go('register', r.id)} cols={checkCols} empty="No checks yet" /></Panel>
                </>
              ) : (
                <Panel title={`${PLACE[d.split]}s now`} flush>
                  <Table rows={d.children} total={t} onRow={r => go('cases', { unit: r.id, name: r.name })} cols={[
                    { key: 'name', label: PLACE[d.split] }, { key: 'open', label: 'Open cases', num: true },
                    { key: 'waiting', label: 'No action recorded', num: true, render: r => <span className={r.waiting ? 'font-bold text-red-800' : ''}>{num(r.waiting)}</span> },
                    { key: 'untold', label: 'Not told for 14 days', num: true }, { key: 'held', label: 'Animals held', num: true }, { key: 'differs', label: 'Papers differ', num: true },
                    { key: 'signed', label: `${last} lists signed`, num: true, render: r => <span className={r.signed < r.stations ? 'font-bold text-red-800' : ''}>{r.signed} of {r.stations}</span> },
                  ]} />
                </Panel>
              )}
              <Panel title="Sale clearances waiting" flush action={<Button size="sm" variant="secondary" onClick={() => setActiveTab('zrp:queue')}>Open the queue</Button>}>
                <Table rows={d.clearances.rows} onRow={() => setActiveTab('zrp:queue')} empty="No clearances are waiting" cols={[
                  { key: 'animal', label: 'Animal', render: r => `${r.animal}, ${r.species}` }, ...(d.clearances.rows.some(r => r.seller) ? [{ key: 'seller', label: 'Seller' }] : []), { key: 'district', label: 'District' },
                  { key: 'leader', label: 'Village head or chief', render: r => (r.leader ? 'Recorded' : 'Not recorded') }, { key: 'created_at', label: 'Asked', render: r => fmtDay(new Date(r.created_at).toISOString()) },
                ]} />
              </Panel>
            </>
          );
        }}</Load>
      </Page>
    </>
  );
}
