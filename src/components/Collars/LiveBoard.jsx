import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Crosshair, Footprints, Play, Pause, Radio, Settings2, Navigation, LocateFixed, Activity, Maximize2, Minimize2, Volume2, VolumeX,
} from 'lucide-react';
import { Button } from '../ui';
import CollarMap, { STATUS_COLOR, trailColor } from './CollarMap';
import { useOutsideAlarm } from './alarm';
import { BatteryGauge, PowerNote, PauseButton } from './Power';

const COMPASS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
const compass = (deg) => (deg == null ? '' : COMPASS[Math.round(deg / 45) % 8]);

const fenceText = (c) => {
  if (c.last_dist_m == null) return c.paddock_id ? '' : 'No paddock chosen';
  const d = Number(c.last_dist_m);
  return d >= 0 ? `${d.toFixed(1)} m inside the fence` : `${Math.abs(d).toFixed(1)} m outside the fence`;
};

const STATUS_SHORT = {
  inside: 'Inside', edge: 'Near the fence', outside: 'Outside', quiet: 'No update', waiting: 'Waiting', no_paddock: 'No paddock', paused: 'Paused',
};

const PACES = [
  { m: 1, label: '1 m', hint: 'Slow: shows every metre' },
  { m: 3, label: '3 m', hint: 'Walking pace' },
  { m: 10, label: '10 m', hint: 'Fast: reaches the fence quickly' },
];

const WINDOWS = [[15, '15 min'], [60, '1 hour'], [360, '6 hours'], [1440, '24 hours']];

/**
 * Live dashboard: every collared animal moving on the map, its trail, and
 * the numbers behind it (distance to the fence, speed, heading, battery).
 */
export default function LiveBoard({ api, paddocks, walking, setWalking, tick, onSettings, onConnect, run, busy, onPause, onPhone }) {
  const [data, setData] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [follow, setFollow] = useState(false);
  const [minutes, setMinutes] = useState(60);
  const [fitKey, setFitKey] = useState(null);
  const inFlight = useRef(false);
  const again = useRef(false);
  const first = useRef(true);
  const [full, setFull] = useState(false);   // map filling the whole screen (for showing it to people)
  const mapBox = useRef(null);
  const outKey = data ? data.collars.filter(c => c.status === 'outside').map(c => c.id).join(',') : '';
  const [sound, toggleSound] = useOutsideAlarm(outKey);

  // Real browser full screen where allowed (hides the address bar on a phone);
  // otherwise the map still covers the page. Esc / the phone's back gesture leaves it.
  const enterFull = async () => {
    setFull(true);
    try { await mapBox.current?.requestFullscreen?.({ navigationUI: 'hide' }); } catch { /* CSS full screen only */ }
    setTimeout(() => setFitKey(Date.now()), 300);
  };
  const exitFull = async () => {
    setFull(false);
    if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch { /* already out */ } }
  };
  useEffect(() => {
    const onFs = () => { if (!document.fullscreenElement) setFull(false); };
    const onKey = (e) => { if (e.key === 'Escape') setFull(false); };
    document.addEventListener('fullscreenchange', onFs);
    window.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('fullscreenchange', onFs); window.removeEventListener('keydown', onKey); };
  }, []);

  const load = useCallback(async () => {
    if (document.hidden) return;
    // A refresh asked for while one is running (e.g. right after a step) runs
    // as soon as that one ends, so the map never lags a step behind.
    if (inFlight.current) { again.current = true; return; }
    inFlight.current = true;
    try {
      const d = await api('GET', `/collars/live?minutes=${minutes}`);
      setData(d);
      if (first.current) { first.current = false; setFitKey(Date.now()); }
    } catch { /* keep the last picture; the next poll retries */ }
    finally {
      inFlight.current = false;
      if (again.current) { again.current = false; load(); }
    }
  }, [api, minutes]);

  useEffect(() => { load(); const t = setInterval(load, 2500); return () => clearInterval(t); }, [load]);
  useEffect(() => { if (tick) load(); }, [tick]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!data) return <div className="pf-card p-8 text-gray-500">Loading the live map…</div>;

  const collars = data.collars.map(c => ({ ...c, display_name: c.animal_name || c.label || c.serial }));
  const sel = collars.find(c => c.id === selectedId);
  const count = (k) => collars.filter(c => c.status === k).length;
  const lowBatt = collars.filter(c => !c.is_demo && (c.battery_level === 'low' || c.battery_level === 'critical')).length;
  const tiles = [
    ['Collared animals', collars.length, 'text-gray-900'],
    ['Inside', count('inside'), 'text-green-800'],
    ['Near the fence', count('edge'), 'text-amber-700'],
    ['Outside', count('outside'), 'text-red-700'],
    ['No update', count('quiet') + count('waiting'), 'text-stone-600'],
    ['Paused', count('paused'), 'text-slate-600'],
    ['Low battery', lowBatt, lowBatt ? 'text-red-700' : 'text-gray-900'],
  ];

  const pick = (id, zoomIn) => {
    setSelectedId(id);
    const c = collars.find(x => x.id === id);
    // Zoom 20: about 7 pixels per metre, so a 1 m step is visible.
    if (zoomIn && c?.last_lat != null) setFitKey({ lat: Number(c.last_lat), lon: Number(c.last_lon), zoom: 20, exact: true });
  };

  return (
    <div className="space-y-4">
      {/* Herd at a glance */}
      <div className="grid grid-cols-3 lg:grid-cols-6 gap-2.5">
        {tiles.map(([label, n, cls]) => (
          <div key={label} className="pf-card px-3.5 py-3">
            <p className={`text-2xl font-bold tabular-nums ${cls}`}>{n}</p>
            <p className="text-xs text-gray-600 font-medium leading-tight">{label}</p>
          </div>
        ))}
      </div>

      <div className="grid lg:grid-cols-[1fr_340px] gap-4 items-start">
        <div className="space-y-2">
          <div ref={mapBox} className={full ? 'fixed inset-0 z-[1150] bg-black' : 'relative'} data-testid="live-map-box">
            {/* The map's own class list must never change: Leaflet adds its classes to that element,
                and a React re-render with a new className would wipe them. Size the wrapper instead. */}
            <div className={full ? 'h-full' : 'h-[420px] sm:h-[600px]'}>
              <CollarMap paddocks={paddocks} collars={collars} trails={data.trails} selectedId={selectedId}
                onSelectCollar={(id) => pick(id, false)} followId={follow ? selectedId : null}
                fitKey={fitKey} className="h-full" />
            </div>
            <div className="absolute left-3 top-[86px] z-[500] flex flex-col gap-1.5">
              <span className="bg-white/95 rounded-lg shadow px-2.5 py-1 text-xs font-bold text-green-800 flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-green-600 animate-pulse" />LIVE
              </span>
            </div>
            <button onClick={full ? exitFull : enterFull} data-testid="map-fullscreen"
              aria-label={full ? 'Exit full screen' : 'Full screen map'}
              className="absolute right-3 top-[62px] z-[500] bg-white rounded-xl shadow px-3 py-2 text-sm font-semibold text-gray-800 flex items-center gap-1.5">
              {full ? <><Minimize2 size={16} /> Exit full screen</> : <><Maximize2 size={16} /> Full screen</>}
            </button>
            <button onClick={toggleSound} data-testid="map-sound" aria-pressed={sound}
              aria-label={sound ? 'Turn the outside alarm sound off' : 'Turn the outside alarm sound on'}
              className={`absolute right-3 top-[106px] z-[500] rounded-xl shadow px-3 py-2 text-sm font-semibold flex items-center gap-1.5 ${sound ? 'bg-white text-gray-800' : 'bg-gray-700 text-white'}`}>
              {sound ? <><Volume2 size={16} /> Alarm sound on</> : <><VolumeX size={16} /> Alarm sound off</>}
            </button>
            {full && <FullScreenStatus collars={collars} sel={sel} onPick={(id) => { pick(id, true); setFollow(true); }} />}
            <button onClick={() => setFitKey(Date.now())}
              className="absolute left-3 bottom-3 z-[500] bg-white rounded-xl shadow px-3 py-2 text-sm font-semibold text-gray-800 flex items-center gap-1.5">
              <LocateFixed size={16} /> Show all
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-gray-600 px-1">
            {['inside', 'edge', 'outside', 'quiet'].map(k => (
              <span key={k} className="flex items-center gap-1.5"><span className="w-3 h-3 rounded-full" style={{ background: STATUS_COLOR[k] }} />{STATUS_SHORT[k]}</span>
            ))}
            <span className="flex items-center gap-1.5">
              Trail:
              <select value={minutes} onChange={e => setMinutes(+e.target.value)} className="rounded-lg border border-gray-300 px-1.5 py-0.5 text-xs bg-white">
                {WINDOWS.map(([v, l]) => <option key={v} value={v}>last {l}</option>)}
              </select>
            </span>
          </div>
        </div>

        {/* The chosen animal, in detail */}
        <aside className="pf-card p-4 space-y-3" aria-label="Selected animal">
          {!sel ? (
            <p className="text-sm text-gray-600">Tap an animal on the map or in the list below to follow it and see its numbers.</p>
          ) : (
            <>
              <div className="flex items-start gap-2.5">
                <span className="mt-1.5 w-3.5 h-3.5 rounded-full shrink-0" style={{ background: STATUS_COLOR[sel.status] }} />
                <div className="min-w-0">
                  <p className="font-bold text-gray-900 text-lg leading-tight truncate">{sel.display_name}
                    {sel.is_demo ? <span className="ml-2 text-[11px] font-semibold text-bark-500 bg-bark-50 rounded px-1.5 py-0.5 align-middle">DEMO</span> : null}
                    {sel.is_phone ? <span className="ml-2 text-[11px] font-semibold text-sky-700 bg-sky-50 rounded px-1.5 py-0.5 align-middle">TRACKER</span> : null}</p>
                  <p className={`text-sm font-semibold ${sel.status === 'outside' ? 'text-red-700' : sel.status === 'inside' ? 'text-green-800' : 'text-gray-700'}`}>
                    {STATUS_SHORT[sel.status]}{sel.paddock_name ? ` · ${sel.paddock_name}` : ''}
                  </p>
                </div>
              </div>
              <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
                <Stat label="Fence" value={fenceText(sel) || '—'} wide />
                <Stat label="Last move" value={sel.moved_m != null ? `${sel.moved_m.toFixed(1)} m` : '—'} />
                <Stat label="Speed" value={sel.speed_kmh != null ? `${sel.speed_kmh} km/h` : '—'} />
                <Stat label="Heading" value={sel.heading != null ? <span className="inline-flex items-center gap-1"><Navigation size={13} style={{ transform: `rotate(${sel.heading}deg)` }} />{compass(sel.heading)} ({sel.heading}°)</span> : '—'} />
                <Stat label="Position" value={sel.last_lat != null ? <span className="font-mono text-xs">{Number(sel.last_lat).toFixed(6)}, {Number(sel.last_lon).toFixed(6)}</span> : '—'} wide />
                <Stat label="Last update" value={sel.fix_ago || sel.seen_ago} wide />
                {!sel.is_demo && <Stat label="Battery" value={<BatteryGauge size="lg" pct={sel.battery_pct} volts={sel.battery_v} level={sel.battery_level} seenAgo={sel.seen_ago} />} wide />}
              </dl>
              <label className="flex items-center gap-2 text-sm font-semibold text-gray-800 cursor-pointer">
                <input type="checkbox" checked={follow} onChange={e => setFollow(e.target.checked)} className="accent-bark-500 w-4 h-4" />
                Keep {sel.display_name} on screen
              </label>
              <Controls c={sel} walking={walking} setWalking={setWalking} api={api} run={run} busy={busy} onSettings={onSettings} onConnect={onConnect} refresh={load} onPause={onPause} onPhone={onPhone} />
            </>
          )}
        </aside>
      </div>

      {/* Every animal, as a table (cards on a phone) */}
      <section className="pf-card overflow-hidden" aria-label="All collared animals">
        <div className="px-4 py-3 border-b border-gray-100 flex items-center gap-2">
          <Activity size={16} className="text-bark-500" />
          <h3 className="font-bold text-gray-900">All animals</h3>
          <span className="text-xs text-gray-500">· updates every few seconds</span>
        </div>
        {collars.length === 0 ? (
          <p className="p-5 text-sm text-gray-600">No collars yet. Add one, or try a demo collar, from <b>Paddocks & collars</b>.</p>
        ) : (
          <>
            <table className="w-full text-sm hidden md:table">
              <thead className="bg-gray-50 text-xs text-gray-500 uppercase tracking-wide">
                <tr>{['Animal', 'Status', 'Fence', 'Speed', 'Heading', 'Battery', 'Last update', 'Position'].map(h => <th key={h} className="text-left font-semibold px-4 py-2">{h}</th>)}</tr>
              </thead>
              <tbody>
                {collars.map((c, i) => (
                  <tr key={c.id} onClick={() => pick(c.id, true)}
                    className={`border-t border-gray-100 cursor-pointer hover:bg-cream ${c.id === selectedId ? 'bg-bark-50' : ''}`}>
                    <td className="px-4 py-2.5 font-semibold text-gray-900">
                      <span className="inline-block w-3 h-0.5 align-middle mr-2" style={{ background: trailColor(i) }} />{c.display_name}
                    </td>
                    <td className="px-4 py-2.5"><span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full" style={{ background: STATUS_COLOR[c.status] }} />{STATUS_SHORT[c.status]}</span>
                      {c.live_left_min ? <span className="ml-1.5 text-[11px] font-bold text-green-800 bg-green-50 rounded px-1.5">LIVE</span>
                        : c.live_requested ? <span className="ml-1.5 text-[11px] font-bold text-amber-800 bg-amber-50 rounded px-1.5">LIVE SOON</span> : null}</td>
                    <td className="px-4 py-2.5 tabular-nums">{fenceText(c) || '—'}</td>
                    <td className="px-4 py-2.5 tabular-nums">{c.speed_kmh != null ? `${c.speed_kmh} km/h` : '—'}</td>
                    <td className="px-4 py-2.5">{c.heading != null ? `${compass(c.heading)} ${c.heading}°` : '—'}</td>
                    <td className="px-4 py-2.5">{c.is_demo ? '—' : <BatteryGauge pct={c.battery_pct} volts={c.battery_v} level={c.battery_level} seenAgo={c.seen_ago} />}</td>
                    <td className="px-4 py-2.5 text-gray-600">{c.fix_ago || c.seen_ago}</td>
                    <td className="px-4 py-2.5 font-mono text-xs text-gray-600">{c.last_lat != null ? `${Number(c.last_lat).toFixed(6)}, ${Number(c.last_lon).toFixed(6)}` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <ul className="md:hidden divide-y divide-gray-100">
              {collars.map(c => (
                <li key={c.id}>
                  <button onClick={() => pick(c.id, true)} className={`w-full text-left px-4 py-3 ${c.id === selectedId ? 'bg-bark-50' : ''}`}>
                    <p className="font-semibold text-gray-900 flex items-center gap-2"><span className="w-2.5 h-2.5 rounded-full" style={{ background: STATUS_COLOR[c.status] }} />{c.display_name}
                      <span className="text-xs font-medium text-gray-500">· {c.fix_ago || c.seen_ago}</span></p>
                    <p className="text-xs text-gray-600 mt-0.5">{STATUS_SHORT[c.status]}{fenceText(c) ? ` · ${fenceText(c)}` : ''}</p>
                    {!c.is_demo && c.status !== 'waiting' && <p className="mt-1"><BatteryGauge pct={c.battery_pct} volts={c.battery_v} level={c.battery_level} /></p>}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}

function Stat({ label, value, wide }) {
  return (
    <div className={wide ? 'col-span-2' : ''}>
      <dt className="text-[11px] uppercase tracking-wide text-gray-500 font-semibold">{label}</dt>
      <dd className="text-gray-900 font-medium tabular-nums">{value}</dd>
    </div>
  );
}

// What the audience needs to read over a full-screen map: who is outside (big,
// red), and each animal's state; tap a name to follow it.
function FullScreenStatus({ collars, sel, onPick }) {
  const out = collars.filter(c => c.status === 'outside');
  const shown = [...collars].sort((a, b) => (b.id === sel?.id) - (a.id === sel?.id) || (b.status === 'outside') - (a.status === 'outside'))
    .filter(c => c.last_lat != null).slice(0, 5);
  return (
    <>
      {out.length > 0 && (
        <div className="absolute left-1/2 -translate-x-1/2 top-3 z-[500] bg-red-600 text-white rounded-xl shadow-lg px-4 py-2.5 font-bold text-base sm:text-lg max-w-[60vw] text-center" role="alert" data-testid="fs-outside">
          🚨 {out.length === 1 ? `${out[0].display_name} is outside ${out[0].paddock_name || 'the paddock'}` : `${out.length} animals are outside their paddock`}
        </div>
      )}
      <div className="absolute right-3 bottom-10 z-[500] flex flex-col gap-1.5 items-end max-w-[70vw]">
        {shown.map(c => (
          <button key={c.id} onClick={() => onPick(c.id)}
            className={`bg-white/95 rounded-xl shadow px-3 py-2 text-left flex items-center gap-2 ${c.id === sel?.id ? 'ring-2 ring-bark-500' : ''}`}>
            <span className="w-3 h-3 rounded-full shrink-0" style={{ background: STATUS_COLOR[c.status] }} />
            <span className="text-sm font-bold text-gray-900 truncate">{c.display_name}</span>
            <span className={`text-xs font-semibold ${c.status === 'outside' ? 'text-red-700' : c.status === 'inside' ? 'text-green-800' : 'text-gray-600'}`}>
              {STATUS_SHORT[c.status]}{fenceText(c) ? ` · ${fenceText(c)}` : ''}</span>
          </button>
        ))}
      </div>
    </>
  );
}

function Controls({ c, walking, setWalking, api, run, busy, onSettings, onConnect, refresh, onPause, onPhone }) {
  // walking = { id: collar being auto-walked or null, pace: metres per step }
  const isWalking = walking.id === c.id;
  const { pace } = walking;
  if (c.is_phone) {
    return (
      <div className="space-y-2 pt-3 border-t border-gray-100">
        <p className="text-sm text-gray-700">This is a PFUMA tracker. On the device you carry, open it and press
          <b> Start PFUMA tracker</b>. Its position shows here every few seconds, with the same paddock warnings.</p>
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" icon={Radio} onClick={() => onPhone && onPhone(c)} data-testid="live-track-phone">Start PFUMA tracker</Button>
          <Button size="sm" variant="ghost" icon={Settings2} onClick={() => onSettings(c)}>Settings</Button>
        </div>
      </div>
    );
  }
  if (c.is_demo) {
    return (
      <div className="space-y-2.5 pt-1 border-t border-gray-100">
        <p className="text-xs font-semibold text-gray-700 pt-2">Demo walk: each step moves</p>
        <div className="flex gap-1.5" role="radiogroup" aria-label="Step size">
          {PACES.map(p => (
            <button key={p.m} role="radio" aria-checked={pace === p.m} title={p.hint}
              onClick={() => setWalking(w => ({ ...w, pace: p.m }))}
              className={`flex-1 rounded-lg border px-2 py-1.5 text-sm font-semibold ${pace === p.m ? 'border-bark-500 bg-bark-50 text-bark-700' : 'border-gray-200 text-gray-700'}`}>{p.label}</button>
          ))}
        </div>
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" variant={isWalking ? 'primary' : 'secondary'} icon={isWalking ? Pause : Play} disabled={!c.paddock_id}
            onClick={() => setWalking(w => ({ ...w, id: w.id === c.id ? null : c.id }))}>{isWalking ? 'Stop walking' : 'Walk'}</Button>
          <Button size="sm" variant="ghost" icon={Footprints} disabled={busy || !c.paddock_id || isWalking}
            onClick={() => run(async () => { await api('POST', `/collars/${c.id}/demo-step`, { pace_m: pace }); refresh(); })}>One step</Button>
          <Button size="sm" variant="ghost" icon={Settings2} onClick={() => onSettings(c)}>Settings</Button>
        </div>
        {!c.paddock_id && <p className="text-xs text-gray-600">Put this demo collar in a paddock (Settings) to walk it.</p>}
      </div>
    );
  }
  const every = c.every_min ? `every ${c.every_min} minutes` : (c.preset_label || '').toLowerCase();
  if (c.status === 'waiting') {
    return (
      <div className="space-y-2 pt-3 border-t border-gray-100">
        <p className="text-sm text-gray-700">PFUMA hasn't heard from this collar yet. Connect it once with the magnet and PFUMA's Bluetooth setup;
          after that it reports by itself.</p>
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" icon={Radio} onClick={() => onConnect(c)}>Connect it</Button>
          <Button size="sm" variant="ghost" icon={Settings2} onClick={() => onSettings(c)}>Settings</Button>
        </div>
      </div>
    );
  }
  const toggle = (pause) => onPause && onPause(c, pause).then?.(() => refresh());
  if (c.paused) {
    return (
      <div className="space-y-2 pt-3 border-t border-gray-100">
        <PowerNote c={c} />
        <div className="flex flex-wrap gap-1.5">
          <PauseButton c={c} busy={busy} onToggle={toggle} />
          <Button size="sm" variant="ghost" icon={Settings2} onClick={() => onSettings(c)}>Settings</Button>
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-2 pt-3 border-t border-gray-100">
      <PowerNote c={c} />
      {c.live_left_min ? (
        <p className="text-sm text-green-800"><b className="flex items-center gap-1.5"><Radio size={14} />Live tracking: {c.live_left_min} min left</b>
          A position every minute. Afterwards the collar goes back to {every} by itself, even if it has no signal then.
          (If it's still out of signal the next day, it repeats this 30-minute window at the same time each day until it reconnects
          and PFUMA switches it off.)</p>
      ) : c.live_requested ? (
        <p className="text-sm text-amber-800"><b>Live tracking asked for.</b> It starts the next time the collar checks in
          (it sends {every}), then runs for 30 minutes. To start it now, hold the magnet by the power symbol for 2 seconds.</p>
      ) : (
        <p className="text-xs text-gray-600">This collar sends {every}. Live tracking sends every minute for 30 minutes, then goes back by itself.</p>
      )}
      <div className="flex flex-wrap gap-1.5">
        {(c.live_left_min || c.live_requested) ? (
          <Button size="sm" variant="secondary" icon={Pause} disabled={busy}
            onClick={() => run(async () => { await api('POST', `/collars/${c.id}/live`, { minutes: 0 }); refresh(); }, 'Live tracking stopped')}>Stop live tracking</Button>
        ) : (
          <Button size="sm" icon={Radio} disabled={busy}
            onClick={() => run(async () => { await api('POST', `/collars/${c.id}/live`, { minutes: 30 }); refresh(); }, 'Live tracking requested. It starts when the collar next checks in.')}>Track live (30 min)</Button>
        )}
        <Button size="sm" variant="ghost" icon={Crosshair} disabled={busy}
          onClick={() => run(() => api('POST', `/collars/${c.id}/locate`), 'Asked the collar where it is.')}>Find it now</Button>
        <PauseButton c={c} busy={busy} onToggle={toggle} />
        <Button size="sm" variant="ghost" icon={Settings2} onClick={() => onSettings(c)}>Settings</Button>
        <Button size="sm" variant="ghost" icon={Radio} onClick={() => onConnect(c)}>New SIM? Reconnect</Button>
      </div>
      {c.settings_waiting > 0 && <p className="text-xs text-gray-500">{c.settings_waiting} change{c.settings_waiting === 1 ? '' : 's'} waiting for the collar to check in</p>}
    </div>
  );
}
