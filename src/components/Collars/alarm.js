// Alarm beep for "an animal is outside its paddock". Made with the Web Audio
// API, so there is no sound file to load. Browsers only allow sound after the
// person has tapped or clicked the page once, so the first tap anywhere unlocks it.
import { useEffect, useRef, useState } from 'react';

let ctx = null;
const audio = () => {
  if (!ctx) {
    const AC = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
    if (!AC) return null;
    ctx = new AC();
  }
  if (ctx.state === 'suspended') ctx.resume().catch(() => {});
  return ctx;
};

if (typeof window !== 'undefined') {
  const unlock = () => { audio(); };
  window.addEventListener('pointerdown', unlock, { capture: true });
  window.addEventListener('keydown', unlock, { capture: true });
}

const KEY = 'pfuma_alarm_sound';
export const soundOn = () => { try { return localStorage.getItem(KEY) !== 'off'; } catch { return true; } };

// Three loud, short two-tone beeps (about 1.2 s), plus a buzz on phones.
export function beep() {
  try { navigator.vibrate?.([300, 150, 300, 150, 300]); } catch { /* no vibration */ }
  const a = audio();
  if (!a || a.state !== 'running') return false;
  const t0 = a.currentTime + 0.02;
  for (let i = 0; i < 3; i++) {
    const t = t0 + i * 0.4;
    const osc = a.createOscillator(), gain = a.createGain();
    osc.type = 'square';
    osc.frequency.setValueAtTime(1046, t);
    osc.frequency.setValueAtTime(784, t + 0.13);
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(0.35, t + 0.01);
    gain.gain.setValueAtTime(0.35, t + 0.25);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.28);
    osc.connect(gain).connect(a.destination);
    osc.start(t); osc.stop(t + 0.3);
  }
  return true;
}

// Beeps as soon as something new goes outside, then again every `repeatS`
// seconds while anything is still outside. `outKey` is a string naming who is
// outside ('' when nobody is). Returns [sound on?, toggle].
export function useOutsideAlarm(outKey, repeatS = 8) {
  const [on, setOn] = useState(soundOn);
  const prev = useRef('');
  useEffect(() => {
    const before = new Set(prev.current.split(',').filter(Boolean));
    const now = outKey.split(',').filter(Boolean);
    prev.current = outKey;
    if (!on || !now.length) return undefined;
    if (now.some(k => !before.has(k))) beep();
    const t = setInterval(beep, repeatS * 1000);
    return () => clearInterval(t);
  }, [outKey, on, repeatS]);
  const toggle = () => {
    const next = !on;
    try { localStorage.setItem(KEY, next ? 'on' : 'off'); } catch { /* private mode */ }
    if (next) { audio(); beep(); }   // a test beep, so you know it works
    setOn(next);
  };
  return [on, toggle];
}
