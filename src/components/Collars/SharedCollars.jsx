// Vet → Shared collars. Only farmers who turned on "Share my collars with vets
// in my province" appear here (Collars → Smart alerts). Read-only.
import React, { useEffect, useMemo, useState } from 'react';
import { Phone, Activity, AlertTriangle } from 'lucide-react';
import { API } from '../../config';
import CollarMap from './CollarMap';
import { BatteryGauge } from './Power';

const STATUS = {
  inside: 'Inside its paddock', edge: 'Near the fence', outside: 'Outside its paddock', quiet: 'No update',
  waiting: 'Not connected yet', no_paddock: 'No paddock', paused: 'Tracking paused',
};
const ALARM = { removed: 'Collar taken off', sos: 'SOS pressed', low_battery: 'Battery low', powered_off: 'Switched off' };

export default function SharedCollars({ currentUser }) {
  const headers = useMemo(() => ({ Authorization: `Bearer ${currentUser.token}` }), [currentUser.token]);
  const [farms, setFarms] = useState(null);
  const [error, setError] = useState('');
  const [sel, setSel] = useState(null);

  useEffect(() => {
    const load = async () => {
      const r = await fetch(`${API}/vet/shared-collars`, { headers });
      const d = await r.json().catch(() => []);
      if (r.ok) { setFarms(d); setError(''); } else { setFarms([]); setError(d.error || 'Could not load shared collars'); }
    };
    load(); const t = setInterval(load, 30000); return () => clearInterval(t);
  }, [headers]);

  const farm = farms?.find(f => f.farmer.id === sel) || farms?.[0];
  const collars = farm?.collars || [];
  const attention = (c) => c.not_moving_since || c.status === 'outside' || (c.alarms || []).some(a => ALARM[a]) || c.battery_level === 'critical';

  return (
    <div className="p-4 sm:p-8 max-w-7xl mx-auto space-y-5">
      <div>
        <p className="text-xs font-bold uppercase tracking-widest text-bark-500">Clinical tools</p>
        <h1 className="text-3xl font-bold text-gray-900">Shared collars</h1>
        <p className="text-sm text-gray-600 mt-1">Farmers in your province who chose to share their GPS collars with vets. You also get their
          &quot;hasn&apos;t moved&quot; warnings. Read-only: contact the farmer before visiting.</p>
      </div>
      {error && <p className="text-sm text-red-700">{error}</p>}
      {farms === null ? <p className="text-sm text-gray-500">Loading…</p> : farms.length === 0 ? (
        <p className="text-sm text-gray-500 bg-white rounded-xl border border-gray-200 p-5" data-testid="shared-empty">No farmer in your province shares their collars yet.</p>
      ) : (
        <div className="grid lg:grid-cols-[300px_1fr] gap-5">
          <div className="space-y-2">
            {farms.map(f => {
              const n = f.collars.filter(attention).length;
              return (
                <button key={f.farmer.id} onClick={() => setSel(f.farmer.id)} data-testid="shared-farm"
                  className={`w-full text-left rounded-xl border-2 p-3.5 bg-white ${farm?.farmer.id === f.farmer.id ? 'border-bark-500' : 'border-gray-200 hover:border-bark-300'}`}>
                  <p className="font-bold text-gray-900">{f.farmer.org_name || f.farmer.full_name}</p>
                  <p className="text-xs text-gray-600">{f.farmer.full_name} · {f.farmer.district || f.farmer.province}</p>
                  <p className="text-xs mt-1">{f.collars.length} collar{f.collars.length === 1 ? '' : 's'}
                    {n > 0 && <span className="font-semibold text-amber-800"> · {n} need{n === 1 ? 's' : ''} attention</span>}</p>
                </button>
              );
            })}
          </div>
          {farm && (
            <div className="space-y-4">
              <div className="bg-white rounded-2xl border border-gray-200 p-4 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="font-bold text-gray-900">{farm.farmer.org_name || farm.farmer.full_name}</p>
                  <p className="text-xs text-gray-600">{[farm.farmer.district, farm.farmer.province].filter(Boolean).join(', ')}</p>
                </div>
                <a href={`tel:${farm.farmer.phone}`} className="inline-flex items-center gap-1.5 text-sm font-semibold text-bark-600"><Phone size={14} />{farm.farmer.full_name}, {farm.farmer.phone}</a>
              </div>
              <CollarMap className="h-[380px] rounded-2xl overflow-hidden" collars={collars} fitKey={farm.farmer.id} />
              <div className="grid sm:grid-cols-2 gap-3">
                {collars.map(c => (
                  <div key={c.id} className={`bg-white rounded-xl border p-3.5 ${attention(c) ? 'border-amber-300' : 'border-gray-200'}`} data-testid="shared-collar">
                    <p className="font-bold text-gray-900">{c.animal_name || c.display_name || 'Collar not on an animal yet'}
                      <span className="text-xs font-normal text-gray-500"> {c.animal_species}{c.animal_tag ? ` · ${c.animal_tag}` : ''}</span></p>
                    <p className="text-xs text-gray-600">{STATUS[c.status] || c.status} · last heard {c.seen_ago}{c.paddock_name ? ` · ${c.paddock_name}` : ''}</p>
                    <div className="mt-1.5"><BatteryGauge pct={c.battery_pct} volts={c.battery_v} level={c.battery_level} /></div>
                    {c.not_moving_since && <p className="text-xs font-semibold text-amber-900 mt-1.5 flex items-center gap-1"><Activity size={12} />Hasn&apos;t moved since {c.not_moving_since}</p>}
                    {(c.alarms || []).filter(a => ALARM[a]).map(a => (
                      <p key={a} className="text-xs font-semibold text-red-800 mt-1 flex items-center gap-1"><AlertTriangle size={12} />{ALARM[a]}</p>))}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
