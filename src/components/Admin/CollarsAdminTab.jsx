// Admin → Operations → Collars. GRIWD's side of the GA5067 setup:
//   1. Register a collar by the serial on its label.
//   2. Send the setup lines over Bluetooth from PFUMA itself (once), so the
//      collar reports to PFUMA over LTE by itself; the sheet shows live
//      whether its first message has arrived.
//   3. Print the QR sticker; the farmer scans it to link the collar.
// Plus "What the collar sent": raw requests, to check a real collar's format.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus, FileSearch, Bluetooth } from 'lucide-react';
import SetupGuide from '../Collars/SetupGuide';
import BleConsole from '../Collars/BleConsole';
import { BatteryGauge, powerNote, PAUSE_CONFIRM } from '../Collars/Power';
import { Tips } from '../ui';
import { API } from '../../config';
import { Badge, ActionButton, TableFrame, Th, Td, MobileRow, fmtDateTime } from './adminTable';

const RawLog = ({ collar, headers, onClose }) => {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    fetch(`${API}/admin/collar-uplinks?collar_id=${collar ? collar.id : 'unknown'}`, { headers }).then(r => r.json()).then(setRows).catch(() => setRows([]));
  }, [collar, headers]);
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4" onMouseDown={onClose}>
      <div className="bg-white rounded-2xl max-w-4xl w-full max-h-[92vh] overflow-y-auto p-6" onMouseDown={e => e.stopPropagation()} role="dialog" aria-label="Raw collar messages">
        <h3 className="text-lg font-bold text-gray-900">What {collar ? collar.serial : 'unknown collars'} sent</h3>
        <Tips className="mt-1">Exactly as received, newest first. Use this to check a real collar's message format against the PDF.</Tips>
        {!rows ? <p className="mt-4 text-sm text-gray-500">Loading…</p> : rows.length === 0 ? <p className="mt-4 text-sm text-gray-500">Nothing received yet.</p> : (
          <div className="mt-4 space-y-3">
            {rows.map(r => (
              <div key={r.id} className="border border-gray-200 rounded-xl p-3 text-xs">
                <div className="flex flex-wrap gap-2 items-center">
                  <Badge tone={r.direction === 'up' ? 'bark' : 'gray'}>{r.direction === 'up' ? 'Collar → PFUMA' : 'Collar asked for settings'}</Badge>
                  <span className="text-gray-600">{fmtDateTime(r.received_at)} · {r.method} · {r.remote_ip}</span>
                  <span className={r.result.startsWith('ok') || r.result.startsWith('sent') ? 'text-green-700 font-semibold' : 'text-amber-700 font-semibold'}>{r.result}</span>
                </div>
                <pre className="mt-2 bg-gray-50 rounded-lg p-2 overflow-x-auto break-all whitespace-pre-wrap">{r.body_hex || '(empty body)'}</pre>
                <details className="mt-1"><summary className="cursor-pointer text-gray-500">Headers</summary>
                  <pre className="mt-1 bg-gray-50 rounded-lg p-2 overflow-x-auto">{JSON.stringify(r.headers, null, 2)}</pre>
                </details>
              </div>
            ))}
          </div>
        )}
        <div className="text-right mt-4"><ActionButton onClick={onClose}>Close</ActionButton></div>
      </div>
    </div>
  );
};

// Every step reading the collar sent: the field evidence for the "not moving"
// trial. Shows whether heartbeats carry real steps, the steps between readings,
// and what the 3-hour check concludes now. CSV for the field-test notes.
const StepLog = ({ collar, headers, onClose }) => {
  const [d, setD] = useState(null);
  useEffect(() => {
    fetch(`${API}/admin/collars/${collar.id}/activity`, { headers }).then(r => r.json()).then(setD).catch(() => setD({ readings: [] }));
  }, [collar, headers]);
  const csv = () => {
    const lines = ['local_time,utc,kind,steps,steps_since_previous,received']
      .concat(d.readings.map(r => [r.local, r.utc, r.kind, r.steps, r.delta ?? '', r.received ?? ''].join(',')));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([lines.join(String.fromCharCode(10))], { type: 'text/csv' }));
    a.download = `${collar.serial}_steps.csv`; a.click();
  };
  const v = d?.last_3h;
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4" onMouseDown={onClose}>
      <div className="bg-white rounded-2xl max-w-3xl w-full max-h-[92vh] overflow-y-auto p-6" onMouseDown={e => e.stopPropagation()} role="dialog" aria-label="Step readings">
        <h3 className="text-lg font-bold text-gray-900">Steps from {collar.serial}</h3>
        <Tips className="mt-1">Every step count the collar reported, oldest first (Zimbabwe time). Use it to check that the count goes up when the animal walks, stays put when it rests, and resets at midnight.</Tips>
        {!d ? <p className="mt-4 text-sm text-gray-500">Loading…</p> : (
          <>
            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              <Badge tone={d.heartbeat_steps_seen ? 'green' : 'amber'}>
                {d.heartbeat_steps_seen ? 'Reports without GPS carry real steps' : 'Reports without GPS: no steps seen yet (not used)'}</Badge>
              {v && <Badge tone={v.state === 'still' ? 'amber' : v.state === 'moving' ? 'green' : 'gray'}
                title={v.why}>Last 3 hours: {v.state === 'still' ? 'not moving' : v.state === 'moving' ? 'moving' : `can't tell (${v.why})`}</Badge>}
            </div>
            {d.readings.length === 0 ? <p className="mt-4 text-sm text-gray-500">No step readings yet.</p> : (
              <table className="mt-3 w-full text-xs tabular-nums">
                <thead><tr className="text-left text-gray-500"><th className="py-1">Time</th><th>Report</th><th className="text-right">Steps</th><th className="text-right">Since previous</th></tr></thead>
                <tbody>
                  {d.readings.map(r => (
                    <tr key={r.utc + r.kind} className="border-t border-gray-100">
                      <td className="py-1">{r.local}</td>
                      <td>{r.kind === 'position' ? 'With GPS' : 'No GPS (heartbeat)'}</td>
                      <td className="text-right">{r.steps}</td>
                      <td className="text-right">{r.delta == null ? '–' : `+${r.delta}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
        <div className="flex justify-end gap-2 mt-4">
          {d?.readings?.length > 0 && <ActionButton onClick={csv}>Download CSV</ActionButton>}
          <ActionButton onClick={onClose}>Close</ActionButton>
        </div>
      </div>
    </div>
  );
};

export default function CollarsAdminTab({ currentUser }) {
  const headers = useMemo(() => ({ 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` }), [currentUser.token]);
  const [data, setData] = useState({ collars: [], unknown_token_requests: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [serial, setSerial] = useState('');
  const [apn, setApn] = useState('');
  const [sheet, setSheet] = useState(null);
  const [raw, setRaw] = useState(undefined); // undefined = closed, null = unknown tokens
  const [stepsOf, setStepsOf] = useState(null);
  const [msg, setMsg] = useState('');
  const [ble, setBle] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await fetch(`${API}/admin/collars`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (!r.ok) throw new Error();
      setData(await r.json()); setError(false);
    } catch { setError(true); }
    setLoading(false);
  }, [currentUser.token]);
  useEffect(() => { load(); }, [load]);

  const register = async (e) => {
    e.preventDefault();
    const r = await fetch(`${API}/admin/collars`, { method: 'POST', headers, body: JSON.stringify({ serial, apn: apn || 'default' }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { setMsg(d.error || 'Could not register the collar'); return; }
    setSerial(''); setApn(''); setMsg(''); setSheet(d); load();
  };
  const sheetId = sheet?.id;
  const refreshSheet = useCallback(async () => {
    const r = await fetch(`${API}/admin/collars/${sheetId}/setup`, { headers });
    return r.ok ? r.json() : null;
  }, [sheetId, headers]);
  const restartSheet = useCallback(async () => {
    const r = await fetch(`${API}/admin/collars/${sheetId}/setup`, { method: 'POST', headers });
    return r.ok ? r.json() : null;
  }, [sheetId, headers]);
  const saveApn = useCallback(async (value) => {
    await fetch(`${API}/admin/collars/${sheetId}`, { method: 'PATCH', headers, body: JSON.stringify({ apn: value }) });
    load();
  }, [sheetId, headers, load]);
  const openSheet = async (c) => {
    const r = await fetch(`${API}/admin/collars/${c.id}/setup`, { headers });
    if (r.ok) setSheet(await r.json());
  };

  const status = c => (
    <div className="space-y-1">
      {!c.last_seen_at ? <Badge tone="amber" title="Open the setup sheet to finish setting it up">Not connected yet</Badge>
        : <Badge tone="green" title={fmtDateTime(c.last_seen_at)}>Heard {c.seen_ago}</Badge>}
      {c.switched_off ? <Badge tone="red">Switched off</Badge>
        : c.pause_pending ? <Badge tone="amber" title={powerNote(c)?.text}>Pausing…</Badge>
        : c.resume_pending ? <Badge tone="amber" title={powerNote(c)?.text}>Resuming…</Badge>
        : c.paused ? <Badge tone="gray" title={powerNote(c)?.text}>Paused</Badge> : null}
    </div>
  );
  const power = (c, pause) => post(`/admin/collars/${c.id}/pause`, { pause },
    pause ? `${c.serial} will pause when it next checks in.` : `${c.serial} will resume when it next checks in.`);
  const restart = (c) => {
    if (!window.confirm(`Restart collar ${c.serial}?

It restarts the next time it checks in, then carries on with its settings. Use this if it seems stuck.`)) return;
    post(`/admin/collars/${c.id}/restart`, {}, `${c.serial} will restart when it next checks in.`);
  };
  const release = (c) => {
    if (!window.confirm(`Take ${c.serial} off ${c.owner_name}?

It disappears from their farm and goes back in stock. `
      + 'Its sticker code works again, so it can be given to another farmer. Its history is kept.')) return;
    post(`/admin/collars/${c.id}/release`, {}, `${c.serial} is back in stock.`);
  };
  const remove = (c) => {
    if (!window.confirm(`Delete collar ${c.serial} from PFUMA?

Its positions, messages and settings are deleted too, `
      + 'and it can no longer send to PFUMA. This cannot be undone. Use it for a collar registered by mistake or retired.')) return;
    post(`/admin/collars/${c.id}`, null, `${c.serial} deleted.`, 'DELETE');
  };
  const post = async (path, body, ok, method = 'POST') => {
    const r = await fetch(`${API}${path}`, { method, headers, body: body == null ? undefined : JSON.stringify(body) });
    const d = await r.json().catch(() => ({}));
    setMsg(r.ok ? ok : (d.error || 'Could not send that to the collar'));
    load();
  };
  const battery = c => <BatteryGauge pct={c.battery_pct} volts={c.battery_v} level={c.battery_level} seenAgo={c.seen_ago} />;
  const owner = c => c.owner_name ? <>{c.owner_name}<br /><span className="text-xs text-gray-500">{c.owner_phone}{c.animal_name ? ` · ${c.animal_name}` : ''}</span></> : <span className="text-gray-500">In stock (not claimed)</span>;
  const actions = c => (
    <div className="flex justify-end gap-1.5 flex-wrap">
      <ActionButton onClick={() => openSheet(c)}>{c.last_seen_at ? 'Setup sheet' : 'Connect it'}</ActionButton>
      <ActionButton onClick={() => setRaw(c)}>What it sent ({c.raw_count})</ActionButton>
      {c.last_seen_at && <ActionButton onClick={() => setStepsOf(c)}>Steps</ActionButton>}
      {c.last_seen_at && !c.is_demo && (c.paused
        ? <ActionButton onClick={() => power(c, false)}>Resume</ActionButton>
        : <ActionButton onClick={() => { if (window.confirm(PAUSE_CONFIRM)) power(c, true); }}>Pause</ActionButton>)}
      {c.last_seen_at && !c.is_demo && <ActionButton onClick={() => restart(c)}>Restart</ActionButton>}
      {c.owner_id
        ? <ActionButton onClick={() => release(c)}>Take off farmer</ActionButton>
        : <ActionButton onClick={() => remove(c)}>Delete</ActionButton>}
    </div>
  );

  return (
    <div className="space-y-4">
      <form onSubmit={register} className="bg-white border border-gray-200 rounded-2xl p-4 flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="block font-semibold text-gray-800 mb-1">Serial on the collar label</span>
          <input value={serial} onChange={e => setSerial(e.target.value)} placeholder="e.g. 2A9ON50677" className="border border-gray-300 rounded-xl px-3 py-2 w-56" />
        </label>
        <label className="text-sm">
          <span className="block font-semibold text-gray-800 mb-1">SIM APN <span className="font-normal text-gray-500">(NetOne, Econet or TelOne)</span></span>
          <input value={apn} onChange={e => setApn(e.target.value)} placeholder="default" className="border border-gray-300 rounded-xl px-3 py-2 w-44" />
        </label>
        <ActionButton tone="primary" type="submit" disabled={serial.trim().length < 4}><Plus size={13} className="inline mr-1" />Register collar</ActionButton>
        {msg && <p className="text-sm text-gray-800 w-full" role="status">{msg}</p>}
        <button type="button" onClick={() => setBle(true)} className="text-sm font-semibold text-bark-600 flex items-center gap-1">
          <Bluetooth size={14} />Bluetooth console
        </button>
        {data.unknown_token_requests > 0 && (
          <button type="button" onClick={() => setRaw(null)} className="ml-auto text-sm font-semibold text-amber-700 flex items-center gap-1">
            <FileSearch size={14} />{data.unknown_token_requests} message{data.unknown_token_requests === 1 ? '' : 's'} from unregistered collars
          </button>
        )}
      </form>

      <TableFrame count={data.collars.length} noun="collar" loading={loading} error={error} onRetry={load}
        help="Demo collars that farmers create for themselves aren't listed here."
        emptyText="No collars registered yet">
        <div className="hidden md:block overflow-x-auto">
          <table className="w-full">
            <thead><tr className="border-b border-gray-200/70">
              <Th>Collar</Th><Th>Farmer</Th><Th>Contact</Th><Th>Battery</Th><Th>Message format</Th><Th align="right">Actions</Th>
            </tr></thead>
            <tbody className="divide-y divide-gray-100">
              {data.collars.map(c => (
                <tr key={c.id} className="hover:bg-ivory/60">
                  <Td><p className="font-semibold text-gray-900">{c.serial}</p><p className="text-xs text-gray-500 font-mono">{c.claim_code} · {c.model}</p></Td>
                  <Td>{owner(c)}</Td>
                  <Td>{status(c)}</Td>
                  <Td>{battery(c)}</Td>
                  <Td className="text-xs text-gray-600">{c.transport || '—'}{c.firmware ? ` · fw ${c.firmware}` : ''}</Td>
                  <Td align="right">{actions(c)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="md:hidden divide-y divide-gray-100">
          {data.collars.map(c => (
            <MobileRow key={c.id} title={c.serial} subtitle={c.claim_code}
              fields={[['Farmer', owner(c)], ['Contact', status(c)], ['Battery', battery(c)]]}
              actions={actions(c)} />
          ))}
        </div>
      </TableFrame>

      {sheet && <SetupGuide audience="admin" sheet={sheet} refresh={refreshSheet} saveApn={saveApn} restart={restartSheet} onClose={() => { setSheet(null); load(); }} />}
      {ble && (
        <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4" onMouseDown={() => setBle(false)}>
          <div className="bg-white rounded-2xl max-w-2xl w-full max-h-[92vh] overflow-y-auto p-6" onMouseDown={e => e.stopPropagation()} role="dialog" aria-label="Bluetooth console">
            <h3 className="text-lg font-bold text-gray-900">Bluetooth console</h3>
            <Tips className="mt-1 mb-2">Talk to any GA5067 directly: read its settings, turn on its log, or send a single AT command.</Tips>
            <p className="text-xs text-gray-600 mb-3">Hold the magnet 5–10 s until the green light flashes, then connect within a minute. To set up a new collar, use its <i>Connect it</i> sheet instead.</p>
            <BleConsole />
            <div className="text-right mt-4"><ActionButton onClick={() => setBle(false)}>Close</ActionButton></div>
          </div>
        </div>
      )}
      {raw !== undefined && <RawLog collar={raw} headers={headers} onClose={() => setRaw(undefined)} />}
      {stepsOf && <StepLog collar={stepsOf} headers={headers} onClose={() => setStepsOf(null)} />}
    </div>
  );
}
