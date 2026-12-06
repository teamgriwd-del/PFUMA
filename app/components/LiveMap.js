// Live map on the phone, like the website's live board (GET /collars/live):
// every collared animal on the satellite map with its recent trail, refreshed
// every 3 seconds while this screen is open, plus fence distance, speed and
// how far it last moved. Tap an animal to centre on it; "Follow" keeps it centred.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet, Modal, ScrollView } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { X, Radio } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import CollarMap, { STATUS_COLOR } from './CollarMap';

const WINDOWS = [{ m: 60, label: '1 hour' }, { m: 360, label: '6 hours' }, { m: 1440, label: '24 hours' }];
const TRAIL_COLORS = ['#2563EB', '#9333EA', '#0891B2', '#DB2777', '#4F46E5', '#0D9488'];
const STATUS = { inside: 'Inside', edge: 'Near the fence', outside: 'Outside', quiet: 'No update', waiting: 'Waiting', no_paddock: 'No paddock', paused: 'Paused' };
const fence = (c) => {
  if (c.last_dist_m == null) return c.paddock_id ? '' : 'No paddock chosen';
  const d = Number(c.last_dist_m);
  return d >= 0 ? `${d.toFixed(1)} m inside the fence` : `${Math.abs(d).toFixed(1)} m outside the fence`;
};

export default function LiveMap({ api, paddocks, onClose, everyMs = 3000 }) {
  const [data, setData] = useState(null);
  const [minutes, setMinutes] = useState(60);
  const [err, setErr] = useState('');
  const [sel, setSel] = useState(null);
  const [follow, setFollow] = useState(false);
  const [fit, setFit] = useState('live');
  const load = useCallback(async () => {
    try { setData(await api('GET', `/collars/live?minutes=${minutes}`)); setErr(''); }
    catch (e) { setErr(e.message || 'Could not reach PFUMA'); }
  }, [api, minutes]);
  useEffect(() => { load(); const t = setInterval(load, everyMs); return () => clearInterval(t); }, [load, everyMs]);

  const collars = useMemo(() => (data?.collars || []).filter(c => !c.is_demo)
    .map(c => ({ ...c, display_name: c.animal_name || c.label || c.serial })), [data]);
  const trails = useMemo(() => {
    const out = {};
    collars.forEach(c => { const t = data?.trails?.[String(c.id)]; if (t && t.length) out[c.id] = t.map(p => [p[0], p[1]]); });
    return out;
  }, [collars, data]);
  const focus = collars.find(c => c.id === sel && c.last_lat != null);
  // Follow: re-centre on the animal at each new position.
  const goto = useMemo(() => (focus && follow
    ? { key: `${focus.id}:${focus.last_lat}:${focus.last_lon}`, lat: +focus.last_lat, lon: +focus.last_lon, zoom: 18 } : null),
  [focus, follow]);
  const [jump, setJump] = useState(null);
  const pick = (c) => {
    setSel(c.id);
    if (c.last_lat != null) setJump({ key: Date.now(), lat: +c.last_lat, lon: +c.last_lon, zoom: 18 });
  };
  const live = collars.filter(c => c.live_left_min).length;

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={{ flex: 1, backgroundColor: COLORS.bg }} testID="live-map">
        <View style={s.head}>
          <View style={{ flex: 1 }}>
            <Text style={s.title}>Live map</Text>
            <Text style={s.small}>{collars.length} animal{collars.length === 1 ? '' : 's'}{live ? ` · ${live} on live tracking` : ''} · updates every {Math.round(everyMs / 1000)} s</Text>
          </View>
          <TouchableOpacity onPress={onClose} accessibilityLabel="Close live map"><X size={22} color={COLORS.text} /></TouchableOpacity>
        </View>
        <View style={{ paddingHorizontal: 12, paddingTop: 10 }}>
          <CollarMap paddocks={paddocks} collars={collars} trails={trails} goto={goto || jump} fit={fit} height={360}
            onSelect={(id) => { const c = collars.find(x => x.id === id); if (c) pick(c); }} />
          <View style={[s.row, { marginTop: 8 }]}>
            {WINDOWS.map(w => (
              <TouchableOpacity key={w.m} style={[s.chip, minutes === w.m && s.chipOn]} onPress={() => setMinutes(w.m)}>
                <Text style={[s.chipText, minutes === w.m && { color: '#fff' }]}>{w.label}</Text></TouchableOpacity>))}
            <TouchableOpacity style={[s.chip, follow && s.chipOn]} disabled={!sel} onPress={() => setFollow(f => !f)}>
              <Text style={[s.chipText, follow && { color: '#fff' }, !sel && { opacity: 0.4 }]}>Follow</Text></TouchableOpacity>
            <TouchableOpacity style={s.chip} onPress={() => { setFollow(false); setSel(null); setFit(`all${Date.now()}`); }}>
              <Text style={s.chipText}>Show all</Text></TouchableOpacity>
          </View>
          {err ? <Text style={[s.small, { color: COLORS.danger }]}>{err}</Text> : null}
        </View>
        <ScrollView contentContainerStyle={{ padding: 12, paddingBottom: 30 }}>
          {collars.length === 0 && <Text style={s.small}>No collars on your farm yet.</Text>}
          {collars.map((c, i) => (
            <TouchableOpacity key={c.id} style={[s.card, sel === c.id && { borderColor: COLORS.primary }]} onPress={() => pick(c)} testID={`live-${c.id}`}>
              <View style={s.row}>
                <View style={[s.dot, { backgroundColor: STATUS_COLOR[c.status] || '#78716C' }]} />
                <Text style={[s.bold, { flex: 1 }]}>{c.display_name}</Text>
                <View style={[s.swatch, { backgroundColor: TRAIL_COLORS[Object.keys(trails).indexOf(String(c.id)) % TRAIL_COLORS.length] || COLORS.border }]} />
                {c.live_left_min ? <View style={s.row}><Radio size={12} color={COLORS.primary} /><Text style={s.live}>LIVE</Text></View> : null}
              </View>
              <Text style={s.small}>{STATUS[c.status] || c.status} · heard {c.seen_ago}{fence(c) ? ` · ${fence(c)}` : ''}</Text>
              <Text style={s.small}>
                {c.speed_kmh != null ? `${Number(c.speed_kmh).toFixed(1)} km/h` : 'Speed not known'}
                {c.moved_m != null ? ` · moved ${c.moved_m} m since the last update` : ''}
                {c.battery_pct != null ? ` · battery ${c.battery_pct}%` : ''}</Text>
            </TouchableOpacity>
          ))}
          <Text style={[s.small, { textAlign: 'center', marginTop: 8 }]}>
            Collars report every few minutes. For a position every few seconds, use Track live on the animal&apos;s collar.</Text>
        </ScrollView>
      </SafeAreaView>
    </Modal>
  );
}

const s = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', padding: 14, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  title: { fontSize: 17, fontFamily: FONTS.extrabold, color: COLORS.text },
  small: { fontSize: 12, color: COLORS.muted, fontFamily: FONTS.regular, marginTop: 3 },
  bold: { fontSize: 14, fontFamily: FONTS.bold, color: COLORS.text },
  row: { flexDirection: 'row', alignItems: 'center', gap: 6, flexWrap: 'wrap' },
  chip: { paddingHorizontal: 11, paddingVertical: 6, borderRadius: 99, borderWidth: 1, borderColor: COLORS.border, backgroundColor: '#fff' },
  chipOn: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  chipText: { fontSize: 12, fontFamily: FONTS.bold, color: COLORS.text },
  card: { backgroundColor: '#fff', borderRadius: 12, padding: 12, marginBottom: 8, borderWidth: 1.5, borderColor: COLORS.border },
  dot: { width: 12, height: 12, borderRadius: 6 },
  swatch: { width: 18, height: 4, borderRadius: 2 },
  live: { fontSize: 11, fontFamily: FONTS.extrabold, color: COLORS.primary },
});
