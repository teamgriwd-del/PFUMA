// The farmer's "Report stolen" card on an animal's page. Reporting tells the
// police (and is the farmer's consent for them to follow the animal's collar
// until the report is closed). While open, the animal can't be sold, cleared,
// transferred or moved, and the farmer sees every time the police looked at the
// collar's trail. See backend/theft.py.
import React, { useCallback, useEffect, useState } from 'react';
import { ShieldAlert, CheckCircle2 } from 'lucide-react';
import { API } from '../../config';

const ACTION = {
  reported: 'Reported stolen', viewed_trail: 'Looked at the collar trail', tracked: 'Asked the collar to track live',
  case_no: 'Took the case', recovered: 'Marked recovered', withdrawn: 'Withdrew the report',
};
const fmtLocal = (s) => (s ? new Date(s.replace(' ', 'T')).toLocaleString() : '');
const inputCls = 'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm';

export default function StolenCard({ animal, currentUser, onChanged }) {
  const [report, setReport] = useState(undefined);   // undefined = loading, null = none open
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser?.token}` };

  const load = useCallback(async () => {
    try {
      const r = await fetch(`${API}/theft-reports`, { headers: { Authorization: `Bearer ${currentUser?.token}` } });
      const all = r.ok ? await r.json() : [];
      setReport(all.find(x => x.animal_id === animal.id && x.status === 'open') || null);
    } catch { setReport(null); }
  }, [animal.id, currentUser?.token]);
  useEffect(() => { load(); }, [load]);

  const send = async (url, method, body) => {
    setBusy(true); setError('');
    try {
      const r = await fetch(`${API}${url}`, { method, headers, body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) { setError(d.error || 'Something went wrong. Please try again.'); return false; }
      await load(); onChanged && onChanged();
      return true;
    } finally { setBusy(false); }
  };

  const submit = async () => {
    if (!window.confirm(`Report ${animal.name} stolen?\n\nThe police are told straight away. If it wears a collar, they can follow it on the map `
      + 'until you close the report. Until then it can\'t be sold, transferred or moved.')) return;
    if (await send(`/animals/${animal.id}/report-stolen`, 'POST', form)) setForm(null);
  };
  const close = (status) => {
    const q = status === 'recovered' ? `Mark ${animal.name} as recovered? The police stop following its collar.`
      : `Withdraw the theft report? Use this if ${animal.name} was found or reported by mistake. The police stop following its collar.`;
    if (window.confirm(q)) send(`/theft-reports/${report.id}`, 'PATCH', { status });
  };

  if (report === undefined) return null;
  if (report) {
    const looks = (report.log || []).filter(l => l.role === 'Police');
    return (
      <div className="bg-red-50 border-2 border-red-300 rounded-2xl p-5" data-testid="stolen-card">
        <div className="flex items-center gap-2 mb-1">
          <ShieldAlert size={16} className="text-red-700" />
          <h4 className="text-sm font-bold text-red-900">Reported stolen on {fmtLocal(report.reported_at)}</h4>
        </div>
        <p className="text-sm text-red-900">
          The police have been told{report.handled_by ? `, and ${report.handled_by} is handling it` : ''}{report.police_case_no ? ` (case ${report.police_case_no})` : ''}.
          {report.collar ? ' They can follow its collar on the map until you close this report.' : ' It has no collar, so they rely on your description.'}
        </p>
        {report.collar && (
          <p className="text-xs text-red-800 mt-1">Collar last heard {report.collar.seen_ago}
            {report.collar.live_left_min ? `, tracking live (${report.collar.live_left_min} min left)` : report.collar.live_requested ? ', live tracking asked for' : ''}
            {report.collar.removed ? '. It says it was taken off the animal.' : '.'}</p>
        )}
        <p className="text-xs text-red-800 mt-1">While open, it can&apos;t be sold, cleared, transferred or given a movement permit, and its collar stays on and tracking.</p>
        {report.station_case && (
          <div className="mt-3 rounded-xl bg-white p-3 text-sm text-gray-900" data-testid="station-case">
            <p className="font-bold">{report.station_case.station}</p>
            <p>{[report.station_case.stage, report.station_case.rrb_no && `RRB ${report.station_case.rrb_no}`, report.station_case.cr_no && `CR ${report.station_case.cr_no}`].filter(Boolean).join(', ')}</p>
            {report.station_case.updates.map((u, i) => <p key={i} className="mt-2 border-t border-gray-200 pt-2">{u.message}<span className="block text-xs text-gray-600">{new Date(u.sent_at).toLocaleString()}</span></p>)}
          </div>
        )}
        {looks.length > 0 && (
          <details className="mt-2 text-xs text-red-900">
            <summary className="cursor-pointer font-semibold">The police looked at it {looks.length} time{looks.length === 1 ? '' : 's'}</summary>
            <ul className="mt-1 space-y-0.5">{looks.map((l, i) => <li key={i}>{fmtLocal(l.at)}: {l.by}, {ACTION[l.action] || l.action}</li>)}</ul>
          </details>
        )}
        {error && <p className="text-xs font-semibold text-red-700 mt-2">{error}</p>}
        {report.station_case?.held_at ? <p className="mt-3 text-sm font-semibold text-red-900">The police are holding {animal.name} at {report.station_case.held_at}. This report closes when they hand it back to you.</p> : <div className="flex flex-wrap gap-2 mt-3">
          {report.station_case && <p className="w-full text-xs text-gray-700">If you close this report, {report.station_case.station} still has to confirm it before {animal.name} can be sold.</p>}
          <button onClick={() => close('recovered')} disabled={busy}
            className="px-4 py-2 bg-green-700 text-white rounded-lg font-bold text-xs uppercase disabled:opacity-50 inline-flex items-center gap-1.5">
            <CheckCircle2 size={14} />It&apos;s back: recovered</button>
          <button onClick={() => close('withdrawn')} disabled={busy}
            className="px-4 py-2 bg-white border-2 border-red-200 text-red-800 rounded-lg font-bold text-xs uppercase disabled:opacity-50">Withdraw report</button>
        </div>}
      </div>
    );
  }
  return (
    <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5" data-testid="stolen-card">
      <div className="flex items-center gap-2 mb-1">
        <ShieldAlert size={15} className="text-red-700" />
        <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide">Stock theft</h4>
      </div>
      {!form ? (
        <>
          <p className="text-xs text-gray-500 mb-3">Missing and you think it was stolen? Report it here: the police are told at once
            {animal.collar ? ', and they can follow its GPS collar until you close the report' : ''}. Report it at the police station too.</p>
          <button onClick={() => setForm({ last_seen_at: '', last_seen_place: '', details: '' })}
            className="px-5 py-2.5 bg-red-700 text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-red-800">Report stolen</button>
        </>
      ) : (
        <div className="space-y-2.5 mt-2">
          <label className="block text-xs font-semibold text-gray-700">When did you last see it?
            <input type="datetime-local" className={inputCls} value={form.last_seen_at} max={new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)}
              onChange={e => setForm({ ...form, last_seen_at: e.target.value })} aria-label="Last seen" /></label>
          <label className="block text-xs font-semibold text-gray-700">Where?
            <input className={inputCls} value={form.last_seen_place} placeholder="e.g. grazing by the dam, near Chivhu road"
              onChange={e => setForm({ ...form, last_seen_place: e.target.value })} aria-label="Last seen place" /></label>
          <label className="block text-xs font-semibold text-gray-700">Anything else the police should know
            <textarea className={inputCls} rows={3} value={form.details} placeholder="Marks, brand, a vehicle you saw…"
              onChange={e => setForm({ ...form, details: e.target.value })} aria-label="Details" /></label>
          {error && <p className="text-xs font-semibold text-red-700">{error}</p>}
          <div className="flex gap-2">
            <button onClick={submit} disabled={busy} className="px-5 py-2.5 bg-red-700 text-white rounded-xl font-bold text-xs uppercase disabled:opacity-50">
              {busy ? 'Reporting…' : 'Report to the police'}</button>
            <button onClick={() => { setForm(null); setError(''); }} className="px-4 py-2 text-xs font-bold text-gray-600 uppercase">Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
