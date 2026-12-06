// Draw or edit a paddock on the phone, same API and rules as the website
// (backend/collars.py /paddocks): tap the corners on the satellite map (zoomed
// in to 15+), drag to fix one, or walk the fence and add the corner where you
// stand (expo-location, foreground only, asked for when that button is used).
import React, { useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, Modal, ScrollView, ActivityIndicator, Platform } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import * as Location from 'expo-location';
import { X, Undo2, Search, Crosshair, LocateFixed, Trash2, Minus, Plus } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import CollarMap from './CollarMap';
import ask from './ask';

// Same place search as the website (OpenStreetMap, Zimbabwe only).
async function findPlaces(q) {
  // OpenStreetMap asks apps to name themselves; a browser sets its own User-Agent.
  const headers = Platform.OS === 'web' ? {} : { 'User-Agent': 'PFUMA-INOTHO-app/1.2' };
  const r = await fetch(`https://nominatim.openstreetmap.org/search?format=jsonv2&countrycodes=zw&limit=6&accept-language=en&q=${encodeURIComponent(q)}`, { headers });
  if (!r.ok) throw new Error('search failed');
  return (await r.json()).map(x => ({
    name: x.display_name.replace(/, Zimbabwe$/, ''), lat: +x.lat, lon: +x.lon,
    zoom: x.place_rank >= 26 ? 18 : x.place_rank >= 19 ? 16 : x.place_rank >= 16 ? 14 : 12,
  }));
}

// Area on the ground, as on the website (equirectangular, fine for a paddock).
export function areaHa(pts) {
  if (pts.length < 3) return 0;
  const lat0 = pts.reduce((s, p) => s + p[0], 0) / pts.length * Math.PI / 180;
  const xy = pts.map(([la, lo]) => [lo * Math.PI / 180 * 6371000 * Math.cos(lat0), la * Math.PI / 180 * 6371000]);
  let a = 0;
  for (let i = 0; i < xy.length; i++) { const [x1, y1] = xy[i]; const [x2, y2] = xy[(i + 1) % xy.length]; a += x1 * y2 - x2 * y1; }
  return Math.abs(a) / 2 / 10000;
}

async function hereNow() {
  const p = await Location.requestForegroundPermissionsAsync();
  if (p.status !== 'granted') throw new Error('Allow location for PFUMA in your phone settings, then try again.');
  // A fresh fix every time (maximumAge 0 stops the browser build reusing the last one).
  const pos = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Highest, maximumAge: 0 });
  return { lat: +pos.coords.latitude.toFixed(7), lon: +pos.coords.longitude.toFixed(7), acc: pos.coords.accuracy };
}

export default function PaddockEditor({ api, start, others, collars, onClose, onSaved }) {
  const [ed, setEd] = useState(start);   // {id?, name, points, buffer_m}
  const [q, setQ] = useState('');
  const [places, setPlaces] = useState(null);
  const [goto, setGoto] = useState(null);
  const [me, setMe] = useState(null);
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const pts = ed.points;
  const set = (patch) => setEd(e => ({ ...e, ...patch }));

  const search = async () => {
    if (!q.trim()) return;
    setPlaces('loading');
    try {
      const f = await findPlaces(q.trim());
      if (f.length === 1) { setGoto({ key: Date.now(), ...f[0] }); setPlaces(null); } else setPlaces(f);
    } catch { setPlaces(null); setMsg("Couldn't search right now. Zoom the map by hand instead."); }
  };
  const locate = async (addCorner) => {
    setMsg('Finding where you are…');
    try {
      const h = await hereNow();
      setMe([h.lat, h.lon]);
      const last = pts[pts.length - 1];
      const near = last && Math.hypot((h.lat - last[0]) * 111320, (h.lon - last[1]) * 111320 * Math.cos(h.lat * Math.PI / 180)) < 2;
      if (addCorner && near) { setMsg('That is the same spot as your last corner. Walk to the next corner of the fence, then press again.'); return; }
      if (addCorner) set({ points: [...pts, [h.lat, h.lon]] });
      setGoto({ key: Date.now(), lat: h.lat, lon: h.lon, zoom: 18 });
      setMsg(addCorner ? `Corner ${pts.length + 1} added where you stand (accurate to about ${Math.round(h.acc || 10)} m).` : '');
    } catch (e) { setMsg(e.message || "Couldn't find where you are. Make sure location is on."); }
  };
  const save = async () => {
    setBusy(true); setMsg('');
    try {
      const body = { name: ed.name, polygon: pts, buffer_m: ed.buffer_m };
      if (ed.id) await api('PATCH', `/paddocks/${ed.id}`, body); else await api('POST', '/paddocks', body);
      onSaved(`${ed.name} saved ✅`);
    } catch (e) { setMsg(e.message); } finally { setBusy(false); }
  };
  const remove = () => ask(`Delete ${ed.name}?`, 'Collars in it stop getting fence warnings until you put them in another paddock.',
    async () => { try { await api('DELETE', `/paddocks/${ed.id}`); onSaved('Paddock deleted'); } catch (e) { setMsg(e.message); } }, 'Delete');

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={{ flex: 1, backgroundColor: COLORS.bg }}>
        <View style={s.head}>
          <Text style={s.title}>{ed.id ? `Edit ${ed.name}` : 'Draw your paddock'}</Text>
          <TouchableOpacity onPress={onClose} accessibilityLabel="Close"><X size={22} color={COLORS.text} /></TouchableOpacity>
        </View>
        <ScrollView contentContainerStyle={{ padding: 14, paddingBottom: 40 }} keyboardShouldPersistTaps="handled">
          <Text style={s.small}>1. Find your farm: search a nearby town, village or school, then zoom in with + until you see your fence.</Text>
          <Text style={s.small}>2. Tap each corner of the paddock, going round the fence in order. Drag a corner to move it.</Text>
          <View style={[s.row, { marginTop: 8 }]}>
            <TextInput style={[s.input, { flex: 1 }]} value={q} onChangeText={setQ} onSubmitEditing={search} returnKeyType="search"
              placeholder="e.g. Marondera or Wedza" placeholderTextColor={COLORS.muted} accessibilityLabel="Search for a place" />
            <TouchableOpacity style={s.btn} onPress={search}><Search size={14} color="#fff" /><Text style={s.btnText}>Find</Text></TouchableOpacity>
          </View>
          {places === 'loading' && <ActivityIndicator color={COLORS.primary} style={{ marginTop: 6 }} />}
          {Array.isArray(places) && (
            <View style={s.places}>
              {places.length === 0 && <Text style={s.small}>No places found. Try a nearby town, or zoom the map by hand.</Text>}
              {places.map((p, i) => (
                <TouchableOpacity key={i} style={s.place} onPress={() => { setGoto({ key: Date.now(), ...p }); setPlaces(null); }}>
                  <Text style={s.placeText}>{p.name}</Text></TouchableOpacity>))}
            </View>
          )}
          <View style={{ marginTop: 10 }}>
            <CollarMap paddocks={others} collars={collars} me={me} goto={goto} fit="editor" height={380}
              draw={{ points: pts, onChange: (fn) => setEd(e => ({ ...e, points: fn(e.points) })),
                onTooFar: () => setMsg('Zoom in closer to your farm first (press + on the map), so each corner lands in the right place.') }} />
          </View>
          <View style={[s.row, { marginTop: 8, flexWrap: 'wrap' }]}>
            <TouchableOpacity style={[s.btn, s.ghost]} disabled={!pts.length} onPress={() => set({ points: pts.slice(0, -1) })}>
              <Undo2 size={13} color={COLORS.primary} /><Text style={[s.btnText, s.ghostText]}>Undo corner</Text></TouchableOpacity>
            <TouchableOpacity style={[s.btn, s.ghost]} disabled={!pts.length} onPress={() => set({ points: [] })}>
              <Text style={[s.btnText, s.ghostText]}>Start again</Text></TouchableOpacity>
          </View>
          <View style={s.box}>
            <Text style={s.bold}>Standing at the fence?</Text>
            <Text style={s.small}>Walk round the paddock and add each corner from where you stand.</Text>
            <View style={[s.row, { marginTop: 6, flexWrap: 'wrap' }]}>
              <TouchableOpacity style={s.btn} onPress={() => locate(true)}><Crosshair size={13} color="#fff" /><Text style={s.btnText}>Corner where I stand</Text></TouchableOpacity>
              <TouchableOpacity style={[s.btn, s.ghost]} onPress={() => locate(false)}><LocateFixed size={13} color={COLORS.primary} /><Text style={[s.btnText, s.ghostText]}>Show where I am</Text></TouchableOpacity>
            </View>
          </View>
          <Text style={[s.bold, { marginTop: 10 }]} testID="corner-count">
            {pts.length < 3 ? `${pts.length} corner${pts.length === 1 ? '' : 's'}. Tap at least ${3 - pts.length} more on the map.`
              : `${pts.length} corners · about ${areaHa(pts).toFixed(1)} hectares`}</Text>
          {msg ? <Text style={[s.small, { color: COLORS.text, fontFamily: FONTS.bold }]}>{msg}</Text> : null}
          <Text style={[s.bold, { marginTop: 12 }]}>Paddock name</Text>
          <TextInput style={[s.input, { marginTop: 4 }]} value={ed.name} maxLength={80} onChangeText={t => set({ name: t })} accessibilityLabel="Paddock name" />
          <Text style={[s.bold, { marginTop: 12 }]}>Warn me when an animal is {ed.buffer_m} m past the fence</Text>
          <Text style={s.small}>Location is only accurate to about 10 m, so a small gap stops false alarms when animals graze along the fence.</Text>
          <View style={[s.row, { marginTop: 6 }]}>
            <TouchableOpacity style={s.step} onPress={() => set({ buffer_m: Math.max(10, ed.buffer_m - 5) })} accessibilityLabel="Less"><Minus size={16} color={COLORS.primary} /></TouchableOpacity>
            <Text style={[s.bold, { minWidth: 60, textAlign: 'center' }]}>{ed.buffer_m} m</Text>
            <TouchableOpacity style={s.step} onPress={() => set({ buffer_m: Math.min(100, ed.buffer_m + 5) })} accessibilityLabel="More"><Plus size={16} color={COLORS.primary} /></TouchableOpacity>
          </View>
          <View style={[s.row, { marginTop: 16, justifyContent: 'space-between' }]}>
            {ed.id ? <TouchableOpacity style={[s.btn, s.ghost, { borderColor: COLORS.danger }]} onPress={remove}>
              <Trash2 size={13} color={COLORS.danger} /><Text style={[s.btnText, { color: COLORS.danger }]}>Delete</Text></TouchableOpacity> : <View />}
            <TouchableOpacity style={[s.btn, { paddingHorizontal: 20 }, (pts.length < 3 || busy) && { opacity: 0.5 }]} disabled={pts.length < 3 || busy} onPress={save}>
              <Text style={s.btnText}>{busy ? 'Saving…' : 'Save paddock'}</Text></TouchableOpacity>
          </View>
        </ScrollView>
      </SafeAreaView>
    </Modal>
  );
}

const s = StyleSheet.create({
  head: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', padding: 14, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  title: { fontSize: 17, fontFamily: FONTS.extrabold, color: COLORS.text },
  small: { fontSize: 12, color: COLORS.muted, fontFamily: FONTS.regular, marginTop: 3 },
  bold: { fontSize: 13, fontFamily: FONTS.bold, color: COLORS.text },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: COLORS.border, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 9, fontFamily: FONTS.regular, color: COLORS.text },
  btn: { flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: COLORS.primary, paddingHorizontal: 12, paddingVertical: 10, borderRadius: 10 },
  btnText: { color: '#fff', fontSize: 11.5, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
  ghost: { backgroundColor: '#fff', borderWidth: 1.5, borderColor: COLORS.primary },
  ghostText: { color: COLORS.primary },
  places: { backgroundColor: '#fff', borderRadius: 10, borderWidth: 1, borderColor: COLORS.border, marginTop: 6 },
  place: { paddingHorizontal: 12, paddingVertical: 10, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  placeText: { fontSize: 13, fontFamily: FONTS.regular, color: COLORS.text },
  box: { marginTop: 10, padding: 10, borderRadius: 12, backgroundColor: '#fff', borderWidth: 1, borderColor: COLORS.border },
  step: { width: 40, height: 40, borderRadius: 20, borderWidth: 1.5, borderColor: COLORS.primary, alignItems: 'center', justifyContent: 'center', backgroundColor: '#fff' },
});
