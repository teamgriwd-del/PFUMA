// The ZRP side of PFUMA for officers with a posting. App.jsx decides which view is
// open; the ordinary police dashboard stays whole under "Signups and clearances".
// Checks made without signal wait on the phone in the same outbox the DVS side uses.
import React, { useEffect } from 'react';
import { CloudOff, RefreshCw, LayoutDashboard, ScanLine, FolderOpen, BookOpenCheck, CalendarCheck, BarChart3, HelpCircle, Users, ShieldCheck } from 'lucide-react';
import { useOutbox, clearCache, fmtTime } from '../DVS/lib';
import Home from './Home';
import Check, { Register } from './Check';
import Cases from './Cases';
import { Compare, MonthEnd } from './Figures';
import { Questions, Posts } from './Offices';

const VIEWS = { dashboard: Home, check: Check, register: Register, cases: Cases, monthend: MonthEnd, compare: Compare, queries: Questions, posts: Posts };

/** Sidebar for this level. Tabs are prefixed so they can't clash with the other police pages. */
export const zrpNav = (level) => {
  const st = level === 'team' || level === 'lead';
  return [{ section: { team: 'Station', lead: 'Station', district: 'District', province: 'Province', national: 'National' }[level], items: [
    { tab: 'dashboard', icon: LayoutDashboard, label: st ? 'Today' : 'Overview', desc: 'What needs you first' },
    st && { tab: 'zrp:check', icon: ScanLine, label: 'Check papers', desc: 'Clearance, permit and tags' },
    { tab: 'zrp:cases', icon: FolderOpen, label: 'Cases', desc: 'Livestock complaints' },
    { tab: 'zrp:register', icon: BookOpenCheck, label: 'Form and register', desc: 'Checks made on the road' },
    { tab: 'zrp:monthend', icon: CalendarCheck, label: 'Month-end lists', desc: 'Investigations and trials' },
    { tab: 'zrp:compare', icon: BarChart3, label: 'Compare and report', desc: 'This year against last' },
    { tab: 'zrp:queries', icon: HelpCircle, label: 'Questions', desc: 'Between offices' },
    { tab: 'zrp:posts', icon: Users, label: 'Posts', desc: 'Command and anti-stock theft' },
  ].filter(Boolean) }];
};
export const zrpQueue = { tab: 'zrp:queue', icon: ShieldCheck, label: 'Signups and clearances', desc: 'Verification and sale clearance' };

export default function ZrpWorkspace({ currentUser, zrp, view, target, go, setActiveTab }) {
  const { posting: me, lists } = zrp, token = currentUser.token;
  const outbox = useOutbox(token, currentUser.id);
  const View = VIEWS[view] || Home;
  useEffect(() => clearCache, [token]);
  return (
    <div className="min-h-full bg-ivory">
      {me.is_demo && <p className="bg-bark-900 px-4 py-1.5 text-center text-xs font-semibold text-white pr-16">Demo data, not real police records</p>}
      {outbox.items.length > 0 && (
        <div role="status" className="border-b border-amber-300 bg-amber-50 px-4 py-3 sm:px-8 text-sm text-amber-950">
          <div className="flex flex-wrap items-center justify-between gap-2"><p className="flex items-center gap-2 font-bold"><CloudOff size={16} aria-hidden="true" />{outbox.items.length} check{outbox.items.length > 1 ? 's' : ''} on this phone, not verified yet</p>
            <button onClick={outbox.flush} className="inline-flex min-h-10 items-center gap-1.5 font-bold underline"><RefreshCw size={14} aria-hidden="true" />Send now</button></div>
          <ul className="mt-1 space-y-1">{outbox.items.map(x => <li key={x.key}>{x.label}, saved {fmtTime(x.savedAt)}{x.error && <span className="block font-semibold text-red-800">Not accepted: {x.error} <button className="underline" onClick={() => outbox.remove(x.key)}>Remove from phone</button></span>}</li>)}</ul>
        </div>)}
      <View key={view} token={token} me={me} lists={lists} go={go} target={target} outbox={outbox} setActiveTab={setActiveTab} />
    </div>
  );
}
