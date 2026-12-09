import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  MapPin, Plus, Radio, Crosshair, Trash2, Pencil, X, Undo2,
  LocateFixed, AlertTriangle, CheckCircle2, QrCode, Footprints, Play, Pause, Settings2, Bell, Search, Activity, ListChecks,
} from 'lucide-react';
import { API } from '../../config';
import { Button } from '../ui';
import CollarMap, { STATUS_COLOR } from './CollarMap';
import LiveBoard from './LiveBoard';
import SetupGuide from './SetupGuide';
import { BatteryGauge, PowerNote, PauseButton } from './Power';
import SmartAlerts from './SmartAlerts';
import PhoneTracker from './PhoneTracker';

// ── words ──────────────────────────────────────────────────────────────

const STATUS_TEXT = {
  inside: c => `Inside ${c.paddock_name}`,
  edge: c => `Near the fence of ${c.paddock_name}`,
  outside: c => `Outside ${c.paddock_name}, about ${Math.abs(Math.round(c.last_dist_m))} m past the fence`,
  quiet: c => `No update since ${c.seen_ago}`,
  waiting: () => 'Waiting for the collar to send its first message',
  no_paddock: () => 'Not in a paddock yet',
  paused: () => 'Tracking paused',
};

const STATUS_HELP = {
  quiet: 'The collar may be where phone signal is weak. Walk to the animal and hold the magnet by the power symbol on the collar for 2 seconds. It will send straight away.',
  waiting: 'PFUMA hasn\'t heard from this collar yet. Press "Connect it" and follow the steps.',
  no_paddock: 'Choose which paddock this animal should stay in, so we can warn you if it leaves.',
};

const ALARM_TEXT = {
  removed: 'Collar was taken off',
  sos: 'SOS pressed',
  low_battery: 'Battery low',
  powered_off: 'Collar was switched off',
  no_gps_fix: 'No location yet: move the collar to an open place',
};

const EVENT_STYLE = {
  breach: 'border-red-300 bg-red-50',
  removed: 'border-red-300 bg-red-50',
  sos: 'border-red-300 bg-red-50',
  returned: 'border-green-200 bg-green-50',
  not_moving: 'border-amber-300 bg-amber-50',
};

const areaHa = (pts) => {
  if (pts.length < 3) return 0;
  const lat0 = pts.reduce((s, p) => s + p[0], 0) / pts.length;
  const k = Math.cos(lat0 * Math.PI / 180);
  const xy = pts.map(([lat, lon]) => [lon * 111320 * k, lat * 110540]);
  let s = 0;
  xy.forEach(([x1, y1], i) => { const [x2, y2] = xy[(i + 1) % xy.length]; s += x1 * y2 - x2 * y1; });
  return Math.abs(s) / 2 / 10000;
};

// ── small pieces ──────────────────────────────────────────────────────

const Modal = ({ title, onClose, children, wide }) => (
  <div className="fixed inset-0 z-[1000] bg-black/50 flex items-end sm:items-center justify-center p-0 sm:p-4" onMouseDown={onClose}>
    <div className={`bg-white w-full ${wide ? 'sm:max-w-4xl' : 'sm:max-w-md'} max-h-[95vh] overflow-y-auto rounded-t-2xl sm:rounded-2xl shadow-xl`}
      onMouseDown={e => e.stopPropagation()} role="dialog" aria-label={title}>
      <div className="sticky top-0 bg-white flex items-center justify-between px-5 py-4 border-b border-gray-100 z-10">
        <h3 className="text-lg font-bold text-gray-900">{title}</h3>
        <button onClick={onClose} className="p-2 -mr-2 text-gray-500 hover:text-gray-900" aria-label="Close"><X size={20} /></button>
      </div>
      <div className="p-5">{children}</div>
    </div>
  </div>
);

const Field = ({ label, hint, children }) => (
  <label className="block mb-4">
    <span className="block text-sm font-semibold text-gray-800 mb-1.5">{label}</span>
    {children}
    {hint && <span className="block text-xs text-gray-500 mt-1.5">{hint}</span>}
  </label>
);

const ALERT_FILTERS = [
  ['all', 'All', () => true],
  ['warn', 'Warnings', e => !['returned', 'back_online'].includes(e.kind)],
  ['ok', 'Back to normal', e => ['returned', 'back_online'].includes(e.kind)],
];

// Place names → map position, for finding the farm without standing on it.
// "-18.1865, 31.5518" (coordinates pasted from Google Maps) also works.
async function findPlaces(q) {
  const m = q.match(/^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$/);
  if (m) return [{ name: `${m[1]}, ${m[2]}`, lat: +m[1], lon: +m[2], zoom: 18 }];
  const r = await fetch(`https://nominatim.openstreetmap.org/search?format=jsonv2&countrycodes=zw&limit=6&accept-language=en&q=${encodeURIComponent(q)}`);
  if (!r.ok) throw new Error('search failed');
  return (await r.json()).map(x => ({
    name: x.display_name.replace(/, Zimbabwe$/, ''), lat: +x.lat, lon: +x.lon,
    zoom: x.place_rank >= 26 ? 18 : x.place_rank >= 19 ? 16 : x.place_rank >= 16 ? 14 : 12,
  }));
}

const inputCls = 'w-full rounded-xl border border-gray-300 px-3.5 py-3 text-base focus:outline-none focus:ring-2 focus:ring-bark-500/30 focus:border-bark-500';

// ── main ──────────────────────────────────────────────────────────────

export default function Collars({ currentUser, animals = [] }) {
  const headers = useMemo(() => ({ 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` }), [currentUser.token]);
  const [collars, setCollars] = useState([]);
  const [presets, setPresets] = useState({});
  const [paddocks, setPaddocks] = useState([]);
  const [events, setEvents] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [selectedId, setSelectedId] = useState(null);
  const [track, setTrack] = useState([]);
  const [fitKey, setFitKey] = useState(null);
  const [claim, setClaim] = useState(null);        // { code, animal_id, newSerial?, apn? }
  const [guide, setGuide] = useState(null);        // { sheet, animalName }: connecting a real collar
  const [editor, setEditor] = useState(null);      // { id?, name, points, buffer_m }
  const [settings, setSettings] = useState(null);  // collar
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState('');
  const [walking, setWalking] = useState({ id: null, pace: 3 }); // demo collar being auto-walked, metres per step
  const [tick, setTick] = useState(0);             // bumps after each demo step so the live map refreshes now
  const [view, setView] = useState(null);          // 'live' | 'manage'
  const [places, setPlaces] = useState(null);      // place-search results in the paddock editor
  const [placeQ, setPlaceQ] = useState('');
  const [alertFilter, setAlertFilter] = useState('all');
  const [phone, setPhone] = useState(null);         // phone tracker being run on this device
  const [newTracker, setNewTracker] = useState(null); // { animal_id, paddock_id }: the "Add a PFUMA tracker" form

  const api = useCallback(async (method, path, body) => {
    const res = await fetch(`${API}${path}`, { method, headers, body: body ? JSON.stringify(body) : undefined });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { const e = new Error(data.error || 'Something went wrong. Please try again.'); e.data = data; throw e; }
    return data;
  }, [headers]);

  const load = useCallback(async () => {
    try {
      const [c, p, e] = await Promise.all([api('GET', '/collars'), api('GET', '/paddocks'), api('GET', '/collar-events')]);
      setCollars(c.collars); setPresets(c.presets); setPaddocks(p); setEvents(e); setError('');
      setLoaded(l => { if (!l) setFitKey(Date.now()); return true; });
      setView(v => v || (c.collars.length ? 'live' : 'manage'));
    } catch (err) { setError(err.message); setLoaded(true); }
  }, [api]);

  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  // A QR sticker opens PFUMA at #claim=PF-XXXX-XXXX: go straight to linking.
  useEffect(() => {
    const m = window.location.hash.match(/claim=([A-Za-z0-9-]+)/);
    if (m) {
      setClaim({ code: m[1].toUpperCase(), animal_id: '' });
      window.history.replaceState(null, '', window.location.pathname + window.location.search);
    }
  }, []);

  useEffect(() => {
    if (!selectedId) { setTrack([]); return; }
    api('GET', `/collars/${selectedId}/track?hours=24`).then(setTrack).catch(() => setTrack([]));
  }, [selectedId, collars, api]);

  // Demo collar "walk by itself": one step every 1.5 seconds.
  useEffect(() => {
    if (!walking.id) return;
    let busyStep = false;
    const t = setInterval(async () => {
      if (busyStep) return;
      busyStep = true;
      try {
        await api('POST', `/collars/${walking.id}/demo-step`, { pace_m: walking.pace });
        setTick(n => n + 1);
      } catch (e) { setWalking(w => ({ ...w, id: null })); setToast(e.message); }
      finally { busyStep = false; }
    }, 1500);
    return () => clearInterval(t);
  }, [walking, api]);

  // The "Paddocks & collars" view refreshes after demo steps too (less often).
  useEffect(() => { if (tick && tick % 3 === 0 && view === 'manage') load(); }, [tick]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 4000); return () => clearTimeout(t); }, [toast]);

  const run = async (fn, okMsg) => {
    setBusy(true);
    try { await fn(); if (okMsg) setToast(okMsg); await load(); return true; }
    catch (e) { setToast(e.message); return false; }
    finally { setBusy(false); }
  };

  const named = collars.map(c => ({ ...c, display_name: c.animal_name || c.label || c.serial }));
  const alerts = events.filter(e => !e.ack_at);
  const shownEvents = events.filter(ALERT_FILTERS.find(f => f[0] === alertFilter)[2]);
  const selected = named.find(c => c.id === selectedId);
  const cattleFree = animals.filter(a => !collars.some(c => c.animal_id === a.id));

  // ── actions ──
  const animalName = (id) => animals.find(a => String(a.id) === String(id))?.name;

  const saveClaim = async () => {
    setBusy(true);
    try {
      const r = await api('POST', '/collars/claim', { code: claim.code, animal_id: claim.animal_id || null });
      setClaim(null); setSelectedId(r.collar_id); setFitKey(Date.now());
      await load();
      // Linked, but has it ever reached PFUMA? If not, walk the farmer through connecting it.
      const sheet = await api('GET', `/collars/${r.collar_id}/setup`);
      if (!sheet.connected && !sheet.heard_before) setGuide({ sheet, animalName: animalName(claim.animal_id) });
      else setToast('Collar linked to your farm ✅');
    } catch (e) {
      if (e.data?.can_set_up) setClaim(c => ({ ...c, newSerial: e.data.serial, apn: c.apn || '' }));
      else setToast(e.message);
    } finally { setBusy(false); }
  };

  const connectNew = () => run(async () => {
    const sheet = await api('POST', '/collars/new', { serial: claim.newSerial, apn: claim.apn, animal_id: claim.animal_id || null });
    setGuide({ sheet, animalName: animalName(claim.animal_id) });
    setClaim(null); setSelectedId(sheet.id);
  });

  // Never heard from: carry on its setup. Heard from before: this is a new setup (new SIM, new APN).
  const openGuide = (c) => run(async () => {
    const sheet = await api(c.status === 'waiting' ? 'GET' : 'POST', `/collars/${c.id}/setup`);
    setGuide({ sheet, animalName: c.animal_name });
  });

  const guideId = guide?.sheet.id;
  const refreshGuide = useCallback(() => api('GET', `/collars/${guideId}/setup`), [api, guideId]);
  const saveGuideApn = useCallback((apn) => api('PATCH', `/collars/${guideId}`, { apn }), [api, guideId]);
  const restartGuide = useCallback(() => api('POST', `/collars/${guideId}/setup`), [api, guideId]);

  const addDemo = () => run(async () => {
    const r = await api('POST', '/collars/demo');
    setSelectedId(r.collar_id);
    setView('live');
  }, 'Demo collar added. Tap it, then press "Walk" to watch it move.');

  const addPhone = () => setNewTracker({ animal_id: '', paddock_id: paddocks[0]?.id || '' });
  const saveTracker = () => run(async () => {
    const r = await api('POST', '/collars/phone', {
      animal_id: newTracker.animal_id || null, paddock_id: newTracker.paddock_id || null,
    });
    setNewTracker(null);
    setSelectedId(r.collar_id);
    setView('live');
  }, 'PFUMA tracker added. On the device you will carry, open it and press "Start PFUMA tracker".');

  const searchPlaces = async (q) => {
    if (!q.trim()) return;
    setPlaces('loading');
    try {
      const found = await findPlaces(q);
      if (found.length === 1) { goTo(found[0]); return; }
      setPlaces(found);
    } catch { setPlaces(null); setToast("Couldn't search for places. Check your internet, or zoom the map by hand."); }
  };
  const goTo = (pl) => { setFitKey({ lat: pl.lat, lon: pl.lon, zoom: pl.zoom, exact: true }); setPlaces(null); };

  const openEditor = (ed) => {
    setEditor(ed); setPlaces(null); setPlaceQ('');
    // Nothing on the map yet: start near the farmer's own district, not all of Zimbabwe.
    const home = [currentUser.district, currentUser.province].filter(Boolean).join(', ');
    if (!ed.id && !paddocks.length && !collars.some(c => c.last_lat != null) && home) {
      findPlaces(home).then(f => f[0] && setFitKey({ lat: f[0].lat, lon: f[0].lon, zoom: 13, exact: true })).catch(() => {});
    }
  };

  const saveEditor = () => run(async () => {
    const body = { name: editor.name, polygon: editor.points, buffer_m: editor.buffer_m };
    if (editor.id) await api('PATCH', `/paddocks/${editor.id}`, body);
    else await api('POST', '/paddocks', body);
    setEditor(null); setFitKey(Date.now());
  }, editor?.id ? 'Paddock updated' : 'Paddock saved ✅');

  const deletePaddock = () => {
    if (!window.confirm(`Delete ${editor.name}? Collars in it will stop warning you until you choose another paddock.`)) return;
    run(async () => { await api('DELETE', `/paddocks/${editor.id}`); setEditor(null); }, 'Paddock deleted');
  };

  const addCornerHere = () => {
    if (!navigator.geolocation) { setToast("This phone can't share its location."); return; }
    setToast('Finding where you are…');
    navigator.geolocation.getCurrentPosition(
      pos => {
        const p = [+pos.coords.latitude.toFixed(7), +pos.coords.longitude.toFixed(7)];
        setEditor(ed => ({ ...ed, points: [...ed.points, p] }));
        setFitKey({ lat: p[0], lon: p[1], zoom: 18 });
        setToast(`Corner added (accurate to about ${Math.round(pos.coords.accuracy)} m)`);
      },
      () => setToast('Allow location for PFUMA in your phone settings, then try again.'),
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
    );
  };

  const findMe = () => navigator.geolocation?.getCurrentPosition(
    pos => setFitKey({ lat: pos.coords.latitude, lon: pos.coords.longitude, zoom: 17 }),
    () => setToast('Allow location for PFUMA in your phone settings, then try again.'),
    { enableHighAccuracy: true, timeout: 20000 },
  );

  const ack = (ids) => run(() => api('POST', '/collar-events/ack', ids ? { ids } : {}));

  const removeCollar = (c) => {
    const who = c.animal_name ? ` (on ${c.animal_name})` : '';
    if (!window.confirm(c.is_demo ? 'Remove this demo collar?'
      : `Remove collar ${c.serial}${who} from your farm?

It stops showing on your map and you won't get its warnings. `
        + 'You can add it back any time with the code on its sticker.')) return;
    run(async () => { await api('POST', `/collars/${c.id}/unlink`); setSettings(null); setSelectedId(null); }, 'Collar removed');
  };
  const pauseCollar = (c, pause) => run(() => api('POST', `/collars/${c.id}/pause`, { pause }),
    pause ? 'Pause sent. It pauses when the collar next checks in.' : 'Resume sent. It resumes when the collar next checks in.');

  // ── render ──
  if (!loaded) return <div className="p-8 text-gray-500">Loading your collars…</div>;

  const noPaddock = paddocks.length === 0;
  const noCollar = collars.length === 0;

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6 space-y-5">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <p className="pf-eyebrow mb-1">Herd management</p>
          <h1 className="text-2xl sm:text-3xl font-bold text-gray-900">Collars & paddocks</h1>
          <p className="text-gray-600 mt-1">See where your animals are and get a warning when one leaves its paddock.</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button variant="secondary" icon={Pencil} onClick={() => openEditor({ name: noPaddock ? 'Home paddock' : `Paddock ${paddocks.length + 1}`, points: [], buffer_m: 15 })}>Draw a paddock</Button>
          <Button icon={QrCode} onClick={() => setClaim({ code: '', animal_id: '' })}>Add a collar</Button>
          <Button variant="secondary" icon={Radio} onClick={addPhone} disabled={busy} data-testid="add-phone">Add a PFUMA tracker</Button>
        </div>
      </div>

      <div className="inline-flex rounded-xl bg-gray-100 p-1" role="tablist" aria-label="Collars view">
        {[['live', 'Live map', Activity], ['manage', 'Paddocks & collars', ListChecks]].map(([k, label, Icon]) => (
          <button key={k} role="tab" aria-selected={view === k} onClick={() => setView(k)}
            className={`flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-sm font-semibold transition ${view === k ? 'bg-white shadow text-gray-900' : 'text-gray-600 hover:text-gray-900'}`}>
            <Icon size={15} />{label}
          </button>
        ))}
      </div>

      {error && <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}

      {/* Alerts the farmer hasn't seen yet */}
      {alerts.length > 0 && (
        <section aria-label="New alerts" className="space-y-2">
          {alerts.slice(0, 4).map(e => (
            <div key={e.id} className={`rounded-xl border px-4 py-3 flex items-start gap-3 ${EVENT_STYLE[e.kind] || 'border-amber-200 bg-amber-50'}`}>
              <div className="flex-1 min-w-0">
                <p className="font-bold text-gray-900">{e.title}</p>
                <p className="text-sm text-gray-700">{e.message}</p>
                <p className="text-xs text-gray-500 mt-0.5">{e.ago}</p>
              </div>
              <div className="flex flex-col sm:flex-row gap-1.5 shrink-0">
                {e.lat != null && <Button size="sm" variant="secondary" icon={MapPin}
                  onClick={() => { setView('manage'); setSelectedId(e.collar_id); setFitKey({ lat: e.lat, lon: e.lon, zoom: 17 }); }}>Show</Button>}
                <Button size="sm" variant="ghost" onClick={() => ack([e.id])}>Seen</Button>
              </div>
            </div>
          ))}
          {alerts.length > 1 && <button className="text-sm font-semibold text-bark-500" onClick={() => ack()}>Mark all {alerts.length} as seen</button>}
        </section>
      )}

      {view === 'live' && (
        <LiveBoard api={api} paddocks={paddocks} walking={walking} setWalking={setWalking} tick={tick}
          onSettings={(c) => setSettings({ ...c })} onConnect={openGuide} run={run} busy={busy} onPause={pauseCollar}
          onPhone={(c) => setPhone(c)} />
      )}

      {view === 'manage' && <>
      {/* First-time setup: two steps, in order */}
      {(noPaddock || noCollar) && (
        <section className="grid sm:grid-cols-2 gap-3">
          <SetupStep n={1} done={!noPaddock} title="Draw your paddock"
            text="Find your farm on the map (search for the nearest place), then tap each corner of your fence. You can do this from anywhere."
            action={noPaddock && <Button size="sm" icon={Pencil} onClick={() => openEditor({ name: 'Home paddock', points: [], buffer_m: 15 })}>Draw paddock</Button>} />
          <SetupStep n={2} done={!noCollar} title="Add a collar"
            text="Point your phone camera at the QR code on the collar's sticker, or type the code (like PF-AB3K-9XQ2)."
            action={noCollar && (
              <div className="flex gap-2 flex-wrap">
                <Button size="sm" icon={QrCode} onClick={() => setClaim({ code: '', animal_id: '' })}>Add collar</Button>
                <Button size="sm" variant="secondary" icon={Footprints} onClick={addDemo} disabled={busy}>Try a demo collar</Button>
              </div>
            )} />
        </section>
      )}

      <div className="grid lg:grid-cols-[1fr_360px] gap-5 items-start">
        <div className="space-y-2">
          <div className="relative">
            <CollarMap paddocks={paddocks} collars={named} track={track} selectedId={selectedId}
              onSelectCollar={setSelectedId} fitKey={fitKey} className="h-[360px] sm:h-[520px]" />
            <button onClick={findMe} className="absolute left-3 bottom-3 z-[500] bg-white rounded-xl shadow px-3 py-2 text-sm font-semibold text-gray-800 flex items-center gap-1.5">
              <LocateFixed size={16} /> Where am I?
            </button>
          </div>
          <Legend />
        </div>

        <aside className="space-y-3" aria-label="Your collars">
          {named.length === 0 && (
            <div className="pf-card p-5 text-sm text-gray-600">No collars yet. Add one with the code on its sticker, or try a demo collar to see how it works.</div>
          )}
          {named.map(c => (
            <CollarCard key={c.id} c={c} selected={c.id === selectedId} busy={busy} walking={walking.id === c.id}
              onSelect={() => { setSelectedId(c.id); if (c.last_lat != null) setFitKey({ lat: c.last_lat, lon: c.last_lon, zoom: 17 }); }}
              onLocate={() => run(() => api('POST', `/collars/${c.id}/locate`), 'Asked the collar where it is. You\'ll see it when it next checks in.')}
              onConnect={() => openGuide(c)}
              onSettings={() => setSettings({ ...c })}
              onRemove={() => removeCollar(c)}
              onStep={() => run(() => api('POST', `/collars/${c.id}/demo-step`, { pace_m: walking.pace }))}
              onWalk={() => setWalking(w => ({ ...w, id: w.id === c.id ? null : c.id }))}
              onPause={(pause) => pauseCollar(c, pause)}
              onPhone={() => setPhone(c)}
            />
          ))}
          {collars.some(c => !c.is_demo) && <SmartAlerts api={api} run={run} busy={busy} />}
          {paddocks.length > 0 && (
            <div className="pf-card p-4">
              <p className="text-sm font-bold text-gray-900 mb-2">Your paddocks</p>
              <ul className="space-y-1.5">
                {paddocks.map(p => (
                  <li key={p.id} className="flex items-center justify-between gap-2 text-sm">
                    <span className="text-gray-800">{p.name} <span className="text-gray-500">· {Number(p.area_ha).toFixed(1)} ha · {p.collar_count} collar{p.collar_count === 1 ? '' : 's'}</span></span>
                    <button className="text-bark-500 font-semibold" onClick={() => { openEditor({ id: p.id, name: p.name, points: p.polygon, buffer_m: p.buffer_m }); setFitKey(Date.now()); }}>Edit</button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {events.length > 0 && (
            <details className="pf-card p-4">
              <summary className="text-sm font-bold text-gray-900 cursor-pointer flex items-center gap-2"><Bell size={15} /> Alert history</summary>
              <div className="flex gap-1.5 mt-3" role="radiogroup" aria-label="Show alerts">
                {ALERT_FILTERS.map(([k, label]) => (
                  <button key={k} role="radio" aria-checked={alertFilter === k} onClick={() => setAlertFilter(k)}
                    className={`rounded-lg px-2.5 py-1 text-xs font-semibold border ${alertFilter === k ? 'border-bark-500 bg-bark-50 text-bark-700' : 'border-gray-200 text-gray-600'}`}>{label}</button>
                ))}
              </div>
              <ul className="mt-2 space-y-2">
                {shownEvents.length === 0 && <li className="text-sm text-gray-500">Nothing here.</li>}
                {shownEvents.slice(0, 30).map(e => (
                  <li key={e.id} className="text-sm"><span className="font-semibold text-gray-800">{e.title}</span><br /><span className="text-xs text-gray-500">{e.ago}</span></li>
                ))}
              </ul>
            </details>
          )}
        </aside>
      </div>
      </>}

      {/* Add collar */}
      {claim && (
        <Modal title="Add a collar" onClose={() => setClaim(null)}>
          <p className="text-sm text-gray-600 mb-4">Type the <b>serial number printed on the collar's label</b>, or the PF- code on the sticker from GRIWD.
            If there's a QR sticker, you can also point your phone camera at it.</p>
          <Field label="Serial number or code">
            <input className={`${inputCls} font-mono tracking-widest uppercase`} value={claim.code} autoFocus
              placeholder="e.g. 2A9ON50677 or PF-AB3K-9XQ2" autoCapitalize="characters" autoComplete="off"
              onChange={e => setClaim({ ...claim, code: e.target.value.toUpperCase(), newSerial: undefined })} />
          </Field>
          <Field label="Which animal will wear it?" hint="You can choose this later too.">
            <select className={inputCls} value={claim.animal_id} onChange={e => setClaim({ ...claim, animal_id: e.target.value })}>
              <option value="">Choose later</option>
              {cattleFree.map(a => <option key={a.id} value={a.id}>{a.name}{a.tagId ? ` (${a.tagId})` : ''}: {a.species}</option>)}
            </select>
          </Field>
          {claim.newSerial ? (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-4">
              <p className="font-bold text-gray-900">Collar {claim.newSerial} isn't on PFUMA yet</p>
              <p className="text-sm text-gray-700 mt-1">You can connect it yourself now. It takes about 5 minutes: you need the collar's magnet,
                its SIM with data, and Chrome on an Android phone or laptop with Bluetooth on. We'll show you each step.</p>
              <Field label="SIM APN (optional)" hint="On a phone using the same network: Settings → Mobile network → Access point names. Leave empty to try the default.">
                <input className={inputCls} value={claim.apn || ''} onChange={e => setClaim({ ...claim, apn: e.target.value })} placeholder="default" />
              </Field>
              <Button className="w-full" onClick={connectNew} loading={busy}>Connect it myself</Button>
              <button className="w-full mt-2 text-sm font-semibold text-gray-600 py-1" onClick={() => setClaim({ ...claim, newSerial: undefined })}>I typed it wrong</button>
            </div>
          ) : (
            <Button className="w-full" onClick={saveClaim} loading={busy} disabled={claim.code.replace(/[^A-Z0-9]/gi, '').length < 4}>Add collar</Button>
          )}
        </Modal>
      )}

      {/* Paddock editor */}
      {editor && (
        <Modal title={editor.id ? `Edit ${editor.name}` : 'Draw your paddock'} onClose={() => setEditor(null)} wide>
          <ol className="text-sm text-gray-700 mb-3 space-y-1 list-decimal pl-5">
            <li><b>Find your farm:</b> search for the nearest town, village or school, then zoom in with <b>+</b> until you can see your fence.</li>
            <li><b>Tap each corner</b> of the paddock on the map, going round the fence in order. Drag a corner to move it.</li>
          </ol>
          <form className="relative mb-2" onSubmit={e => { e.preventDefault(); searchPlaces(placeQ); }}>
            <div className="flex gap-2">
              <input className={`${inputCls} py-2.5`} value={placeQ} onChange={e => setPlaceQ(e.target.value)}
                placeholder="Search a place, e.g. Marondera or Wedza" aria-label="Search for a place" />
              <Button type="submit" icon={Search} loading={places === 'loading'}>Find</Button>
            </div>
            {Array.isArray(places) && (
              <ul className="absolute left-0 right-0 top-full mt-1 z-[600] bg-white rounded-xl shadow-lg border border-gray-200 max-h-64 overflow-y-auto">
                {places.length === 0 && <li className="px-4 py-3 text-sm text-gray-600">No places found. Try a nearby town, or zoom the map by hand.</li>}
                {places.map((pl, i) => (
                  <li key={i}><button type="button" onClick={() => goTo(pl)} className="w-full text-left px-4 py-2.5 text-sm hover:bg-cream border-b border-gray-100 last:border-0">{pl.name}</button></li>
                ))}
              </ul>
            )}
          </form>
          <CollarMap paddocks={paddocks.filter(p => p.id !== editor.id)} collars={named}
            draw={{
              points: editor.points,
              onChange: pts => setEditor(ed => ({ ...ed, points: pts })),
              onTooFar: () => setToast('Zoom in closer to your farm first (press + on the map), so each corner lands in the right place.'),
            }}
            fitKey={fitKey ?? 'editor'} className="h-[340px] sm:h-[440px]" />
          <div className="flex flex-wrap gap-2 mt-3">
            <Button size="sm" variant="ghost" icon={Undo2} onClick={() => setEditor(ed => ({ ...ed, points: ed.points.slice(0, -1) }))} disabled={!editor.points.length}>Undo corner</Button>
            <Button size="sm" variant="ghost" onClick={() => setEditor(ed => ({ ...ed, points: [] }))} disabled={!editor.points.length}>Start again</Button>
          </div>
          <details className="mt-2 text-sm text-gray-600">
            <summary className="cursor-pointer font-semibold text-gray-700">Standing at the fence right now?</summary>
            <p className="mt-1.5 mb-2">You can also walk round the paddock and add each corner from where you stand. The map works without this.</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" icon={Crosshair} onClick={addCornerHere}>Add a corner where I'm standing</Button>
              <Button size="sm" variant="ghost" icon={LocateFixed} onClick={findMe}>Show where I am</Button>
            </div>
          </details>
          <p className="text-sm mt-3 font-semibold text-gray-800">
            {editor.points.length < 3
              ? `${editor.points.length} corner${editor.points.length === 1 ? '' : 's'}. Tap at least ${3 - editor.points.length} more on the map.`
              : `${editor.points.length} corners · about ${areaHa(editor.points).toFixed(1)} hectares`}
          </p>
          <div className="grid sm:grid-cols-2 gap-x-4 mt-4">
            <Field label="Paddock name">
              <input className={inputCls} value={editor.name} onChange={e => setEditor({ ...editor, name: e.target.value })} maxLength={80} />
            </Field>
            <Field label={`Warn me when an animal is ${editor.buffer_m} m past the fence`}
              hint="Location is only accurate to about 10 m, so a small gap stops false alarms when animals graze along the fence.">
              <input type="range" min={10} max={100} step={5} value={editor.buffer_m} className="w-full accent-bark-500 mt-3"
                onChange={e => setEditor({ ...editor, buffer_m: +e.target.value })} />
            </Field>
          </div>
          <div className="flex flex-wrap gap-2 justify-between">
            {editor.id ? <Button variant="ghost" icon={Trash2} className="text-red-700" onClick={deletePaddock}>Delete paddock</Button> : <span />}
            <Button onClick={saveEditor} loading={busy} disabled={editor.points.length < 3}>Save paddock</Button>
          </div>
        </Modal>
      )}

      {/* Collar settings */}
      {newTracker && (
        <Modal title="Add a PFUMA tracker" onClose={() => setNewTracker(null)}>
          <Field label="Which animal is it tracking?" hint="Its name shows on the map and in the alerts. You can change this later in Settings.">
            <select className={inputCls} value={newTracker.animal_id} onChange={e => setNewTracker({ ...newTracker, animal_id: e.target.value })} data-testid="tracker-animal">
              <option value="">No animal yet</option>
              {cattleFree.map(a => <option key={a.id} value={a.id}>{a.name}{a.tagId ? ` (${a.tagId})` : ''}</option>)}
            </select>
          </Field>
          <Field label="Paddock it should stay in" hint="Pick the paddock the animal will be in. PFUMA warns you when it goes past this fence.">
            <select className={inputCls} value={newTracker.paddock_id} onChange={e => setNewTracker({ ...newTracker, paddock_id: e.target.value })} data-testid="tracker-paddock">
              <option value="">None (no warnings)</option>
              {paddocks.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </Field>
          <Button className="w-full" loading={busy} onClick={saveTracker} data-testid="tracker-save">Add tracker</Button>
        </Modal>
      )}

      {settings && (
        <Modal title={`${settings.display_name}: settings`} onClose={() => setSettings(null)}>
          <Field label="Animal wearing this collar">
            <select className={inputCls} value={settings.animal_id || ''} onChange={e => setSettings({ ...settings, animal_id: e.target.value ? +e.target.value : null })}>
              <option value="">No animal</option>
              {animals.filter(a => a.id === settings.animal_id || !collars.some(c => c.animal_id === a.id)).map(a => <option key={a.id} value={a.id}>{a.name}{a.tagId ? ` (${a.tagId})` : ''}</option>)}
            </select>
          </Field>
          <Field label="Paddock it should stay in">
            <select className={inputCls} value={settings.paddock_id || ''} onChange={e => setSettings({ ...settings, paddock_id: e.target.value ? +e.target.value : null })}>
              <option value="">None (no warnings)</option>
              {paddocks.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </Field>
          {!settings.is_demo && !settings.is_phone && settings.paused && (
            <p className="text-sm text-gray-700 bg-gray-50 border border-gray-200 rounded-xl px-3.5 py-3 mb-4">This collar is paused.
              Resume tracking first (on the collar's card), then choose how often it reports.</p>
          )}
          {!settings.is_demo && !settings.is_phone && !settings.paused && (
            <Field label="How quickly do you want to know?" hint="Checking more often means faster warnings but a shorter battery life. Your new setting starts when the collar next sends an update.">
              <div className="space-y-2">
                {Object.entries(presets).filter(([k, p]) => k !== 'demo' && !p.hidden).map(([k, p]) => (
                  <label key={k} className={`flex items-center gap-3 rounded-xl border px-3.5 py-3 cursor-pointer ${settings.preset === k ? 'border-bark-500 bg-bark-50' : 'border-gray-200'}`}>
                    <input type="radio" name="preset" checked={settings.preset === k} onChange={() => setSettings({ ...settings, preset: k })} className="accent-bark-500" />
                    <span className="flex-1"><span className="font-semibold text-gray-900">{p.label}</span><br /><span className="text-xs text-gray-500">Battery lasts {p.battery}</span></span>
                  </label>
                ))}
              </div>
            </Field>
          )}
          <Button className="w-full" loading={busy} onClick={async () => {
            const original = collars.find(c => c.id === settings.id);
            const patch = {};
            ['animal_id', 'paddock_id', 'preset'].forEach(k => { if (settings[k] !== original[k]) patch[k] = settings[k]; });
            if (await run(() => api('PATCH', `/collars/${settings.id}`, patch), 'Saved')) setSettings(null);
          }}>Save</Button>
          <button className="w-full mt-4 text-sm font-semibold text-red-700 py-2" onClick={() => removeCollar(settings)}>{settings.is_demo ? 'Remove demo collar' : settings.is_phone ? 'Remove this PFUMA tracker' : 'Remove collar from my farm'}</button>
        </Modal>
      )}

      {guide && (
        <SetupGuide audience="farmer" sheet={guide.sheet} animalName={guide.animalName}
          refresh={refreshGuide} saveApn={saveGuideApn} restart={restartGuide}
          onClose={() => { setGuide(null); load(); }} />
      )}

      {phone && <PhoneTracker collar={phone} api={api} paddocks={paddocks} onClose={() => { setPhone(null); load(); }} />}

      {toast && (
        <div role="status" className="fixed bottom-5 left-1/2 -translate-x-1/2 z-[1100] bg-gray-900 text-white text-sm font-medium px-4 py-3 rounded-xl shadow-lg max-w-[92vw]">{toast}</div>
      )}
    </div>
  );
}

function SetupStep({ n, done, title, text, action }) {
  return (
    <div className={`pf-card p-4 flex gap-3 ${done ? 'opacity-70' : ''}`}>
      <div className={`w-8 h-8 shrink-0 rounded-full flex items-center justify-center font-bold text-sm ${done ? 'bg-green-600 text-white' : 'bg-bark-500 text-white'}`}>
        {done ? <CheckCircle2 size={18} /> : n}
      </div>
      <div className="min-w-0">
        <p className="font-bold text-gray-900">{title}{done && <span className="text-green-700 font-semibold text-sm"> · done</span>}</p>
        <p className="text-sm text-gray-600 mt-0.5 mb-2">{text}</p>
        {action}
      </div>
    </div>
  );
}

function Legend() {
  const items = [['inside', 'Inside'], ['edge', 'Near the fence'], ['outside', 'Outside'], ['quiet', 'No signal'], ['paused', 'Paused']];
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-600 px-1">
      {items.map(([k, l]) => (
        <span key={k} className="flex items-center gap-1.5"><span className="w-3 h-3 rounded-full" style={{ background: STATUS_COLOR[k] }} />{l}</span>
      ))}
      <span className="flex items-center gap-1.5"><span className="w-4 border-t-2 border-dashed border-blue-600" />Path today</span>
    </div>
  );
}

export const PhoneBadge = () => (
  <span className="ml-2 text-[11px] font-semibold text-sky-700 bg-sky-50 rounded px-1.5 py-0.5 align-middle">TRACKER</span>
);

function CollarCard({ c, selected, busy, walking, onSelect, onLocate, onSettings, onStep, onWalk, onConnect, onPause, onRemove, onPhone }) {
  const text = (STATUS_TEXT[c.status] || (() => c.status))(c);
  const help = c.is_phone ? (c.status === 'waiting' ? 'Open PFUMA on the device you will carry, then press "Start PFUMA tracker".' : null) : STATUS_HELP[c.status];
  const alarms = (c.alarms || []).filter(a => ALARM_TEXT[a]);
  return (
    <div className={`pf-card p-4 transition ${selected ? 'ring-2 ring-bark-500' : ''} ${c.status === 'outside' ? 'border-red-300' : ''}`}>
      <button className="w-full text-left" onClick={onSelect}>
        <div className="flex items-start gap-3">
          <span className="mt-1 w-3.5 h-3.5 rounded-full shrink-0" style={{ background: STATUS_COLOR[c.status] }} aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="font-bold text-gray-900 truncate">{c.display_name}{c.is_demo ? <span className="ml-2 text-[11px] font-semibold text-bark-500 bg-bark-50 rounded px-1.5 py-0.5 align-middle">DEMO</span> : null}{c.is_phone ? <PhoneBadge /> : null}</p>
            <p className={`text-sm font-semibold ${c.status === 'outside' ? 'text-red-700' : c.status === 'inside' ? 'text-green-800' : 'text-gray-700'}`}>{text}</p>
            <p className="text-xs text-gray-500 mt-0.5 flex items-center gap-3 flex-wrap">
              <span>Last heard {c.seen_ago}</span>
              {!c.is_demo && c.status !== 'waiting' && <BatteryGauge pct={c.battery_pct} volts={c.battery_v} level={c.battery_level} seenAgo={c.seen_ago} />}
              {c.settings_waiting > 0 && <span className="flex items-center gap-1"><Radio size={12} />{c.settings_waiting} setting{c.settings_waiting === 1 ? '' : 's'} waiting</span>}
            </p>
          </div>
        </div>
      </button>
      {c.stolen && (
        <p className="text-xs font-semibold text-red-900 bg-red-50 border border-red-300 rounded-lg px-3 py-2 mt-2" data-testid="collar-stolen">
          Reported stolen: the police can follow this collar. It can't be paused or removed until the report is closed (on the animal's page).</p>
      )}
      {c.not_moving_since && (
        <p className="text-xs font-semibold text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-2" data-testid="not-moving">
          Hasn't moved since {c.not_moving_since}. Check the animal, and that the collar is still on.</p>
      )}
      {alarms.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {alarms.map(a => <span key={a} className="text-xs font-semibold text-red-800 bg-red-50 border border-red-200 rounded-lg px-2 py-0.5 flex items-center gap-1"><AlertTriangle size={12} />{ALARM_TEXT[a]}</span>)}
        </div>
      )}
      {help && <p className="text-xs text-gray-600 bg-cream rounded-lg px-3 py-2 mt-2">{help}</p>}
      {(c.battery_level === 'low' || c.battery_level === 'critical') && !c.is_demo && (
        <p className={`text-xs font-semibold mt-2 ${c.battery_level === 'critical' ? 'text-red-700' : 'text-amber-800'}`}>
          {c.battery_level === 'critical' ? 'Battery almost empty: replace it now or the collar will stop sending.' : 'Battery low: plan to replace it soon.'}</p>
      )}
      {!c.is_demo && !c.is_phone && <div className="mt-2"><PowerNote c={c} /></div>}
      <div className="flex flex-wrap gap-1.5 mt-3">
        {c.is_phone ? (
          <Button size="sm" icon={Radio} onClick={onPhone} data-testid="track-phone">Start PFUMA tracker</Button>
        ) : c.is_demo ? (
          <>
            <Button size="sm" variant={walking ? 'primary' : 'secondary'} icon={walking ? Pause : Play} onClick={onWalk} disabled={!c.paddock_id}>{walking ? 'Stop walking' : 'Walk'}</Button>
            <Button size="sm" variant="ghost" icon={Footprints} onClick={onStep} disabled={busy || !c.paddock_id}>One step</Button>
          </>
        ) : c.status === 'waiting' ? (
          <Button size="sm" icon={Radio} onClick={onConnect} disabled={busy}>Connect it</Button>
        ) : (
          <>
            {!c.paused && <Button size="sm" variant="secondary" icon={Crosshair} onClick={onLocate} disabled={busy}>Find it now</Button>}
            {!(c.stolen && !c.paused) && <PauseButton c={c} busy={busy} onToggle={onPause} />}
          </>
        )}
        <Button size="sm" variant="ghost" icon={Settings2} onClick={onSettings}>Settings</Button>
        {onRemove && !c.stolen && <Button size="sm" variant="ghost" icon={Trash2} onClick={onRemove} disabled={busy}>Remove</Button>}
      </div>
    </div>
  );
}
