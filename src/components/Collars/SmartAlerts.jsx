// The farmer's smart alerts. For now one, on trial and off by default:
// "an animal hasn't moved for N hours in the daytime", from the collar's step
// count (see backend/activity.py). Trial because the step count still has to be
// confirmed on a real collar (HANDOFF.md, "Codex response: smart alerts").
import React, { useEffect, useState } from 'react';
import { Activity } from 'lucide-react';
import { Button } from '../ui';

const sel = 'border border-gray-300 rounded-lg px-2 py-1.5 text-sm bg-white';

export default function SmartAlerts({ api, run, busy }) {
  const [cfg, setCfg] = useState(null);
  const [saved, setSaved] = useState(null);

  useEffect(() => {
    api('GET', '/collars/alert-settings').then(c => { setCfg(c); setSaved(c); }).catch(() => {});
  }, [api]);

  if (!cfg) return null;
  const changed = ['still_enabled', 'still_hours', 'day_start', 'day_end', 'share_with_vets'].some(k => cfg[k] !== saved[k]);
  const save = () => run(async () => {
    const c = await api('PUT', '/collars/alert-settings', {
      still_enabled: cfg.still_enabled, still_hours: cfg.still_hours, day_start: cfg.day_start, day_end: cfg.day_end,
      share_with_vets: cfg.share_with_vets,
    });
    setCfg(c); setSaved(c);
  }, 'Saved');

  return (
    <div className="pf-card p-4" data-testid="smart-alerts">
      <p className="text-sm font-bold text-gray-900 flex items-center gap-2">
        <Activity size={15} />Smart alerts
        <span className="text-[10px] font-bold uppercase tracking-wide text-amber-800 bg-amber-100 rounded px-1.5 py-0.5">Trial</span>
      </p>
      <label className="flex items-start gap-2.5 mt-3 cursor-pointer">
        <input type="checkbox" className="accent-bark-500 mt-1" checked={cfg.still_enabled}
          onChange={e => setCfg({ ...cfg, still_enabled: e.target.checked })} aria-label="Warn me when an animal hasn't moved" />
        <span className="text-sm text-gray-800">
          <b>Warn me when an animal hasn&apos;t moved</b>
          <span className="block text-xs text-gray-500 mt-0.5">
            If a collar counts fewer than {cfg.steps_max} steps and the animal stays in one place, during the day only.
            It may be sick, hurt, stuck or calving, or just resting: you decide whether to go and look.
          </span>
        </span>
      </label>
      {cfg.still_enabled && (
        <div className="mt-3 pl-6 space-y-2 text-sm text-gray-800">
          <label className="flex items-center gap-2 flex-wrap">For
            <select className={sel} value={cfg.still_hours} onChange={e => setCfg({ ...cfg, still_hours: +e.target.value })} aria-label="Hours without moving">
              {cfg.hours_choices.map(h => <option key={h} value={h}>{h} hours</option>)}
            </select>
          </label>
          <div className="flex items-center gap-2 flex-wrap">Only between
            <input type="time" className={sel} value={cfg.day_start} onChange={e => setCfg({ ...cfg, day_start: e.target.value })} aria-label="Day starts" />
            and
            <input type="time" className={sel} value={cfg.day_end} onChange={e => setCfg({ ...cfg, day_end: e.target.value })} aria-label="Day ends" />
          </div>
          <p className="text-xs text-gray-500">Set the start to when your animals go out to graze, so the time in the kraal doesn&apos;t count.
            With {cfg.still_hours} hours, the first warning can come at the earliest {cfg.still_hours} hours after the start.</p>
        </div>
      )}
      <p className="text-xs text-gray-500 mt-3">Trial: it only warns once the collar has sent steady reports for the whole time. You get one warning per still spell.</p>
      <label className="flex items-start gap-2.5 mt-4 pt-3 border-t border-gray-100 cursor-pointer">
        <input type="checkbox" className="accent-bark-500 mt-1" checked={!!cfg.share_with_vets}
          onChange={e => setCfg({ ...cfg, share_with_vets: e.target.checked })} aria-label="Share my collars with vets in my province" />
        <span className="text-sm text-gray-800">
          <b>Share my collars with vets in my province</b>
          <span className="block text-xs text-gray-500 mt-0.5">Verified vets for your province can see where your collared animals are,
            their battery and status, and get your &quot;hasn&apos;t moved&quot; warnings too. Turn it off any time.</span>
        </span>
      </label>
      {changed && <Button size="sm" className="mt-3" onClick={save} loading={busy}>Save</Button>}
    </div>
  );
}
