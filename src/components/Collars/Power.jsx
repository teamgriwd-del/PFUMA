// Battery gauge and Pause / Resume, shared by the farmer's collar card, the
// live map panel, the herd list and the admin's collar list.
//
// The GA5067 reports its battery (volts and percent) in every message, so the
// gauge is as fresh as the collar's last report. It can't be switched off
// remotely: only its magnet does that. "Pause" makes it report twice a day,
// which saves the battery almost as well and keeps it reachable for "Resume".
import React from 'react';
import { PauseCircle, PlayCircle, PowerOff, Loader2 } from 'lucide-react';
import { Button } from '../ui';

const LEVEL = {
  good:     { bar: 'bg-green-600', text: 'text-green-800', ring: 'border-green-700' },
  low:      { bar: 'bg-amber-500', text: 'text-amber-800', ring: 'border-amber-600' },
  critical: { bar: 'bg-red-600',   text: 'text-red-700',   ring: 'border-red-700' },
};

const fmtV = (v) => (v == null ? null : `${Number(v).toFixed(2)} V`);

/** A battery drawn as a battery: fill = percent, colour = level. */
export function BatteryIcon({ pct, level, className = '' }) {
  const l = LEVEL[level] || { bar: 'bg-gray-300', ring: 'border-gray-400' };
  const fill = pct == null ? 0 : Math.max(4, Math.min(100, pct));
  return (
    <span className={`inline-flex items-center shrink-0 ${className}`} aria-hidden="true">
      <span className={`relative w-7 h-3.5 rounded-[3px] border-2 ${l.ring} p-[1px] bg-white`}>
        <span className={`block h-full rounded-[1px] ${l.bar}`} style={{ width: `${fill}%` }} />
      </span>
      <span className={`w-[3px] h-1.5 rounded-r-sm ${l.bar} opacity-70`} />
    </span>
  );
}

/**
 * size 'sm': one line (icon, %, volts). size 'lg': bigger, with when it was
 * reported and what to do when it's low.
 */
export function BatteryGauge({ pct, volts, level, seenAgo, size = 'sm', who = 'farmer' }) {
  if (pct == null && volts == null) {
    return <span className="text-xs text-gray-500" data-testid="battery">Battery: not reported yet</span>;
  }
  const l = LEVEL[level] || LEVEL.good;
  const label = `${pct != null ? `${pct}%` : ''}${pct != null && volts != null ? ' · ' : ''}${fmtV(volts) || ''}`;
  if (size === 'sm') {
    return (
      <span className={`inline-flex items-center gap-1.5 text-xs tabular-nums whitespace-nowrap ${level !== 'good' ? `${l.text} font-semibold` : 'text-gray-700'}`}
        data-testid="battery" title={`Battery ${label}${seenAgo ? `, reported ${seenAgo}` : ''}`}>
        <BatteryIcon pct={pct} level={level} />{label}
      </span>
    );
  }
  return (
    <div className="space-y-1" data-testid="battery">
      <div className="flex items-center gap-2">
        <BatteryIcon pct={pct} level={level} className="scale-125 origin-left mr-1.5" />
        <span className={`text-lg font-bold tabular-nums ${l.text}`}>{pct != null ? `${pct}%` : fmtV(volts)}</span>
        {pct != null && volts != null && <span className="text-sm text-gray-600 tabular-nums">{fmtV(volts)}</span>}
      </div>
      {seenAgo && <p className="text-xs text-gray-500">Reported {seenAgo}. It updates every time the collar sends.</p>}
      {level === 'critical' && (
        <p className="text-xs font-semibold text-red-700">Battery almost empty: the collar may stop sending any time.
          {who === 'admin' ? ' Fit a new 3.6 V lithium D-cell (ER34615).' : ' Replace the battery now (ask GRIWD if you need one).'}</p>
      )}
      {level === 'low' && (
        <p className="text-xs font-semibold text-amber-800">Battery low. Plan to replace it soon{who === 'admin' ? ' (3.6 V lithium D-cell, ER34615)' : ''}.</p>
      )}
    </div>
  );
}

const hours = (min) => (min >= 120 ? `about ${Math.round(min / 60)} hours` : `about ${min} minutes`);

/** What the collar is doing about power right now, in one sentence. */
export function powerNote(c) {
  if (c.switched_off) return { tone: 'red', text: 'Switched off with the magnet. To switch it back on, hold the magnet on the power symbol for 10–15 seconds.' };
  if (c.pause_pending) return { tone: 'amber', text: `Pausing… It takes effect when the collar next checks in${c.next_checkin_min != null ? ` (in ${hours(c.next_checkin_min)})` : ''}.` };
  if (c.resume_pending) return { tone: 'amber', text: `Resuming… It takes effect when the collar next checks in${c.next_checkin_min != null ? ` (in ${hours(c.next_checkin_min)})` : ''}. To resume now, hold the magnet on the power symbol for 1–5 seconds.` };
  if (c.paused) return { tone: 'gray', text: 'Paused: no tracking or fence warnings. It checks in every 12 hours, so you can resume it any time.' };
  return null;
}

const TONE = {
  red: 'bg-red-50 border-red-200 text-red-900',
  amber: 'bg-amber-50 border-amber-200 text-amber-900',
  gray: 'bg-gray-50 border-gray-200 text-gray-800',
};

/** The note above, styled. */
export function PowerNote({ c }) {
  const n = powerNote(c);
  if (!n) return null;
  return (
    <p className={`text-xs rounded-lg border px-3 py-2 flex items-start gap-1.5 ${TONE[n.tone]}`} data-testid="power-note">
      {n.tone === 'red' ? <PowerOff size={13} className="shrink-0 mt-0.5" />
        : n.tone === 'amber' ? <Loader2 size={13} className="shrink-0 mt-0.5 animate-spin" />
        : <PauseCircle size={13} className="shrink-0 mt-0.5" />}
      <span>{n.text}</span>
    </p>
  );
}

export const PAUSE_CONFIRM = 'Pause tracking on this collar?\n\nIt will stop sending its position and you won\'t get fence warnings. '
  + 'It still checks in every 12 hours so you can resume it from here, and its battery lasts much longer.\n\n'
  + 'It pauses the next time the collar checks in.';

/** Pause / Resume button. onToggle(pause: boolean) does the request. */
export function PauseButton({ c, busy, onToggle, size = 'sm' }) {
  if (c.status === 'waiting') return null;
  return c.paused ? (
    <Button size={size} variant="secondary" icon={PlayCircle} disabled={busy} onClick={() => onToggle(false)}>Resume tracking</Button>
  ) : (
    <Button size={size} variant="ghost" icon={PauseCircle} disabled={busy}
      onClick={() => { if (window.confirm(PAUSE_CONFIRM)) onToggle(true); }}>Pause tracking</Button>
  );
}
