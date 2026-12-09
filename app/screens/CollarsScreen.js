// Farmer → Collars on the phone: the GA5067 GPS collars on their farm, same
// API as the website (backend/collars.py). Map, warnings, battery, find / track
// live, pause, report speed, remove, add by sticker code or QR, and the smart
// alert + "share with vets" settings, drawing paddocks (PaddockEditor) and the
// live map (LiveMap). Only the Bluetooth setup stays on the website (Chrome).
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  View, Text, ScrollView, TouchableOpacity, TextInput, StyleSheet, ActivityIndicator,
  RefreshControl, Alert, Modal, Switch,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { CameraView, useCameraPermissions } from 'expo-camera';
import {
  Radio, Battery, BatteryLow, Pause, Play, Search, Trash2, Plus, QrCode, X, AlertTriangle, ShieldAlert, Activity, Settings2, Pencil, Map as MapIcon, Smartphone,
} from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import { authJson } from '../api';
import CollarMap, { STATUS_COLOR } from '../components/CollarMap';
import ask from '../components/ask';
import PaddockEditor from '../components/PaddockEditor';
import LiveMap from '../components/LiveMap';
import PhoneTracker from '../components/PhoneTracker';

const JSON_H = { 'Content-Type': 'application/json' };
const STATUS = {
  inside: 'Inside its paddock', edge: 'Near the fence', outside: 'Outside its paddock', quiet: 'No update lately',
  waiting: 'Not connected yet', no_paddock: 'No paddock', paused: 'Tracking paused',
};
const ALARM = { removed: 'Collar taken off', sos: 'SOS pressed', low_battery: 'Battery low', powered_off: 'Switched off' };
const codeFrom = (text) => {
  const m = String(text || '').toUpperCase().match(/PF-?([A-Z0-9]{4})-?([A-Z0-9]{4})/);
  return m ? `PF-${m[1]}-${m[2]}` : String(text || '').trim();
};

function useApi(currentUser) {
  return useCallback(async (method, path, body) => {
    const { ok, data } = await authJson(currentUser, path, { method, headers: JSON_H, body: body ? JSON.stringify(body) : undefined });
    if (!ok) { const e = new Error(data.error || 'Something went wrong'); e.data = data; throw e; }
    return data;
  }, [currentUser]);
}

function Scanner({ onCode, onClose }) {
  const [perm, requestPerm] = useCameraPermissions();
  const done = useRef(false);
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={{ flex: 1, backgroundColor: '#000' }}>
        <View style={st.scanHead}>
          <Text style={st.scanTitle}>Scan the collar&apos;s QR sticker</Text>
          <TouchableOpacity onPress={onClose} accessibilityLabel="Close scanner"><X size={22} color="#fff" /></TouchableOpacity>
        </View>
        {!perm ? <ActivityIndicator color="#fff" style={{ marginTop: 40 }} /> : !perm.granted ? (
          <View style={{ padding: 24, gap: 12 }}>
            <Text style={{ color: '#fff', fontFamily: FONTS.regular }}>PFUMA needs the camera to read the QR sticker. You can also type the code instead.</Text>
            <TouchableOpacity style={st.btn} onPress={requestPerm}><Text style={st.btnText}>Allow camera</Text></TouchableOpacity>
          </View>
        ) : (
          <CameraView style={{ flex: 1 }} facing="back" barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
            onBarcodeScanned={(r) => { if (!done.current && r?.data) { done.current = true; onCode(codeFrom(r.data)); } }} />
        )}
      </SafeAreaView>
    </Modal>
  );
}

function SmartAlerts({ api }) {
  const [cfg, setCfg] = useState(null);
  const [saved, setSaved] = useState(null);
  const [msg, setMsg] = useState('');
  useEffect(() => { api('GET', '/collars/alert-settings').then(c => { setCfg(c); setSaved(c); }).catch(() => {}); }, [api]);
  if (!cfg) return null;
  const changed = ['still_enabled', 'still_hours', 'day_start', 'day_end', 'share_with_vets'].some(k => cfg[k] !== saved[k]);
  const save = async () => {
    try {
      const c = await api('PUT', '/collars/alert-settings', {
        still_enabled: cfg.still_enabled, still_hours: cfg.still_hours, day_start: cfg.day_start, day_end: cfg.day_end, share_with_vets: cfg.share_with_vets,
      });
      setCfg(c); setSaved(c); setMsg('Saved');
    } catch (e) { setMsg(e.message); }
  };
  return (
    <View style={st.card} testID="smart-alerts">
      <View style={st.row}><Activity size={15} color={COLORS.primary} /><Text style={st.cardTitle}>Smart alerts</Text><Text style={st.trial}>TRIAL</Text></View>
      <View style={[st.row, { marginTop: 10 }]}>
        <View style={{ flex: 1 }}>
          <Text style={st.bold}>Warn me when an animal hasn&apos;t moved</Text>
          <Text style={st.small}>Fewer than {cfg.steps_max} steps and staying in one place, in the daytime only. It may be sick, hurt, stuck or calving, or just resting.</Text>
        </View>
        <Switch value={!!cfg.still_enabled} onValueChange={v => setCfg({ ...cfg, still_enabled: v })} accessibilityLabel="Warn me when an animal hasn't moved" />
      </View>
      {cfg.still_enabled && (
        <View style={{ marginTop: 8 }}>
          <Text style={st.small}>After</Text>
          <View style={[st.row, { flexWrap: 'wrap' }]}>
            {cfg.hours_choices.map(h => (
              <TouchableOpacity key={h} onPress={() => setCfg({ ...cfg, still_hours: h })} style={[st.chip, cfg.still_hours === h && st.chipOn]}>
                <Text style={[st.chipText, cfg.still_hours === h && { color: '#fff' }]}>{h} hours</Text></TouchableOpacity>))}
          </View>
          <View style={[st.row, { marginTop: 6 }]}>
            <Text style={st.small}>Only between</Text>
            <TextInput style={st.time} value={cfg.day_start} onChangeText={t => setCfg({ ...cfg, day_start: t })} accessibilityLabel="Day starts" maxLength={5} />
            <Text style={st.small}>and</Text>
            <TextInput style={st.time} value={cfg.day_end} onChangeText={t => setCfg({ ...cfg, day_end: t })} accessibilityLabel="Day ends" maxLength={5} />
          </View>
        </View>
      )}
      <View style={[st.row, { marginTop: 12, paddingTop: 10, borderTopWidth: 1, borderTopColor: COLORS.border }]}>
        <View style={{ flex: 1 }}>
          <Text style={st.bold}>Share my collars with vets in my province</Text>
          <Text style={st.small}>Verified vets for your province see where your collared animals are, their battery and status, and get your &quot;hasn&apos;t moved&quot; warnings too.</Text>
        </View>
        <Switch value={!!cfg.share_with_vets} onValueChange={v => setCfg({ ...cfg, share_with_vets: v })} accessibilityLabel="Share my collars with vets in my province" />
      </View>
      {changed && <TouchableOpacity style={[st.btn, { marginTop: 10, alignSelf: 'flex-start' }]} onPress={save}><Text style={st.btnText}>Save</Text></TouchableOpacity>}
      {msg ? <Text style={[st.small, { marginTop: 6 }]}>{msg}</Text> : null}
    </View>
  );
}

function CollarCard({ c, presets, selected, onSelect, act }) {
  const color = c.stolen ? STATUS_COLOR.stolen : (STATUS_COLOR[c.status] || COLORS.muted);
  const low = c.battery_level === 'low' || c.battery_level === 'critical';
  const B = low ? BatteryLow : Battery;
  const name = c.animal_name || c.label || `Collar ${c.serial}`;
  return (
    <TouchableOpacity activeOpacity={0.9} onPress={onSelect} style={[st.card, selected && { borderColor: COLORS.primary, borderWidth: 2 }]} testID="collar-card">
      <View style={[st.row, { justifyContent: 'space-between' }]}>
        <View style={[st.row, { flex: 1 }]}>
          <View style={[st.dot, { backgroundColor: color }]} />
          <Text style={st.name} numberOfLines={1}>{name}</Text>
          {c.is_phone ? <Text style={st.phoneTag}>PHONE</Text> : null}
        </View>
        <View style={st.row}>
          <B size={16} color={low ? COLORS.danger : '#57633E'} />
          <Text style={[st.small, { marginTop: 0 }]}>{c.battery_pct != null ? `${c.battery_pct}%` : '–'}</Text>
        </View>
      </View>
      <Text style={st.small}>{STATUS[c.status] || c.status} · heard {c.seen_ago}{c.paddock_name ? ` · ${c.paddock_name}` : ''}</Text>
      <Text style={st.small}>{c.paused ? 'Paused: checks in every 12 hours' : (presets[c.preset]?.label || c.preset_label)}
        {c.pause_pending ? ' · pausing at next check-in' : ''}{c.resume_pending ? ' · resuming at next check-in' : ''}
        {c.live_left_min ? ` · live, ${c.live_left_min} min left` : c.live_requested ? ' · live tracking asked for' : ''}</Text>
      {c.stolen && <View style={[st.row, st.flag, { backgroundColor: COLORS.dangerBg }]}><ShieldAlert size={13} color={COLORS.danger} />
        <Text style={[st.flagText, { color: '#7F1D1D' }]}>Reported stolen: the police can follow it. Close the report on the animal&apos;s page.</Text></View>}
      {c.not_moving_since && <View style={[st.row, st.flag, { backgroundColor: COLORS.goldBg }]}><Activity size={13} color={COLORS.orange} />
        <Text style={st.flagText}>Hasn&apos;t moved since {c.not_moving_since}</Text></View>}
      {(c.alarms || []).filter(a => ALARM[a]).map(a => (
        <View key={a} style={[st.row, st.flag, { backgroundColor: COLORS.dangerBg }]}><AlertTriangle size={13} color={COLORS.danger} /><Text style={[st.flagText, { color: '#7F1D1D' }]}>{ALARM[a]}</Text></View>))}
      {c.is_phone && (
        <View style={[st.row, { flexWrap: 'wrap', marginTop: 10 }]}>
          <TouchableOpacity style={[st.act, { backgroundColor: COLORS.primary }]} onPress={() => act('phone', c)} testID="track-phone">
            <Smartphone size={13} color="#fff" /><Text style={[st.actText, { color: '#fff' }]}>Track with this phone</Text></TouchableOpacity>
          {selected && <TouchableOpacity style={st.act} onPress={() => act('remove', c)}><Trash2 size={13} color={COLORS.danger} /><Text style={[st.actText, { color: COLORS.danger }]}>Remove</Text></TouchableOpacity>}
        </View>
      )}
      {selected && !c.is_phone && (
        <View style={[st.row, { flexWrap: 'wrap', marginTop: 10 }]}>
          <TouchableOpacity style={st.act} onPress={() => act('locate', c)}><Search size={13} color={COLORS.primary} /><Text style={st.actText}>Find</Text></TouchableOpacity>
          {c.live_left_min || c.live_requested
            ? <TouchableOpacity style={st.act} onPress={() => act('stoplive', c)}><Radio size={13} color={COLORS.primary} /><Text style={st.actText}>Stop live</Text></TouchableOpacity>
            : <TouchableOpacity style={st.act} onPress={() => act('live', c)}><Radio size={13} color={COLORS.primary} /><Text style={st.actText}>Track live 30 min</Text></TouchableOpacity>}
          {!(c.stolen && !c.paused) && (c.paused || c.pause_pending
            ? <TouchableOpacity style={st.act} onPress={() => act('resume', c)}><Play size={13} color={COLORS.primary} /><Text style={st.actText}>Resume</Text></TouchableOpacity>
            : <TouchableOpacity style={st.act} onPress={() => act('pause', c)}><Pause size={13} color={COLORS.primary} /><Text style={st.actText}>Pause</Text></TouchableOpacity>)}
          {!c.paused && <TouchableOpacity style={st.act} onPress={() => act('speed', c)}><Settings2 size={13} color={COLORS.primary} /><Text style={st.actText}>Report speed</Text></TouchableOpacity>}
          {!c.stolen && <TouchableOpacity style={st.act} onPress={() => act('remove', c)}><Trash2 size={13} color={COLORS.danger} /><Text style={[st.actText, { color: COLORS.danger }]}>Remove</Text></TouchableOpacity>}
        </View>
      )}
    </TouchableOpacity>
  );
}

export default function CollarsScreen({ currentUser }) {
  const api = useApi(currentUser);
  const [data, setData] = useState(null);
  const [paddocks, setPaddocks] = useState([]);
  const [events, setEvents] = useState([]);
  const [animals, setAnimals] = useState([]);
  const [sel, setSel] = useState(null);
  const [track, setTrack] = useState([]);
  const [fit, setFit] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [toast, setToast] = useState('');
  const [claim, setClaim] = useState(null);
  const [scan, setScan] = useState(false);
  const [speedFor, setSpeedFor] = useState(null);
  const [editor, setEditor] = useState(null);
  const [liveOpen, setLiveOpen] = useState(false);
  const [phoneFor, setPhoneFor] = useState(null);   // phone tracker running on this phone

  const load = useCallback(async () => {
    try {
      const [c, p, e] = await Promise.all([api('GET', '/collars'), api('GET', '/paddocks'), api('GET', '/collar-events')]);
      setData(c); setPaddocks(p); setEvents(e.filter(x => !x.ack_at));
    } catch (err) { setToast(err.message); setData(d => d || { collars: [], presets: {} }); }
  }, [api]);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);
  useEffect(() => { authJson(currentUser, '/animals').then(r => r.ok && setAnimals(r.data)).catch(() => {}); }, [currentUser]);
  useEffect(() => {
    if (!sel) { setTrack([]); return; }
    api('GET', `/collars/${sel}/track?hours=24`).then(t => setTrack((t.points || t || []).map(x => [x.lat, x.lon]))).catch(() => setTrack([]));
  }, [sel, api, data]);

  const collars = useMemo(() => (data?.collars || []).filter(c => !c.is_demo)
    .map(c => ({ ...c, display_name: c.animal_name || c.label || c.serial })), [data]);
  const presets = data?.presets || {};

  const run = async (fn, ok) => { try { await fn(); if (ok) setToast(ok); await load(); } catch (e) { setToast(e.message); } };
  const act = (what, c) => {
    const who = c.animal_name ? ` on ${c.animal_name}` : '';
    if (what === 'locate') run(() => api('POST', `/collars/${c.id}/locate`), "Asked the collar where it is. You'll see it when it next checks in.");
    if (what === 'live') run(() => api('POST', `/collars/${c.id}/live`, { minutes: 30 }), 'Live tracking asked for. It starts when the collar next checks in.');
    if (what === 'stoplive') run(() => api('POST', `/collars/${c.id}/live`, { minutes: 0 }), 'Live tracking stopped');
    if (what === 'resume') run(() => api('POST', `/collars/${c.id}/pause`, { pause: false }), 'Resume sent. It resumes when the collar next checks in.');
    if (what === 'speed') setSpeedFor(c);
    if (what === 'phone') setPhoneFor(c);
    if (what === 'pause') ask(`Pause the collar${who}?`, "It checks in only every 12 hours to save battery, and you won't get fence warnings until you resume it.",
      () => run(() => api('POST', `/collars/${c.id}/pause`, { pause: true }), 'Pause sent. It pauses when the collar next checks in.'), 'Pause', false);
    if (what === 'remove') ask(`Remove collar ${c.serial}${who}?`,
      "It stops showing on your map and you won't get its warnings. You can add it back any time with the code on its sticker.",
      () => run(async () => { await api('POST', `/collars/${c.id}/unlink`); setSel(null); }, 'Collar removed'), 'Remove');
  };

  const saveClaim = async () => {
    try {
      const r = await api('POST', '/collars/claim', { code: claim.code, animal_id: claim.animal_id || null });
      setClaim(null); setSel(r.collar_id); setFit(Date.now()); await load();
      const sheet = await api('GET', `/collars/${r.collar_id}/setup`).catch(() => ({ connected: true }));
      setToast(!sheet.connected && !sheet.heard_before
        ? "Collar added. It hasn't reached PFUMA yet: switch it on outside, or finish its setup on the PFUMA website (Collars → Connect it)."
        : 'Collar linked to your farm ✅');
    } catch (e) {
      setToast(e.data?.can_set_up
        ? "That collar isn't set up for PFUMA yet. Set it up on the PFUMA website in Chrome (Collars → Add a collar → Connect it myself), or ask GRIWD."
        : e.message);
    }
  };

  const ack = (ids) => run(() => api('POST', '/collar-events/ack', ids ? { ids } : {}));
  if (!data) return <View style={st.center}><ActivityIndicator color={COLORS.primary} /></View>;

  return (
    <View style={{ flex: 1, backgroundColor: COLORS.bg }}>
      <View style={st.header}>
        <Text style={st.eyebrow}>GPS collars</Text>
        <Text style={st.title}>Collars</Text>
        <Text style={st.headSub}>{collars.length} collar{collars.length === 1 ? '' : 's'} · {paddocks.length} paddock{paddocks.length === 1 ? '' : 's'}</Text>
      </View>
      <ScrollView contentContainerStyle={{ padding: 16, paddingBottom: 90 }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} />}>
        {toast ? <TouchableOpacity style={st.toast} onPress={() => setToast('')}><Text style={st.toastText}>{toast}</Text></TouchableOpacity> : null}

        {events.length > 0 && (
          <View style={[st.card, { borderColor: '#E8A49E', backgroundColor: COLORS.dangerBg }]} testID="collar-warnings">
            <View style={[st.row, { justifyContent: 'space-between' }]}>
              <Text style={[st.cardTitle, { color: '#7F1D1D' }]}>{events.length} warning{events.length === 1 ? '' : 's'}</Text>
              <TouchableOpacity onPress={() => ack()}><Text style={st.link}>Mark all seen</Text></TouchableOpacity>
            </View>
            {events.slice(0, 6).map(e => (
              <TouchableOpacity key={e.id} style={st.event} onPress={() => { setSel(e.collar_id); ack([e.id]); }}>
                <Text style={st.bold}>{e.title}</Text>
                <Text style={st.small}>{e.ago}</Text>
              </TouchableOpacity>
            ))}
          </View>
        )}

        <CollarMap paddocks={paddocks} collars={collars} track={track} fit={fit} height={300} onSelect={(id) => setSel(id)} />
        <View style={[st.row, { marginTop: 10 }]}>
          <TouchableOpacity style={[st.btn, st.row, { flex: 1, justifyContent: 'center', backgroundColor: COLORS.text }]} onPress={() => setLiveOpen(true)} testID="open-live">
            <Radio size={14} color="#fff" /><Text style={st.btnText}>Live map</Text></TouchableOpacity>
          <TouchableOpacity style={[st.btn, st.row, { flex: 1, justifyContent: 'center' }]} testID="draw-paddock"
            onPress={() => setEditor({ name: paddocks.length ? `Paddock ${paddocks.length + 1}` : 'Home paddock', points: [], buffer_m: 15 })}>
            <Pencil size={14} color="#fff" /><Text style={st.btnText}>Draw a paddock</Text></TouchableOpacity>
        </View>
        {paddocks.length === 0 ? (
          <Text style={st.small}>Draw your paddock to get a warning when an animal goes past the fence.</Text>
        ) : (
          <View style={st.card} testID="paddock-list">
            <Text style={st.cardTitle}>Paddocks</Text>
            {paddocks.map(p => (
              <View key={p.id} style={[st.row, { justifyContent: 'space-between', marginTop: 8 }]}>
                <View style={{ flex: 1 }}>
                  <Text style={st.bold}>{p.name}</Text>
                  <Text style={[st.small, { marginTop: 0 }]}>{p.area_ha != null ? `${Number(p.area_ha).toFixed(1)} ha · ` : ''}{p.collar_count} collar{p.collar_count === 1 ? '' : 's'} · warns {p.buffer_m} m past the fence</Text>
                </View>
                <TouchableOpacity style={[st.btn, st.ghost, st.row]} onPress={() => setEditor({ id: p.id, name: p.name, points: p.polygon, buffer_m: p.buffer_m })}>
                  <Pencil size={12} color={COLORS.primary} /><Text style={[st.btnText, { color: COLORS.primary }]}>Edit</Text></TouchableOpacity>
              </View>
            ))}
          </View>
        )}

        <View style={[st.row, { marginTop: 14 }]}>
          <TouchableOpacity style={[st.btn, st.row, { flex: 1, justifyContent: 'center' }]} onPress={() => setClaim({ code: '', animal_id: null })}>
            <Plus size={14} color="#fff" /><Text style={st.btnText}>Add a collar</Text></TouchableOpacity>
          <TouchableOpacity style={[st.btn, st.row, { flex: 1, justifyContent: 'center', backgroundColor: COLORS.text }]} onPress={() => { setClaim({ code: '', animal_id: null }); setScan(true); }}>
            <QrCode size={14} color="#fff" /><Text style={st.btnText}>Scan QR</Text></TouchableOpacity>
        </View>
        <TouchableOpacity style={[st.btn, st.ghost, st.row, { justifyContent: 'center', marginTop: 8 }]} testID="add-phone"
          onPress={() => run(async () => { const r = await api('POST', '/collars/phone', {}); setSel(r.collar_id); },
            'Phone tracker added. Press "Track with this phone" on its card.')}>
          <Smartphone size={14} color={COLORS.primary} /><Text style={[st.btnText, { color: COLORS.primary }]}>Use this phone as a tracker</Text></TouchableOpacity>

        {claim && (
          <View style={st.card} testID="add-collar">
            <Text style={st.cardTitle}>Add a collar</Text>
            <Text style={st.small}>Type the PF- code on the sticker (or scan its QR), or the serial on the collar&apos;s label.</Text>
            <TextInput style={[st.input, { marginTop: 8 }]} value={claim.code} autoCapitalize="characters" placeholder="e.g. PF-AB3K-9XQ2"
              placeholderTextColor={COLORS.muted} onChangeText={t => setClaim({ ...claim, code: t })} accessibilityLabel="Collar code" />
            <Text style={[st.bold, { marginTop: 10 }]}>Which animal wears it?</Text>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginTop: 6 }}>
              <TouchableOpacity onPress={() => setClaim({ ...claim, animal_id: null })} style={[st.chip, !claim.animal_id && st.chipOn]}>
                <Text style={[st.chipText, !claim.animal_id && { color: '#fff' }]}>Later</Text></TouchableOpacity>
              {animals.filter(a => !a.collar).map(a => (
                <TouchableOpacity key={a.id} onPress={() => setClaim({ ...claim, animal_id: a.id })} style={[st.chip, claim.animal_id === a.id && st.chipOn, { marginLeft: 6 }]}>
                  <Text style={[st.chipText, claim.animal_id === a.id && { color: '#fff' }]}>{a.name}</Text></TouchableOpacity>))}
            </ScrollView>
            <View style={[st.row, { marginTop: 10 }]}>
              <TouchableOpacity style={st.btn} onPress={saveClaim} disabled={!claim.code.trim()}><Text style={st.btnText}>Add to my farm</Text></TouchableOpacity>
              <TouchableOpacity style={[st.btn, st.ghost]} onPress={() => setClaim(null)}><Text style={[st.btnText, { color: COLORS.muted }]}>Cancel</Text></TouchableOpacity>
            </View>
          </View>
        )}

        {collars.length === 0 ? (
          <View style={st.card}><Text style={st.small}>No collars yet. Add one with the code on its sticker.</Text></View>
        ) : collars.map(c => (
          <CollarCard key={c.id} c={c} presets={presets} selected={sel === c.id} act={act}
            onSelect={() => { setSel(sel === c.id ? null : c.id); if (sel !== c.id) setFit(`c${c.id}`); }} />
        ))}

        <SmartAlerts api={api} />
        <Text style={[st.small, { marginTop: 14, textAlign: 'center' }]}>Setting up a new collar over Bluetooth is on the PFUMA website.</Text>
      </ScrollView>

      {editor && (
        <PaddockEditor api={api} start={editor} collars={collars} others={paddocks.filter(p => p.id !== editor.id)}
          onClose={() => setEditor(null)} onSaved={async (m) => { setEditor(null); setToast(m); await load(); setFit(Date.now()); }} />
      )}
      {liveOpen && <LiveMap api={api} paddocks={paddocks} onClose={() => { setLiveOpen(false); load(); }} />}
      {phoneFor && <PhoneTracker collar={phoneFor} api={api} onClose={() => { setPhoneFor(null); load(); }} />}
      {scan && <Scanner onClose={() => setScan(false)} onCode={(code) => { setScan(false); setClaim(c => ({ ...(c || {}), code })); }} />}
      {speedFor && (
        <Modal transparent animationType="fade" visible onRequestClose={() => setSpeedFor(null)}>
          <View style={st.overlay}>
            <View style={[st.card, { width: '88%' }]}>
              <Text style={st.cardTitle}>How often should {speedFor.animal_name || 'it'} report?</Text>
              {Object.entries(presets).filter(([k, p]) => !p.hidden && k !== 'demo').map(([k, p]) => (
                <TouchableOpacity key={k} style={[st.preset, speedFor.preset === k && { borderColor: COLORS.primary, backgroundColor: COLORS.light }]}
                  onPress={() => { const c = speedFor; setSpeedFor(null); run(() => api('PATCH', `/collars/${c.id}`, { preset: k }), 'Saved. The collar changes at its next check-in.'); }}>
                  <Text style={st.bold}>{p.label}</Text><Text style={st.small}>Battery lasts {p.battery}</Text>
                </TouchableOpacity>
              ))}
              <TouchableOpacity onPress={() => setSpeedFor(null)} style={{ marginTop: 8, alignSelf: 'center' }}><Text style={st.link}>Cancel</Text></TouchableOpacity>
            </View>
          </View>
        </Modal>
      )}
    </View>
  );
}

const st = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: COLORS.bg },
  header: { backgroundColor: COLORS.primary, paddingHorizontal: 20, paddingTop: 52, paddingBottom: 18 },
  eyebrow: { color: 'rgba(255,255,255,0.7)', fontSize: 10, fontFamily: FONTS.extrabold, textTransform: 'uppercase', letterSpacing: 2 },
  title: { color: '#fff', fontSize: 24, fontFamily: FONTS.extrabold, marginTop: 2 },
  headSub: { color: 'rgba(255,255,255,0.8)', fontSize: 12, fontFamily: FONTS.semibold, marginTop: 2 },
  card: { backgroundColor: COLORS.card, borderRadius: 16, padding: 14, marginTop: 12, borderWidth: 1, borderColor: COLORS.border },
  cardTitle: { fontSize: 14, fontFamily: FONTS.extrabold, color: COLORS.text },
  trial: { fontSize: 9, fontFamily: FONTS.extrabold, color: COLORS.orange, backgroundColor: COLORS.orangeBg, borderRadius: 4, paddingHorizontal: 5, paddingVertical: 1 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  name: { fontSize: 15, fontFamily: FONTS.extrabold, color: COLORS.text, flexShrink: 1 },
  phoneTag: { marginLeft: 6, fontSize: 10, fontFamily: FONTS.bold, color: '#0369A1', backgroundColor: '#E0F2FE', borderRadius: 4, paddingHorizontal: 5, paddingVertical: 1, overflow: 'hidden' },
  dot: { width: 12, height: 12, borderRadius: 6, borderWidth: 2, borderColor: '#fff' },
  bold: { fontSize: 12.5, fontFamily: FONTS.bold, color: COLORS.text },
  small: { fontSize: 11.5, color: COLORS.muted, marginTop: 3, fontFamily: FONTS.regular },
  link: { fontSize: 12, fontFamily: FONTS.bold, color: COLORS.primary },
  flag: { marginTop: 6, borderRadius: 8, paddingHorizontal: 8, paddingVertical: 5 },
  flagText: { fontSize: 11.5, fontFamily: FONTS.semibold, color: COLORS.text, flex: 1 },
  act: { flexDirection: 'row', alignItems: 'center', gap: 4, borderWidth: 1, borderColor: COLORS.border, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 6 },
  actText: { fontSize: 11.5, fontFamily: FONTS.bold, color: COLORS.primary },
  btn: { backgroundColor: COLORS.primary, paddingHorizontal: 14, paddingVertical: 11, borderRadius: 12, alignItems: 'center' },
  ghost: { backgroundColor: '#fff', borderWidth: 1.5, borderColor: COLORS.border },
  btnText: { color: '#fff', fontSize: 11.5, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999, borderWidth: 1, borderColor: COLORS.border, backgroundColor: '#fff' },
  chipOn: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  chipText: { fontSize: 12, fontFamily: FONTS.semibold, color: COLORS.text },
  input: { borderWidth: 1, borderColor: COLORS.border, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 9, fontSize: 14, color: COLORS.text, backgroundColor: '#fff' },
  time: { borderWidth: 1, borderColor: COLORS.border, borderRadius: 8, paddingHorizontal: 8, paddingVertical: 5, width: 64, textAlign: 'center', color: COLORS.text, backgroundColor: '#fff' },
  event: { borderTopWidth: 1, borderTopColor: '#F0CFCB', paddingTop: 6, marginTop: 6 },
  toast: { backgroundColor: COLORS.text, borderRadius: 12, padding: 12, marginBottom: 10 },
  toastText: { color: '#fff', fontSize: 12.5, fontFamily: FONTS.semibold },
  overlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.45)', alignItems: 'center', justifyContent: 'center' },
  preset: { borderWidth: 1.5, borderColor: COLORS.border, borderRadius: 12, padding: 10, marginTop: 8 },
  scanHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', padding: 16 },
  scanTitle: { color: '#fff', fontSize: 15, fontFamily: FONTS.bold },
});
