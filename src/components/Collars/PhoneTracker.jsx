// "Use this phone as a tracker": while the GA5067 collar can't reach a mobile
// network, a phone carried around the paddock stands in for it. The phone sends
// its own GPS fixes to /collars/<id>/phone-fix; the server turns each one into
// the same message a collar sends, so the live map, fence check and alerts on
// the farmer's dashboard behave exactly as they would for a collar.
import React, { useEffect, useRef, useState } from 'react';
import { Smartphone, Play, Square, X } from 'lucide-react';
import { Button } from '../ui';

const MIN_GAP_MS = 3000;     // at most one fix every 3 s
const STILL_SEND_MS = 15000; // still send every 15 s when standing still, so it stays "live"
const MIN_MOVE_M = 2;

const metres = (a, b) => {
  const k = Math.cos(a.lat * Math.PI / 180);
  return Math.hypot((b.lon - a.lon) * 111320 * k, (b.lat - a.lat) * 110540);
};

const ZONE_TEXT = { in: 'Inside the paddock', edge: 'At the fence line', out: 'OUTSIDE the paddock' };

export default function PhoneTracker({ collar, api, onClose }) {
  const [on, setOn] = useState(false);
  const [fix, setFix] = useState(null);        // last GPS reading from the phone
  const [reply, setReply] = useState(null);    // last answer from PFUMA
  const [sent, setSent] = useState(0);
  const [err, setErr] = useState('');
  const [awake, setAwake] = useState(false);
  const watch = useRef(null);
  const lock = useRef(null);
  const last = useRef({ t: 0, pos: null });
  const sending = useRef(false);
  const battery = useRef(null);

  const supported = typeof navigator !== 'undefined' && 'geolocation' in navigator;

  useEffect(() => {
    navigator.getBattery?.().then(b => { battery.current = b; }).catch(() => {});
  }, []);

  const keepAwake = async () => {
    try {
      if ('wakeLock' in navigator) {
        lock.current = await navigator.wakeLock.request('screen');
        setAwake(true);
        lock.current.addEventListener('release', () => setAwake(false));
      }
    } catch { setAwake(false); }
  };

  // The screen lock is dropped when the page is hidden: take it again on return.
  useEffect(() => {
    const again = () => { if (on && document.visibilityState === 'visible') keepAwake(); };
    document.addEventListener('visibilitychange', again);
    return () => document.removeEventListener('visibilitychange', again);
  }, [on]);

  const send = async (p) => {
    const now = Date.now();
    const pos = { lat: p.coords.latitude, lon: p.coords.longitude };
    const gap = now - last.current.t;
    const moved = last.current.pos ? metres(last.current.pos, pos) : Infinity;
    if (sending.current || gap < MIN_GAP_MS || (moved < MIN_MOVE_M && gap < STILL_SEND_MS)) return;
    sending.current = true;
    last.current = { t: now, pos };
    try {
      const r = await api('POST', `/collars/${collar.id}/phone-fix`, {
        lat: pos.lat, lon: pos.lon, accuracy_m: p.coords.accuracy,
        speed_mps: p.coords.speed, heading: p.coords.heading,
        battery_pct: battery.current ? Math.round(battery.current.level * 100) : null,
      });
      setReply(r); setErr('');
      if (r.used) setSent(n => n + 1);
    } catch (e) { setErr(e.message); }
    finally { sending.current = false; }
  };

  const start = () => {
    if (!supported) { setErr('This browser cannot read the phone\'s location.'); return; }
    setErr('');
    watch.current = navigator.geolocation.watchPosition(
      (p) => { setFix({ lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy, at: new Date() }); send(p); },
      (e) => setErr(e.code === 1
        ? 'Location is blocked. Allow location for this site in Chrome (the lock icon by the address), then press Start again.'
        : 'Can\'t get a GPS fix yet. Go outside, away from roofs, and wait a moment.'),
      { enableHighAccuracy: true, maximumAge: 0, timeout: 20000 },
    );
    keepAwake();
    setOn(true);
  };

  const stop = () => {
    if (watch.current != null) navigator.geolocation.clearWatch(watch.current);
    watch.current = null;
    lock.current?.release?.().catch(() => {});
    lock.current = null;
    setOn(false);
  };

  useEffect(() => () => stop(), []); // eslint-disable-line react-hooks/exhaustive-deps

  // 'edge': past the fence line but not yet confirmed out (the collar rules wait for a few readings).
  const zone = !reply?.used ? null
    : reply.zone !== 'out' && reply.dist_m != null && reply.dist_m < 0 ? 'edge' : reply.zone;
  const outside = zone === 'out';

  return (
    <div className="fixed inset-0 z-[1200] bg-black/50 flex items-end sm:items-center justify-center p-0 sm:p-4" role="dialog" aria-modal="true" aria-label="Phone tracker">
      <div className="bg-white w-full sm:max-w-md rounded-t-2xl sm:rounded-2xl p-5 max-h-[95vh] overflow-y-auto" data-testid="phone-tracker">
        <div className="flex items-center justify-between mb-3">
          <p className="font-bold text-gray-900 flex items-center gap-2"><Smartphone size={18} /> {collar.display_name}: track with this phone</p>
          <button onClick={() => { stop(); onClose(); }} aria-label="Close" className="p-1 text-gray-500"><X size={20} /></button>
        </div>

        {!on && (
          <p className="text-sm text-gray-700 mb-4">
            Carry this phone the way the collar would be carried. PFUMA reads its GPS every few seconds and shows it on the
            Live map, with the same paddock warnings as a collar. Keep this page open and the screen on.
          </p>
        )}

        <div className={`rounded-xl p-4 mb-4 text-center ${outside ? 'bg-red-50 border border-red-300' : zone === 'in' ? 'bg-green-50 border border-green-200' : 'bg-cream'}`}>
          <p className={`text-xl font-bold ${outside ? 'text-red-700' : zone === 'in' ? 'text-green-800' : 'text-gray-700'}`} data-testid="phone-zone">
            {!on ? 'Not tracking' : zone ? ZONE_TEXT[zone] || 'Tracking' : reply && !reply.paddock ? 'Tracking (no paddock chosen)' : 'Tracking…'}
          </p>
          {reply?.used && reply.dist_m != null && (
            <p className="text-sm text-gray-600 mt-1">
              {reply.dist_m >= 0 ? `${Math.round(reply.dist_m)} m inside the fence` : `${Math.abs(Math.round(reply.dist_m))} m past the fence`}
            </p>
          )}
          {reply && !reply.used && <p className="text-sm text-amber-800 mt-1">{reply.reason}</p>}
        </div>

        <dl className="grid grid-cols-2 gap-2 text-sm mb-4">
          <div className="bg-gray-50 rounded-lg p-2"><dt className="text-xs text-gray-500">GPS accuracy</dt>
            <dd className="font-semibold" data-testid="phone-acc">{fix ? `± ${Math.round(fix.acc)} m` : '—'}</dd></div>
          <div className="bg-gray-50 rounded-lg p-2"><dt className="text-xs text-gray-500">Positions sent</dt>
            <dd className="font-semibold" data-testid="phone-sent">{sent}</dd></div>
          <div className="bg-gray-50 rounded-lg p-2"><dt className="text-xs text-gray-500">Last reading</dt>
            <dd className="font-semibold">{fix ? fix.at.toLocaleTimeString() : '—'}</dd></div>
          <div className="bg-gray-50 rounded-lg p-2"><dt className="text-xs text-gray-500">Screen kept on</dt>
            <dd className="font-semibold">{on ? (awake ? 'Yes' : 'No: keep it on yourself') : '—'}</dd></div>
        </dl>

        {err && <p className="text-sm text-red-700 bg-red-50 rounded-lg px-3 py-2 mb-3" role="alert">{err}</p>}
        {!collar.paddock_id && <p className="text-sm text-amber-800 bg-amber-50 rounded-lg px-3 py-2 mb-3">Choose a paddock for this tracker in Settings, or there's no fence to check against.</p>}

        {on
          ? <Button className="w-full" variant="secondary" icon={Square} onClick={stop}>Stop tracking</Button>
          : <Button className="w-full" icon={Play} onClick={start} disabled={!supported}>Start tracking</Button>}
      </div>
    </div>
  );
}
