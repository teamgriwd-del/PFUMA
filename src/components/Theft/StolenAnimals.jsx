// Police → Stolen animals. The only place police see collar locations: animals a
// farmer reported stolen, from 24 h before they were last seen until the report
// is closed. Every trail view is logged and shown to the farmer (backend/theft.py).
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ShieldAlert, Radio, Phone, CheckCircle2, MapPin } from 'lucide-react';
import { API } from '../../config';
import CollarMap from '../Collars/CollarMap';

const fmtLocal = (s) => (s ? new Date(s.replace(' ', 'T')).toLocaleString() : '');
const fmtUtc = (s) => (s ? new Date(s.replace(' ', 'T') + 'Z').toLocaleString() : '');
const btn = 'inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-bold uppercase tracking-wide disabled:opacity-50';

export default function StolenAnimals({ currentUser }) {
  const headers = useMemo(() => ({ 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` }), [currentUser.token]);
  const [reports, setReports] = useState(null);
  const [sel, setSel] = useState(null);
  const [trail, setTrail] = useState(null);
  const [caseNo, setCaseNo] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const r = await fetch(`${API}/theft-reports`, { headers });
    setReports(r.ok ? await r.json() : []);
  }, [headers]);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);

  const report = reports?.find(r => r.id === sel);
  const loadTrail = useCallback(async (id) => {
    const r = await fetch(`${API}/theft-reports/${id}/trail`, { headers });
    setTrail(r.ok ? await r.json() : { positions: [], collar: null, error: (await r.json().catch(() => ({}))).error });
  }, [headers]);
  useEffect(() => {
    if (!sel || report?.status !== 'open' || !report?.collar) { setTrail(null); return; }
    loadTrail(sel); const t = setInterval(() => loadTrail(sel), 30000); return () => clearInterval(t);
  }, [sel, report?.status, report?.collar, loadTrail]);
  useEffect(() => { setCaseNo(report?.police_case_no || ''); setMsg(''); }, [sel, report?.police_case_no]);

  const act = async (path, method, body, ok) => {
    setBusy(true);
    try {
      const r = await fetch(`${API}${path}`, { method, headers, body: JSON.stringify(body || {}) });
      const d = await r.json().catch(() => ({}));
      setMsg(r.ok ? (ok || d.message) : (d.error || 'Something went wrong'));
      await load();
    } finally { setBusy(false); }
  };

  const open = (reports || []).filter(r => r.status === 'open');
  const closed = (reports || []).filter(r => r.status !== 'open');
  const pos = trail?.positions || [];
  const last = pos[pos.length - 1];
  const hasPos = !!last;
  // Centre on the newest position once per report (not on every 30-second refresh).
  const fit = useMemo(() => (hasPos ? { lat: last.lat, lon: last.lon, zoom: 15, exact: true } : null),
    [report?.id, hasPos]); // eslint-disable-line react-hooks/exhaustive-deps
  const mapCollars = last ? [{ id: report.id, last_lat: last.lat, last_lon: last.lon, status: 'outside', display_name: report.animal.name || 'Stolen animal' }] : [];

  return (
    <div className="p-4 sm:p-8 max-w-7xl mx-auto space-y-5">
      <div>
        <p className="text-xs font-bold uppercase tracking-widest text-red-700">Stock theft</p>
        <h1 className="text-3xl font-bold text-gray-900">Stolen animals</h1>
        <p className="text-sm text-gray-600 mt-1">Animals farmers have reported stolen, from every province. Where the animal wears a GPS collar you can
          follow it until the report is closed. The farmer can see each time you open its trail.</p>
      </div>
      {reports === null ? <p className="text-sm text-gray-500">Loading…</p> : (
        <div className="grid lg:grid-cols-[360px_1fr] gap-5">
          <div className="space-y-2">
            {open.length === 0 && <p className="text-sm text-gray-500 bg-white rounded-xl border border-gray-200 p-4">No open theft reports.</p>}
            {open.map(r => (
              <button key={r.id} onClick={() => setSel(r.id)} data-testid="theft-report"
                className={`w-full text-left rounded-xl border-2 p-3.5 bg-white ${sel === r.id ? 'border-red-500' : 'border-gray-200 hover:border-red-300'}`}>
                <p className="font-bold text-gray-900 flex items-center gap-1.5"><ShieldAlert size={14} className="text-red-700" />
                  {r.animal.name || r.animal.tag_id} <span className="text-xs font-semibold text-gray-500">{r.animal.species}{r.animal.breed ? `, ${r.animal.breed}` : ''}</span></p>
                <p className="text-xs text-gray-600 mt-0.5">{[r.farmer.district, r.farmer.province].filter(Boolean).join(', ')} · reported {fmtLocal(r.reported_at)}</p>
                <p className="text-xs mt-1">{r.collar
                  ? <span className="font-semibold text-red-800">GPS collar · last heard {r.collar.seen_ago}{r.collar.removed ? ' · taken off' : ''}</span>
                  : <span className="text-gray-500">No collar</span>}
                  {r.police_case_no && <span className="text-gray-600"> · case {r.police_case_no}</span>}</p>
              </button>
            ))}
            {closed.length > 0 && (
              <details className="text-sm text-gray-600 bg-white rounded-xl border border-gray-200 p-3">
                <summary className="cursor-pointer font-semibold">Closed in the last 30 days ({closed.length})</summary>
                <ul className="mt-2 space-y-1 text-xs">{closed.map(r => (
                  <li key={r.id}>{r.animal.name || r.animal.tag_id}: {r.status} {fmtLocal(r.closed_at)}{r.police_case_no ? ` (case ${r.police_case_no})` : ''}</li>))}</ul>
              </details>
            )}
          </div>
          {!report ? (
            <div className="bg-white rounded-2xl border border-gray-200 p-8 text-center text-gray-500 text-sm">Choose a report to see its details{open.some(r => r.collar) ? ' and the collar trail' : ''}.</div>
          ) : (
            <div className="space-y-4">
              <div className="bg-white rounded-2xl border border-gray-200 p-5">
                <h2 className="text-xl font-bold text-gray-900">{report.animal.name || report.animal.tag_id}</h2>
                <dl className="grid sm:grid-cols-2 gap-x-6 gap-y-1.5 mt-2 text-sm">
                  <div><dt className="text-xs text-gray-500">Animal</dt><dd>{report.animal.species}{report.animal.breed ? `, ${report.animal.breed}` : ''}{report.animal.tag_id ? ` · tag ${report.animal.tag_id}` : ''}{report.animal.brand_id ? ` · brand ${report.animal.brand_id}` : ''}</dd></div>
                  <div><dt className="text-xs text-gray-500">Farmer</dt><dd>{!report.farmer.name ? 'Shown to the stations' : <>{report.farmer.name} · <a className="text-bark-600 font-semibold inline-flex items-center gap-1" href={`tel:${report.farmer.phone}`}><Phone size={12} />{report.farmer.phone}</a></>}</dd></div>
                  <div><dt className="text-xs text-gray-500">Farm</dt><dd>{[report.farmer.farm, report.farmer.district, report.farmer.province].filter(Boolean).join(', ') || '–'}</dd></div>
                  <div><dt className="text-xs text-gray-500">Last seen</dt><dd>{report.last_seen_at ? fmtUtc(report.last_seen_at) : '–'}{report.last_seen_place ? `, ${report.last_seen_place}` : ''}</dd></div>
                </dl>
                {report.details && <p className="text-sm text-gray-700 mt-2 bg-gray-50 rounded-lg p-2.5">{report.details}</p>}
                {report.station ? <p className="mt-4 text-sm font-semibold text-gray-900">{report.station} has this on a case and records what happens to the animal.</p> : !report.read_only && <div className="flex flex-wrap items-end gap-2 mt-4">
                  <label className="text-xs font-semibold text-gray-700">ZRP case number
                    <input value={caseNo} onChange={e => setCaseNo(e.target.value)} placeholder="e.g. CR 123/12/26"
                      className="block border border-gray-300 rounded-lg px-2.5 py-1.5 text-sm mt-0.5 w-44" aria-label="Case number" /></label>
                  <button className={`${btn} bg-gray-800 text-white`} disabled={busy}
                    onClick={() => act(`/theft-reports/${report.id}`, 'PATCH', { police_case_no: caseNo }, 'Saved. The farmer was told you are handling it.')}>
                    {report.handled_by ? 'Update case' : 'Take the case'}</button>
                  <button className={`${btn} bg-green-700 text-white`} disabled={busy}
                    onClick={() => { if (window.confirm('Mark this animal recovered? The report closes and you stop seeing its collar.')) act(`/theft-reports/${report.id}`, 'PATCH', { status: 'recovered' }, 'Marked recovered. The farmer was told.'); }}>
                    <CheckCircle2 size={14} />Recovered</button>
                </div>}
                {report.collar && report.status === 'open' && !report.read_only && (
                  <button className={`${btn} mt-3 bg-red-700 text-white`} disabled={busy} onClick={() => act(`/theft-reports/${report.id}/track`, 'POST')}>
                    <Radio size={14} />Track live (30 min)</button>
                )}
                {msg && <p className="text-sm font-semibold text-gray-800 mt-2">{msg}</p>}
                {report.handled_by && <p className="text-xs text-gray-500 mt-2">Handled by {report.handled_by}.</p>}
              </div>
              {report.collar ? (
                <div className="bg-white rounded-2xl border border-gray-200 p-4">
                  <p className="text-sm font-bold text-gray-900 flex items-center gap-1.5"><MapPin size={15} className="text-red-700" />Collar trail
                    <span className="font-normal text-gray-600 text-xs">
                      · last heard {trail?.collar?.seen_ago || report.collar.seen_ago}
                      {trail?.collar?.live_left_min ? ` · live, ${trail.collar.live_left_min} min left` : trail?.collar?.live_requested ? ' · live tracking asked for' : ''}
                      {trail?.collar?.battery_pct != null ? ` · battery ${trail.collar.battery_pct}%` : ''}
                      {trail?.collar?.removed ? ' · says it was taken off' : ''}</span></p>
                  {trail?.error && <p className="text-sm text-red-700 mt-2">{trail.error}</p>}
                  <CollarMap className="h-[460px] mt-3 rounded-xl overflow-hidden" collars={mapCollars}
                    track={pos.map(p => ({ lat: p.lat, lon: p.lon, dist_m: null }))} fitKey={fit} selectedId={report.id} />
                  <p className="text-xs text-gray-500 mt-2">{pos.length} position{pos.length === 1 ? '' : 's'} from 24 hours before it was last seen
                    {last ? `; the newest at ${fmtUtc(last.t)}` : '. No position yet: press Track live, or wait for the collar to report.'}</p>
                </div>
              ) : (
                <p className="text-sm text-gray-600 bg-white rounded-2xl border border-gray-200 p-4">This animal has no GPS collar. Use the description and the farmer&apos;s contact.</p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
