// PFUMA's own Bluetooth link to a GA5067 collar, so nobody needs Agriseen's
// BLE tool app. Uses Web Bluetooth (Chrome on Android, Chrome/Edge on a
// laptop; not iPhone/Safari/Firefox). The collar's BLE mode is a text channel
// for AT commands (manual §5.2), but the PDFs don't name its Bluetooth
// service, so we try the common serial-over-BLE services and pick the
// characteristic pair that can be written to and that notifies. If the collar
// uses a service we don't know, the admin pastes its UUID (from nRF Connect)
// and it is remembered on this device.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Bluetooth, BluetoothOff, CheckCircle2, Loader2, Send, Settings2, XCircle } from 'lucide-react';

// Serial-over-BLE services seen on tracker modules. Web Bluetooth only lets a
// page open services it named before connecting, so the list must be here.
export const KNOWN_SERVICES = [
  '6e400001-b5a3-f393-e0a9-e50e24dcca9e',  // Nordic UART (nRF52, the usual choice)
  '00010203-0405-0607-0809-0a0b0c0d1910',  // Telink SPP
  '49535343-fe7d-4ae5-8fa9-9fafd205e455',  // Microchip / ISSC transparent UART
  0xffe0, 0xfff0, 0xffe5, 0xfee7, 0xff00, 0xffb0, 0xae00, 0xae30, 0xfef5, 0x18f0,
];
const CUSTOM_KEY = 'pfuma.ble.customService';
const EOL_KEY = 'pfuma.ble.lineEnding';
const EOLS = { crlf: '\r\n', lf: '\n', cr: '\r', none: '' };
const CHUNK = 20;            // safe write size for the default BLE packet
const REPLY_WAIT_MS = 4000;  // most AT replies come back in well under a second

const WRITE_GAP_MS = 15;     // pause between unacknowledged packets
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

/** Hide the collar's private token (…/ga5067/<token>/up) except its last 4 characters. */
export const maskToken = (text) => String(text).replace(/(\/ga5067\/)([A-Za-z0-9_-]{8,})/g, (_, p, t) => `${p}••••${t.slice(-4)}`);

/** The command's name, as the collar echoes it: AT+CAT=CFG,URL,"…" -> CAT, AT+TIMEZONE=2 -> TIMEZONE. */
export const cmdName = (cmd) => (String(cmd).match(/^AT\+([A-Z0-9_]+)/i) || [])[1]?.toUpperCase() || '';

/** The modem's own background traffic that the GA5067 mirrors over Bluetooth
 *  (it polls signal with AT+CSQ? and asks the model with AT+CGMM). Not replies. */
export const isChatter = (line) => /^AT(\+|$)/i.test(line) || /^\+CSQ:/i.test(line) || /^[A-Z0-9_]+ LTE Module$/i.test(line);

/** 'ok' / 'error' for the reply to `cmd`, else null (not finished yet).
 *  Standard modems end with OK / ERROR. The GA5067 instead echoes the setting
 *  back ("+CAT: CFG, URL: …", "+TIMEZONE: 2"), and says "+CAT: Busy" or
 *  "+CAT: Send NG" when it can't do it. */
export const replyStatus = (text, cmd = '') => {
  const name = cmdName(cmd);
  const lines = String(text).split(/\r\n|\n|\r/).map(l => l.trim()).filter(l => l && !isChatter(l));
  for (let i = lines.length - 1; i >= 0; i--) {
    const l = lines[i];
    if (/^OK$/i.test(l)) return 'ok';
    if (/^(ERROR|\+CME ERROR\b.*|\+CMS ERROR\b.*)$/i.test(l)) return 'error';
    if (name && new RegExp(`^\\+${name}\\s*:`, 'i').test(l)) return /:\s*(busy|send ng|error|fail)/i.test(l) ? 'error' : 'ok';
  }
  return null;
};

/** +CSQ: rssi,ber -> how good the mobile signal is (rssi 99 = no network). */
export const signalFromCsq = (line) => {
  const m = String(line).match(/^\+CSQ:\s*(\d+)\s*,/i);
  if (!m) return null;
  const v = Number(m[1]);
  if (v === 99) return { v, level: 'none', label: 'No mobile signal' };
  if (v < 10) return { v, level: 'weak', label: 'Weak mobile signal' };
  if (v < 15) return { v, level: 'ok', label: 'OK mobile signal' };
  return { v, level: 'good', label: 'Good mobile signal' };
};

const btn = 'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-semibold border transition disabled:opacity-40';
const btnSecondary = `${btn} border-gray-300 bg-white text-gray-800 hover:bg-gray-50`;
const btnPrimary = `${btn} border-transparent bg-bark-500 text-white hover:bg-bark-600`;

const normUuid = (s) => {
  const t = String(s).trim().toLowerCase();
  if (/^(0x)?[0-9a-f]{4}$/.test(t)) return parseInt(t.replace(/^0x/, ''), 16);
  return t;
};
const props = (c) => c.properties;
const canWrite = (c) => props(c).write || props(c).writeWithoutResponse;
const canHear = (c) => props(c).notify || props(c).indicate;

/** Pick the write + notify characteristics, preferring a pair in one service. */
export async function findChannel(server) {
  const services = await server.getPrimaryServices();
  const found = [];
  let best = null;
  for (const s of services) {
    let chars = [];
    try { chars = await s.getCharacteristics(); } catch { /* not readable */ }
    found.push({ uuid: s.uuid, chars: chars.map(c => {
      const { read, write, writeWithoutResponse, notify, indicate } = c.properties;
      return { uuid: c.uuid, p: { read, write, writeWithoutResponse, notify, indicate } };
    }) });
    const w = chars.find(canWrite);
    const n = chars.find(canHear);
    if (w && n && !best) best = { service: s.uuid, write: w, notify: n };
  }
  return { best, found };
}

/**
 * lines: the setup lines to send with "Configure this collar" (omit for a bare terminal)
 * checkLines: lines that read the settings back (e.g. AT+CAT=CFG)
 * onConfigured(results): called when every setup line has been sent
 */
export default function BleConsole({ lines, checkLines = ['AT+CAT=CFG'], onConfigured, compact = false }) {
  const supported = typeof navigator !== 'undefined' && !!navigator.bluetooth;
  const [state, setState] = useState('idle'); // idle | connecting | ready | busy
  const [device, setDevice] = useState(null);
  const [err, setErr] = useState('');
  const [log, setLog] = useState([]);           // {dir:'in'|'out'|'note'|'chatter', text}
  const [results, setResults] = useState({});   // line index -> 'ok' | 'error' | 'silent' | 'lost' | 'sending'
  const [cmd, setCmd] = useState('');
  const [found, setFound] = useState(null);
  const [custom, setCustom] = useState(() => localStorage.getItem(CUSTOM_KEY) || '');
  const [eol, setEol] = useState(() => localStorage.getItem(EOL_KEY) || 'crlf');
  const [showAdv, setShowAdv] = useState(false);
  const [signal, setSignal] = useState(null);     // from the collar's +CSQ chatter
  const [modem, setModem] = useState('');
  const [sendFailed, setSendFailed] = useState(0); // '+CAT: Send NG' seen
  const [showChatter, setShowChatter] = useState(false);
  const curCmd = useRef('');

  const chan = useRef(null);        // {write, notify}
  const devRef = useRef(null);      // the connected BluetoothDevice
  const heard = useRef('');         // everything received since the last send
  const waiter = useRef(null);      // waiter.current(status) ends the pending send
  const logEnd = useRef(null);

  // The setup lines carry the collar's private token: never show it in full.
  const add = (dir, text) => setLog(l => [...l.slice(-800), { dir, text: maskToken(text), t: Date.now() }]);
  useEffect(() => { logEnd.current?.scrollIntoView?.({ block: 'nearest' }); }, [log]);
  useEffect(() => { localStorage.setItem(EOL_KEY, eol); }, [eol]);

  // Replies arrive in ~20-byte packets that can cut a line, or even its CR+LF,
  // in half: show whole lines only, and flush a leftover (a reply that ends
  // without a newline) after a pause or before the next command goes out.
  const rx = useRef('');
  const rxTimer = useRef(null);
  const settle = useRef(null);
  const inLine = (line) => {
    const sig = signalFromCsq(line);
    if (sig) setSignal(sig);
    if (/ LTE Module$/i.test(line)) setModem(line);
    if (isChatter(line)) { add('chatter', line); return; }
    add('in', line);
    if (/^\+CAT:\s*Send NG/i.test(line)) {
      setSendFailed(n => n + 1);
      add('note', 'The collar tried to send to PFUMA over the mobile network and it failed (no signal, no data, or wrong APN).');
    }
  };
  const flushRx = () => {
    clearTimeout(rxTimer.current);
    if (rx.current.trim()) inLine(rx.current.trim());
    rx.current = '';
  };
  const onNotify = useCallback((ev) => {
    const text = new TextDecoder().decode(ev.target.value);
    heard.current += text;
    rx.current += text;
    const parts = rx.current.split(/\r\n|\n|\r(?=[\s\S])/);  // a CR at the very end may be half of CR+LF
    rx.current = parts.pop();
    parts.filter(s => s.trim()).forEach(s => inLine(s.trim()));
    clearTimeout(rxTimer.current);
    if (rx.current.trim()) rxTimer.current = setTimeout(flushRx, 800);
    // The reply is over once one of its lines is exactly OK or ERROR. Wait a
    // moment for trailing bytes (the LF after "OK\r", or text after OK) so
    // they don't land in the next reply.
    if (waiter.current && replyStatus(heard.current, curCmd.current)) {
      clearTimeout(settle.current);
      settle.current = setTimeout(() => waiter.current?.(replyStatus(heard.current, curCmd.current)), 150);
    }
  }, []);

  // Stop everything tied to this connection: timers, listeners, a pending send.
  const teardown = useCallback(() => {
    clearTimeout(settle.current);
    flushRx();
    waiter.current?.('lost');
    const c = chan.current;
    if (c) c.notify.removeEventListener?.('characteristicvaluechanged', onNotify);
    chan.current = null;
    const d = devRef.current;
    if (d) d.removeEventListener?.('gattserverdisconnected', onGone.current);
    devRef.current = null;
  }, [onNotify]);
  const onGone = useRef(null);
  onGone.current = onGone.current || (() => {
    teardown(); setState('idle'); setDevice(null);
    add('note', 'Collar disconnected (the Bluetooth window closes after 5 minutes idle).');
  });

  const disconnect = () => {
    const d = devRef.current;
    teardown(); setState('idle'); setDevice(null);
    try { d?.gatt?.connected && d.gatt.disconnect(); } catch { /* already gone */ }
    add('note', 'Disconnected.');
  };
  useEffect(() => () => {        // closing the sheet: let go of the collar
    const d = devRef.current;
    teardown();
    try { d?.gatt?.connected && d.gatt.disconnect(); } catch { /* already gone */ }
  }, [teardown]);

  const connect = async () => {
    setErr(''); setState('connecting');
    try {
      const extra = custom.trim() ? [normUuid(custom)] : [];
      const dev = await navigator.bluetooth.requestDevice({ acceptAllDevices: true, optionalServices: [...KNOWN_SERVICES, ...extra] });
      add('note', `Connecting to ${dev.name || 'the collar'}…`);
      const server = await dev.gatt.connect();
      const { best, found: f } = await findChannel(server);
      setFound(f);
      if (!best) {
        dev.gatt.disconnect();
        setState('idle');
        setErr(f.length
          ? 'Connected, but none of its Bluetooth services takes commands. Open "Advanced" below and paste the service UUID from nRF Connect.'
          : 'Connected, but it uses a Bluetooth service PFUMA doesn\'t know yet. Open "Advanced" below and paste its service UUID from nRF Connect.');
        setShowAdv(true);
        return;
      }
      await best.notify.startNotifications();
      best.notify.addEventListener('characteristicvaluechanged', onNotify);
      dev.addEventListener('gattserverdisconnected', onGone.current);
      chan.current = best;
      devRef.current = dev;
      setDevice(dev);
      setState('ready');
      add('note', `Connected to ${dev.name || 'the collar'}. Ready for commands.`);
    } catch (e) {
      setState('idle');
      if (e?.name === 'NotFoundError') setErr('No collar picked. Is the green light flashing? Hold the magnet 5–10 s, then try again within a minute.');
      else setErr(`Could not connect: ${e?.message || e}`);
    }
  };

  // Acknowledged writes when the collar supports them (nothing gets dropped);
  // otherwise unacknowledged packets with a short gap so its buffer keeps up.
  const write = async (text) => {
    const { write: w } = chan.current;
    const bytes = new TextEncoder().encode(text + EOLS[eol]);
    const acked = w.properties.write;
    for (let i = 0; i < bytes.length; i += CHUNK) {
      if (!chan.current) throw new Error('collar disconnected');
      const part = bytes.slice(i, i + CHUNK);
      if (acked && w.writeValueWithResponse) await w.writeValueWithResponse(part);
      else if (!acked && w.writeValueWithoutResponse) { await w.writeValueWithoutResponse(part); await sleep(WRITE_GAP_MS); }
      else await w.writeValue(part);
    }
  };

  // Send one line; resolve with 'ok' | 'error' | 'silent' | 'lost'.
  const send = async (text, wait = REPLY_WAIT_MS) => {
    flushRx();
    clearTimeout(settle.current);
    heard.current = '';
    curCmd.current = text;
    add('out', text);
    const done = new Promise(res => {
      const timer = setTimeout(() => { waiter.current = null; res('silent'); }, wait);
      waiter.current = (status) => { clearTimeout(timer); clearTimeout(settle.current); waiter.current = null; res(status || 'silent'); };
    });
    try { await write(text); } catch (e) { waiter.current?.('lost'); add('note', `Send failed: ${e.message}`); }
    return done;
  };

  const sendTyped = async (e) => {
    e.preventDefault();
    const t = cmd.trim();
    if (!t || state !== 'ready') return;
    setCmd(''); setState('busy');
    await send(t);
    setState(s => (s === 'busy' ? 'ready' : s));
  };

  const configure = async () => {
    if (state !== 'ready') return;
    setState('busy'); setResults({});
    const out = {};
    for (let i = 0; i < lines.length; i++) {
      if (!chan.current) break;
      setResults(r => ({ ...r, [i]: 'sending' }));
      // The last line (AT+CAT=TEST) goes out over the mobile network, so give it longer.
      out[i] = await send(lines[i], /AT\+CAT=TEST/i.test(lines[i]) ? 15000 : REPLY_WAIT_MS);
      setResults(r => ({ ...r, [i]: out[i] }));
      if (out[i] === 'lost') break;
    }
    if (chan.current) for (const c of checkLines) { if ((await send(c)) === 'lost') break; }
    setState(s => (s === 'busy' ? 'ready' : s));
    onConfigured?.(out);
  };

  const saveCustom = () => {
    const v = custom.trim();
    if (v) localStorage.setItem(CUSTOM_KEY, v); else localStorage.removeItem(CUSTOM_KEY);
    add('note', v ? `Will also try service ${v} next time you connect.` : 'Custom service cleared.');
  };

  if (!supported) {
    return (
      <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-sm text-amber-900">
        <p className="font-semibold flex items-center gap-1.5"><BluetoothOff size={15} />This browser can't use Bluetooth</p>
        <p className="mt-0.5">Open PFUMA in <b>Chrome on an Android phone</b>, or <b>Chrome or Edge on a laptop</b> with Bluetooth on.
          iPhones, Safari and Firefox can't connect to the collar. You can still copy the lines below into another BLE app.</p>
      </div>
    );
  }

  const ready = state === 'ready';
  const busy = state === 'busy';
  const okCount = Object.values(results).filter(v => v === 'ok').length;

  return (
    <div className="rounded-xl border border-gray-200 bg-white p-3 space-y-3" data-testid="ble-console">
      <div className="flex flex-wrap items-center gap-2">
        {ready || busy ? (
          <>
            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-green-800"><Bluetooth size={15} />Connected to {device?.name || 'collar'}</span>
            <button className={btnSecondary} onClick={disconnect}>{busy ? 'Stop and disconnect' : 'Disconnect'}</button>
          </>
        ) : (
          <button className={btnPrimary} onClick={connect} disabled={state === 'connecting'}>
            {state === 'connecting' ? <Loader2 size={14} className="animate-spin" /> : <Bluetooth size={14} />}
            {state === 'connecting' ? 'Connecting…' : 'Connect to the collar'}
          </button>
        )}
        {lines?.length > 0 && (
          <button className={btnPrimary} onClick={configure} disabled={!ready}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Settings2 size={14} />}Configure this collar
          </button>
        )}
        <button type="button" className="ml-auto text-xs text-gray-500 underline" onClick={() => setShowAdv(v => !v)}>Advanced</button>
      </div>
      {!ready && !busy && !err && (
        <p className="text-xs text-gray-500">Green light flashing? Tap <i>Connect</i> and pick the collar from the list (its name usually holds part of the serial).</p>
      )}
      {err && <p className="text-sm text-red-700">{err}</p>}
      {(ready || busy) && signal && (
        <div data-testid="ble-signal" className={`rounded-lg px-3 py-2 text-sm ${signal.level === 'none' ? 'bg-red-50 text-red-900 border border-red-200' : signal.level === 'weak' ? 'bg-amber-50 text-amber-900 border border-amber-200' : 'bg-green-50 text-green-900 border border-green-200'}`}>
          <p className="font-semibold">{signal.label}{signal.level !== 'none' ? ` (${signal.v}/31)` : ''}{modem ? <span className="font-normal opacity-70"> · {modem}</span> : null}</p>
          {signal.level === 'none' && (
            <p className="text-xs mt-0.5">The collar can't find a mobile network, so it can't reach PFUMA yet. Try a <b>NetOne or Econet</b> SIM with
              data (put it in a phone first and open a website), take the collar outside, and wait a minute. This updates by itself.
              The collar's network type is fixed by its model (tap <code>AT+NET</code>: CAT1 or CAT-M); it can't be switched to "LTE only" like a phone, so the SIM's network must support that type.</p>
          )}
          {signal.level === 'weak' && <p className="text-xs mt-0.5">It may struggle to send. Move it outside or nearer a tower.</p>}
        </div>
      )}

      {lines?.length > 0 && Object.keys(results).length > 0 && (
        <ul className="text-xs space-y-1" data-testid="ble-results">
          {lines.map((l, i) => (
            <li key={i} className="flex items-start gap-1.5 font-mono break-all">
              {results[i] === 'ok' ? <CheckCircle2 size={13} className="text-green-600 shrink-0 mt-0.5" />
                : results[i] === 'error' ? <XCircle size={13} className="text-red-600 shrink-0 mt-0.5" />
                : results[i] === 'sending' ? <Loader2 size={13} className="animate-spin text-gray-500 shrink-0 mt-0.5" />
                : results[i] === 'silent' ? <span className="w-[13px] shrink-0 text-amber-600 font-bold">?</span>
                : <span className="w-[13px] shrink-0" />}
              <span className={results[i] === 'error' ? 'text-red-700' : 'text-gray-700'}>{maskToken(l)}</span>
            </li>
          ))}
          {!busy && (
            <li className="pt-1 font-sans text-gray-600">
              {okCount === lines.length ? (signal?.level === 'none' ? 'The collar saved every line, but it has no mobile signal yet (see above). Step 4 turns "Connected" once it gets signal.' : 'The collar accepted every line. Now watch step 4 for "Connected".')
                : okCount === lines.length - 1 && results[lines.length - 1] !== 'ok' && /AT\+CAT=TEST/i.test(lines[lines.length - 1]) ? `The collar saved all its settings. Only the test send failed${signal?.level === 'none' || sendFailed ? ': it has no mobile connection yet (see above)' : ''}. Once it has signal, send AT+CAT=TEST,11223344 again (button below).`
                : Object.values(results).includes('lost') ? 'The collar disconnected part-way. Hold the magnet 5–10 s, connect again and tap Configure again.' : '✓ accepted · ✗ refused · ? no answer. Check the log below; you can send a line again by typing it.'}
            </li>
          )}
        </ul>
      )}

      <div className={`bg-gray-900 text-[11px] leading-relaxed rounded-xl p-2.5 overflow-y-auto font-mono ${compact ? 'h-32' : 'h-48'}`} data-testid="ble-log">
        {log.length === 0 ? <p className="text-gray-500">Collar replies show here.</p> : log.filter(e => showChatter || e.dir !== 'chatter').map((e, i) => (
          <p key={i} className={e.dir === 'out' ? 'text-sky-300' : e.dir === 'in' ? 'text-green-200' : e.dir === 'chatter' ? 'text-gray-500' : 'text-amber-200 italic'}>
            {e.dir === 'out' ? '> ' : e.dir === 'in' || e.dir === 'chatter' ? '< ' : ''}{e.text}
          </p>
        ))}
        <span ref={logEnd} />
      </div>
      <form onSubmit={sendTyped} className="flex gap-2">
        <input value={cmd} onChange={e => setCmd(e.target.value)} disabled={!ready} placeholder="Type an AT command, e.g. AT+CAT=CFG"
          className="flex-1 min-w-0 border border-gray-300 rounded-lg px-2.5 py-1.5 text-sm font-mono" aria-label="AT command" />
        <button className={btnSecondary} type="submit" disabled={!ready || !cmd.trim()}><Send size={14} />Send</button>
      </form>
      <div className="flex flex-wrap gap-1.5">
        {['AT', 'AT+CAT=CFG', 'AT+NET', 'AT+TPERIOD', 'AT+TIMEZONE', 'AT+LOG=ON', 'AT+CAT=TEST,11223344',
          'AT+TSENSOR=SENSOR,ON', 'AT+SRTIME', 'AT+SMASK', 'AT+TMODE'].map(q => (
          <button key={q} type="button" disabled={!ready} onClick={async () => { setState('busy'); await send(q); setState(s => (s === 'busy' ? 'ready' : s)); }}
            className="px-2 py-0.5 rounded-md border border-gray-200 text-[11px] font-mono text-gray-700 hover:bg-gray-50 disabled:opacity-40">{q}</button>
        ))}
      </div>

      {showAdv && (
        <div className="border-t border-gray-100 pt-3 space-y-2 text-xs text-gray-600">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={showChatter} onChange={e => setShowChatter(e.target.checked)} />
            <span>Show the modem's background messages (AT+CSQ? signal checks) in the log</span>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="ble-eol" className="font-semibold text-gray-800">Line ending</label>
            <select id="ble-eol" value={eol} onChange={e => setEol(e.target.value)} className="border border-gray-300 rounded-md px-1.5 py-1">
              <option value="crlf">CR+LF (default)</option><option value="lf">LF</option><option value="cr">CR</option><option value="none">None</option>
            </select>
            <span>Change this if the collar answers nothing or ERROR to plain <code>AT</code>.</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="ble-svc" className="font-semibold text-gray-800">Extra service UUID</label>
            <input id="ble-svc" value={custom} onChange={e => setCustom(e.target.value)} placeholder="e.g. 0000ffe0-0000-1000-8000-00805f9b34fb"
              className="border border-gray-300 rounded-md px-1.5 py-1 font-mono w-80 max-w-full" />
            <button type="button" className={btnSecondary} onClick={saveCustom}>Save</button>
          </div>
          <p>Only needed if Connect says the service is unknown. In the free <b>nRF Connect</b> app, connect to the collar and copy the
            service that has a <i>Write</i> and a <i>Notify</i> characteristic. Saved on this device only.</p>
          {found && (
            <details open>
              <summary className="cursor-pointer font-semibold text-gray-800">What the collar offered ({found.length} service{found.length === 1 ? '' : 's'})</summary>
              <pre className="mt-1 bg-gray-50 rounded-lg p-2 overflow-x-auto">{found.length ? found.map(s => `${s.uuid}\n${s.chars.map(c => `  ${c.uuid}  ${Object.entries(c.p).filter(([, v]) => v).map(([k]) => k).join(' ')}`).join('\n')}`).join('\n') : 'none of the services PFUMA asked for'}</pre>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
