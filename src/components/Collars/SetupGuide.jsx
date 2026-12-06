// Connecting a real GA5067 collar to PFUMA, step by step. Used by GRIWD staff
// (Admin → Operations → Collars) and by farmers (Collars → Add a collar →
// "connect it myself"). The collar is told PFUMA's address once over
// Bluetooth (BleConsole, from this page); after that it reports over the mobile network by itself, and
// this guide shows live when its first message arrives.
import React, { useEffect, useState } from 'react';
import QRCode from 'qrcode';
import { CheckCircle2, Copy, Loader2, Printer, RotateCcw, X } from 'lucide-react';
import BleConsole from './BleConsole';

const btn = 'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-semibold border transition disabled:opacity-40';
const btnSecondary = `${btn} border-gray-300 bg-white text-gray-800 hover:bg-gray-50`;
const btnPrimary = `${btn} border-transparent bg-bark-500 text-white hover:bg-bark-600`;

const Step = ({ n, done, title, children }) => (
  <li className="flex gap-3">
    <span className={`w-7 h-7 shrink-0 rounded-full flex items-center justify-center text-sm font-bold ${done ? 'bg-green-600 text-white' : 'bg-bark-500 text-white'}`}>
      {done ? <CheckCircle2 size={16} /> : n}
    </span>
    <div className="min-w-0 flex-1 pb-5">
      <p className="font-semibold text-gray-900">{title}</p>
      <div className="text-sm text-gray-600 mt-1 space-y-2">{children}</div>
    </div>
  </li>
);

/**
 * sheet: from GET .../setup ({id, serial, claim_code, claim_url, apn, at_commands, connected, ...})
 * refresh(): fetches the sheet again (polled every 4 s while open)
 * saveApn(apn): stores a new APN; the guide then refreshes
 * restart(): starts a new setup attempt (new SIM / APN): only messages after it count as "Connected"
 * audience: 'admin' (ends with the QR sticker) or 'farmer' (ends with "done")
 */
export default function SetupGuide({ sheet: initial, refresh, saveApn, restart, audience = 'farmer', animalName, onClose }) {
  const [sheet, setSheet] = useState(initial);
  const [qr, setQr] = useState('');
  const [apn, setApn] = useState(initial.apn === 'default' ? '' : initial.apn);
  const [waitedS, setWaitedS] = useState(0);
  const [copied, setCopied] = useState(false);
  const admin = audience === 'admin';

  useEffect(() => { if (admin) QRCode.toDataURL(sheet.claim_url, { margin: 1, width: 360 }).then(setQr); }, [admin, sheet.claim_url]);

  // Watch for the collar's first message while the guide is open.
  useEffect(() => {
    const t = setInterval(async () => {
      setWaitedS(w => w + 4);
      try { const s = await refresh(); if (s) setSheet(s); } catch { /* try again next tick */ }
    }, 4000);
    return () => clearInterval(t);
  }, [refresh]);

  const copy = () => { navigator.clipboard?.writeText(sheet.at_commands.join('\n')); setCopied(true); setTimeout(() => setCopied(false), 2000); };
  const onSaveApn = async () => { await saveApn(apn); const s = await refresh(); if (s) setSheet(s); };
  const print = () => {
    const w = window.open('', '_blank', 'width=420,height=560');
    if (!w) return;
    w.document.write(`<html><head><title>${sheet.claim_code}</title></head><body style="font-family:system-ui;text-align:center;padding:24px">
      <h2 style="margin:0 0 4px">PFUMA/INOTHO collar</h2><p style="margin:0 0 12px;color:#555">Scan with your phone camera to add this collar</p>
      <img src="${qr}" style="width:240px;height:240px"/><p style="font:700 26px monospace;letter-spacing:2px;margin:12px 0 4px">${sheet.claim_code}</p>
      <p style="margin:0;color:#555;font-size:13px">Serial ${sheet.serial}</p><script>setTimeout(()=>print(),300)</script></body></html>`);
    w.document.close();
  };
  const connected = sheet.connected;
  const onRestart = async () => { const s = await restart(); if (s) { setSheet(s); setWaitedS(0); } };

  return (
    <div className="fixed inset-0 z-[1000] bg-black/50 flex items-end sm:items-center justify-center p-0 sm:p-4" onMouseDown={onClose}>
      <div className="bg-white w-full sm:max-w-3xl max-h-[95vh] overflow-y-auto rounded-t-2xl sm:rounded-2xl p-5 sm:p-6" onMouseDown={e => e.stopPropagation()}
        role="dialog" aria-label="Collar setup">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-lg font-bold text-gray-900">Connect collar {sheet.serial}</h3>
            <p className="text-sm text-gray-600 mt-1">
              {admin
                ? 'Done once by GRIWD before the collar goes to a farmer, about 5 minutes.'
                : 'About 5 minutes, once. You need the collar, its magnet, a SIM with data, and Chrome on an Android phone or laptop with Bluetooth on.'}
              {' '}After this the collar sends its position to PFUMA over the mobile network by itself. Nobody needs Bluetooth again.
            </p>
          </div>
          <button onClick={onClose} className="p-2 -mr-2 text-gray-500 hover:text-gray-900" aria-label="Close"><X size={20} /></button>
        </div>

        <ol className="mt-5">
          <Step n={1} done={connected} title="Put the SIM in and switch the collar on">
            <p>Use a NetOne, Econet or TelOne SIM <b>with a data bundle</b>. Hold the magnet on the power symbol for 10–15 seconds,
              until the <b>blue</b> light flashes. If it's already on, skip this.</p>
          </Step>
          <Step n={2} done={connected} title="Open the Bluetooth setup window">
            <p>Hold the magnet on the power symbol for 5–10 seconds, until the <b>green</b> light flashes. Within 1 minute, tap
              <b> Connect to the collar</b> in step 3 and pick it from the list. No other app is needed.</p>
          </Step>
          <Step n={3} done={connected} title="Configure it from here">
            <div className="flex flex-wrap items-center gap-2">
              <label className="text-gray-800 font-semibold" htmlFor="setup-apn">SIM APN</label>
              <input id="setup-apn" value={apn} onChange={e => setApn(e.target.value)} placeholder="default"
                className="border border-gray-300 rounded-lg px-2.5 py-1.5 text-sm w-44" />
              {apn !== (sheet.apn === 'default' ? '' : sheet.apn) && <button className={btnSecondary} onClick={onSaveApn}>Update the lines</button>}
            </div>
            <p className="text-xs text-gray-500">Find the APN on any phone using the same network: Settings → Mobile network → Access point names. Set it before you tap Configure.</p>
            <BleConsole lines={sheet.at_commands} checkLines={sheet.check_commands || ['AT+CAT=CFG']} />
            <p className="text-xs text-gray-500"><i>Configure this collar</i> sends the lines below one by one and ticks each one the collar accepts,
              then reads the settings back. The last line makes it send a test message to PFUMA.</p>
            <details>
              <summary className="cursor-pointer text-xs text-gray-600 font-semibold">The lines it sends (to type them in another BLE app instead)</summary>
              <pre className="mt-1 bg-gray-900 text-green-200 text-[11px] leading-relaxed rounded-xl p-3 overflow-x-auto">{sheet.at_commands.join('\n')}</pre>
              <button className={`${btnSecondary} mt-1`} onClick={copy}><Copy size={14} />{copied ? 'Copied' : 'Copy all lines'}</button>
            </details>
          </Step>
          <Step n={4} done={connected} title="Check it reached PFUMA">
            {connected ? (
              <div className="rounded-xl border border-green-200 bg-green-50 px-3.5 py-3 text-green-900">
                <p className="font-bold flex items-center gap-1.5"><CheckCircle2 size={16} />Connected to PFUMA</p>
                <p className="text-sm mt-0.5">
                  {sheet.messages} message{sheet.messages === 1 ? '' : 's'} received, last {sheet.last_heard}.
                  {sheet.test_message_seen ? ' Test message received.' : ''}
                  {sheet.battery_pct != null ? ` Battery ${sheet.battery_pct}%.` : ''}
                </p>
                {restart && (
                  <button className="mt-2 text-sm font-semibold text-green-900 underline inline-flex items-center gap-1" onClick={onRestart}>
                    <RotateCcw size={13} />New SIM or APN? Set it up again
                  </button>
                )}
              </div>
            ) : (
              <div className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-3">
                <p className="font-semibold text-gray-800 flex items-center gap-2"><Loader2 size={15} className="animate-spin" />Waiting for the collar's first message…</p>
                <p className="text-xs text-gray-500 mt-0.5">Usually under a minute after the last line. This updates by itself.</p>
                {sheet.heard_before && (
                  <p className="text-xs text-gray-600 mt-1">Before this setup it was last heard {sheet.heard_before_ago}. That doesn't count: we're waiting for a new message.</p>
                )}
                {waitedS >= 120 && (
                  <div className="mt-3 text-sm text-gray-700">
                    <p className="font-semibold">Nothing yet? Check, in this order:</p>
                    <ul className="list-disc pl-5 mt-1 space-y-0.5">
                      <li>The SIM has data: put it in a phone and open a website.</li>
                      <li>The APN is right for that network (fix it above, then send line 4 again).</li>
                      <li>There's signal: take the collar outside, away from metal roofs.</li>
                      <li>Make it send again: hold the magnet on the power symbol for 1–5 seconds.</li>
                      <li>For the collar's own log, send <code className="bg-gray-100 px-1 rounded">AT+LOG=ON</code>, then <code className="bg-gray-100 px-1 rounded">AT+CAT=TEST,11223344</code>.</li>
                    </ul>
                  </div>
                )}
              </div>
            )}
          </Step>
          {admin ? (
            <Step n={5} done={false} title="Give it to the farmer with this sticker">
              <div className="flex flex-wrap gap-4 items-center">
                {qr && <img src={qr} alt={`QR code for ${sheet.claim_code}`} className="w-36 h-36 border border-gray-200 rounded-xl" />}
                <div className="min-w-0 flex-1">
                  <p className="font-mono font-bold tracking-widest text-gray-900 text-lg">{sheet.claim_code}</p>
                  <p className="mt-1">Stick it on the collar box. The farmer scans it, or types this code or the collar's serial number in
                    <i> Collars → Add a collar</i>, then picks the animal. That links the collar to their farm.</p>
                  <button className={`${btnSecondary} mt-2`} onClick={print}><Printer size={14} />Print sticker</button>
                </div>
              </div>
            </Step>
          ) : (
            <Step n={5} done={connected} title={`Put the collar on ${animalName || 'the animal'}`}>
              <p>{connected
                ? 'All done. It now appears on your Live map each time it sends, and you\'ll be warned if it leaves its paddock.'
                : 'Do this once step 4 says "Connected".'}</p>
            </Step>
          )}
        </ol>
        <p className="text-xs text-gray-500">The lines contain this collar's private address. Don't share them or post them anywhere: anyone with them could send fake positions for this collar.</p>
        <div className="text-right mt-4"><button className={btnPrimary} onClick={onClose}>{connected ? 'Done' : 'Close (you can reopen this from the collar)'}</button></div>
      </div>
    </div>
  );
}
