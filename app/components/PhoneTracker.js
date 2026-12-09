// "Track with this phone": the phone stands in for a GA5067 collar. It reads
// its own GPS and posts each fix to /collars/<id>/phone-fix; the server turns
// it into the collar's own message, so the farmer's live map, fence check and
// alerts behave exactly as for a collar. Same rules as the website's version
// (src/components/Collars/PhoneTracker.jsx). Foreground only: keep this open.
import React, { useEffect, useRef, useState } from 'react';
import { View, Text, TouchableOpacity, Modal, StyleSheet } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import * as Location from 'expo-location';
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { Smartphone, X } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';

const MIN_GAP_MS = 3000;
const STILL_SEND_MS = 15000;
const MIN_MOVE_M = 2;
const KEEP_AWAKE_TAG = 'pfuma-phone-tracker';

const metres = (a, b) => {
  const k = Math.cos(a.lat * Math.PI / 180);
  return Math.hypot((b.lon - a.lon) * 111320 * k, (b.lat - a.lat) * 110540);
};
const ZONE = { in: 'Inside the paddock', edge: 'At the fence line', out: 'OUTSIDE the paddock' };

export default function PhoneTracker({ collar, api, onClose }) {
  const [on, setOn] = useState(false);
  const [fix, setFix] = useState(null);
  const [reply, setReply] = useState(null);
  const [sent, setSent] = useState(0);
  const [err, setErr] = useState('');
  const sub = useRef(null);
  const last = useRef({ t: 0, pos: null });
  const sending = useRef(false);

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
        lat: pos.lat, lon: pos.lon, accuracy_m: p.coords.accuracy, speed_mps: p.coords.speed, heading: p.coords.heading,
      });
      setReply(r); setErr('');
      if (r.used) setSent(n => n + 1);
    } catch (e) { setErr(e.message); }
    finally { sending.current = false; }
  };

  const start = async () => {
    setErr('');
    try {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (perm.status !== 'granted') { setErr('Allow location for PFUMA in your phone settings, then press Start again.'); return; }
      sub.current = await Location.watchPositionAsync(
        { accuracy: Location.Accuracy.BestForNavigation, timeInterval: 2000, distanceInterval: 0 },
        (p) => { setFix({ acc: p.coords.accuracy, at: new Date() }); send(p); },
      );
      activateKeepAwakeAsync(KEEP_AWAKE_TAG).catch(() => {});
      setOn(true);
    } catch (e) { setErr('Can\'t read the GPS: ' + e.message); }
  };

  const stop = () => {
    sub.current?.remove?.();
    sub.current = null;
    deactivateKeepAwake(KEEP_AWAKE_TAG).catch(() => {});
    setOn(false);
  };

  useEffect(() => () => stop(), []); // eslint-disable-line react-hooks/exhaustive-deps

  const zone = !reply?.used ? null
    : reply.zone !== 'out' && reply.dist_m != null && reply.dist_m < 0 ? 'edge' : reply.zone;
  const out = zone === 'out';
  const name = collar.animal_name || collar.label || collar.serial;

  return (
    <Modal visible animationType="slide" onRequestClose={() => { stop(); onClose(); }}>
      <SafeAreaView style={{ flex: 1, backgroundColor: COLORS.bg }} testID="phone-tracker">
        <View style={s.head}>
          <View style={s.row}><Smartphone size={18} color={COLORS.primary} /><Text style={s.title} numberOfLines={1}>{name}: track with this phone</Text></View>
          <TouchableOpacity onPress={() => { stop(); onClose(); }} accessibilityLabel="Close"><X size={22} color={COLORS.text} /></TouchableOpacity>
        </View>
        <View style={{ padding: 16, gap: 12 }}>
          {!on && <Text style={s.p}>Carry this phone the way the collar would be carried. PFUMA reads its GPS every few seconds and shows it on the
            Live map, with the same paddock warnings as a collar. Keep this screen open.</Text>}
          <View style={[s.zone, out ? s.zoneOut : zone === 'in' ? s.zoneIn : null]}>
            <Text style={[s.zoneText, { color: out ? COLORS.danger : zone === 'in' ? '#166534' : COLORS.text }]} testID="phone-zone">
              {!on ? 'Not tracking' : zone ? ZONE[zone] : reply && !reply.paddock ? 'Tracking (no paddock chosen)' : 'Tracking…'}</Text>
            {reply?.used && reply.dist_m != null && (
              <Text style={s.p}>{reply.dist_m >= 0 ? `${Math.round(reply.dist_m)} m inside the fence` : `${Math.abs(Math.round(reply.dist_m))} m past the fence`}</Text>)}
            {reply && !reply.used ? <Text style={[s.p, { color: COLORS.orange }]}>{reply.reason}</Text> : null}
          </View>
          <View style={[s.row, { gap: 8 }]}>
            <View style={s.stat}><Text style={s.statLabel}>GPS accuracy</Text><Text style={s.statVal}>{fix ? `± ${Math.round(fix.acc)} m` : '—'}</Text></View>
            <View style={s.stat}><Text style={s.statLabel}>Positions sent</Text><Text style={s.statVal} testID="phone-sent">{sent}</Text></View>
          </View>
          <View style={s.stat}><Text style={s.statLabel}>Last reading</Text><Text style={s.statVal}>{fix ? fix.at.toLocaleTimeString() : '—'}</Text></View>
          {err ? <Text style={s.err}>{err}</Text> : null}
          {!collar.paddock_id && <Text style={s.warn}>Choose a paddock for this tracker first, or there&apos;s no fence to check against.</Text>}
          <TouchableOpacity style={[s.btn, on && { backgroundColor: COLORS.text }]} onPress={on ? stop : start} testID="phone-start">
            <Text style={s.btnText}>{on ? 'Stop tracking' : 'Start tracking'}</Text></TouchableOpacity>
        </View>
      </SafeAreaView>
    </Modal>
  );
}

const s = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', padding: 16, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  row: { flexDirection: 'row', alignItems: 'center', gap: 6, flexShrink: 1 },
  title: { fontFamily: FONTS.bold, fontSize: 16, color: COLORS.text, flexShrink: 1 },
  p: { fontFamily: FONTS.regular, fontSize: 14, color: COLORS.text, marginTop: 4 },
  zone: { borderRadius: 14, padding: 18, alignItems: 'center', backgroundColor: '#F5EFE6', borderWidth: 1, borderColor: COLORS.border },
  zoneIn: { backgroundColor: '#F0FDF4', borderColor: '#BBF7D0' },
  zoneOut: { backgroundColor: COLORS.dangerBg, borderColor: '#FCA5A5' },
  zoneText: { fontFamily: FONTS.bold, fontSize: 22 },
  stat: { flex: 1, backgroundColor: '#fff', borderRadius: 10, padding: 10, borderWidth: 1, borderColor: COLORS.border },
  statLabel: { fontFamily: FONTS.regular, fontSize: 12, color: COLORS.muted },
  statVal: { fontFamily: FONTS.bold, fontSize: 16, color: COLORS.text, marginTop: 2 },
  err: { fontFamily: FONTS.regular, fontSize: 13, color: COLORS.danger, backgroundColor: COLORS.dangerBg, padding: 10, borderRadius: 8 },
  warn: { fontFamily: FONTS.regular, fontSize: 13, color: '#92400E', backgroundColor: '#FFFBEB', padding: 10, borderRadius: 8 },
  btn: { backgroundColor: COLORS.primary, borderRadius: 12, paddingVertical: 14, alignItems: 'center' },
  btnText: { fontFamily: FONTS.bold, fontSize: 16, color: '#fff' },
});
