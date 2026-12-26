// The DVS side of PFUMA for officers with a posting. App.jsx decides which view is
// open; this file owns the outbox and passes each view what it needs.
import React, { useEffect } from 'react';
import { CloudOff, RefreshCw } from 'lucide-react';
import { LayoutDashboard, MapPin, ClipboardList, ClipboardCheck, Stethoscope, ShieldAlert, Truck, Syringe, HelpCircle, FileText, Scale, Warehouse } from 'lucide-react';
import { call, useOutbox, preload, clearCache, fmtTime } from './lib';
import Home from './Home';
import Area from './Area';
import Farms from './Farms';
import Record, { SickReport } from './Record';
import Returns from './Returns';
import Disease from './Disease';
import { Orders, Movement, Rules } from './Control';
import { Vaccination, Queries, Report } from './More';

const VIEWS = { dashboard: Home, area: Area, farms: Farms, record: Record, sick: SickReport, returns: Returns, disease: Disease, orders: Orders, movement: Movement, vaccination: Vaccination, queries: Queries, report: Report, rules: p => <Rules {...p} page /> };

/** Sidebar for this level. Tabs are prefixed so they can't clash with the vet tools. */
export const dvsNav = (level) => {
  const f = level === 'field', n = level === 'national', all = [
    { tab: 'dashboard', icon: LayoutDashboard, label: f ? 'Today' : 'Overview', desc: 'What needs you first' },
    f && { tab: 'dvs:record', icon: ClipboardList, label: 'Record a session', desc: 'Dip day, card by card' },
    { tab: 'dvs:area', icon: MapPin, label: f ? 'My dip tanks' : n ? 'Provinces' : level === 'province' ? 'Districts' : 'Dip tanks', desc: f ? 'Stock cards, sessions, chemical' : 'Open any total down to its records' },
    { tab: 'dvs:farms', icon: Warehouse, label: 'Farms', desc: 'Farmers, animals and permits' },
    { tab: 'dvs:returns', icon: ClipboardCheck, label: 'Dipping returns', desc: 'Form 001' },
    { tab: 'dvs:disease', icon: Stethoscope, label: 'Disease reports', desc: 'Cases and form 002' },
    { tab: 'dvs:orders', icon: ShieldAlert, label: 'Quarantine orders', desc: 'Form 009' },
    (level === 'district' || level === 'province') && { tab: 'dvs:movement', icon: Truck, label: 'Movement requests', desc: 'Checks, holds and permits' },
    n && { tab: 'dvs:rules', icon: Scale, label: 'Movement rules', desc: 'What is allowed now' },
    { tab: 'dvs:vaccination', icon: Syringe, label: 'Vaccination', desc: 'Coverage, form 005' },
    { tab: 'dvs:queries', icon: HelpCircle, label: 'Questions', desc: 'Between offices' },
    { tab: 'dvs:report', icon: FileText, label: 'Report', desc: 'Print, PDF or Excel' },
  ];
  return [{ section: { field: 'Field work', district: 'District', province: 'Province', national: 'National' }[level], items: all.filter(Boolean) }];
};

export default function DvsWorkspace({ currentUser, dvs, view, target, go, message }) {
  const { posting: me, lists } = dvs, token = currentUser.token;
  const outbox = useOutbox(token, currentUser.id);
  const View = VIEWS[view] || Home;
  // Load the field officer's tanks and stock cards while there is signal.
  useEffect(() => {
    if (me.level !== 'field') return;
    (async () => {
      const d = await call(token, '/dvs/area').catch(() => null);
      if (d) preload(token, ['/dvs/area', ...d.tanks.map(t => `/dvs/tanks/${t.id}`)]);
    })();
  }, [me.level, token]);
  useEffect(() => clearCache, [token]);
  const failed = outbox.items.filter(x => x.error);
  return (
    <div className="min-h-full bg-ivory">
      {me.is_demo && <p className="bg-bark-900 px-4 py-1.5 text-center text-xs font-semibold text-white pr-16">Demo data, not real DVS records</p>}
      {outbox.items.length > 0 && (
        <div role="status" className="border-b border-amber-300 bg-amber-50 px-4 py-3 sm:px-8 text-sm text-amber-950">
          <div className="flex flex-wrap items-center justify-between gap-2"><p className="flex items-center gap-2 font-bold"><CloudOff size={16} aria-hidden="true" />{outbox.items.length} record{outbox.items.length > 1 ? 's' : ''} on this phone, not sent yet</p>
            <button onClick={outbox.flush} className="inline-flex min-h-10 items-center gap-1.5 font-bold underline"><RefreshCw size={14} aria-hidden="true" />Send now</button></div>
          <ul className="mt-1 space-y-1">{outbox.items.map(x => <li key={x.key}>{x.label}, saved {fmtTime(x.savedAt)}{x.error && <span className="block font-semibold text-red-800">Not accepted: {x.error} <button className="underline" onClick={() => outbox.remove(x.key)}>Remove from phone</button></span>}</li>)}</ul>
          {failed.length > 0 && <p className="mt-1 text-xs">Write down a refused record before you remove it.</p>}
        </div>)}
      <View key={view} token={token} me={me} lists={lists} go={go} target={target} outbox={outbox} message={message} />
    </div>
  );
}
