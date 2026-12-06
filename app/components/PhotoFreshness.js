// Listing photo freshness on the phone (backend/listing_photos.py): the photo
// date / "over a month old" warning on a listing, and the seller's panel of
// their listings that need new photos (warned at 30 days, hidden at 45).
import React, { useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet, Alert } from 'react-native';
import * as ImagePicker from 'expo-image-picker';
import { Camera, AlertTriangle } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import { authFetch, assetToFormFile } from '../api';

const ago = (d) => (d === 0 ? 'today' : d === 1 ? 'yesterday' : `${d} days ago`);

export function PhotoAge({ item }) {
  if (item.photo_age_days == null) return null;
  return item.photos_stale ? (
    <View style={[s.row, s.warn]} testID="photo-age">
      <AlertTriangle size={12} color={COLORS.orange} />
      <Text style={s.warnText}>Photos are over a month old ({item.photo_age_days} days)</Text>
    </View>
  ) : (
    <View style={[s.row, { marginTop: 4 }]} testID="photo-age">
      <Camera size={11} color={COLORS.muted} /><Text style={s.small}>Photos updated {ago(item.photo_age_days)}</Text>
    </View>
  );
}

async function pickAndUpload(currentUser, listingId, source) {
  const opts = { mediaTypes: ['images'], quality: 0.7 };
  let r;
  if (source === 'camera') {
    const p = await ImagePicker.requestCameraPermissionsAsync();
    if (!p.granted) { Alert.alert('Camera not allowed', 'Allow the camera for PFUMA in your phone settings, or choose a photo instead.'); return null; }
    r = await ImagePicker.launchCameraAsync(opts);
  } else {
    r = await ImagePicker.launchImageLibraryAsync({ ...opts, allowsMultipleSelection: true, selectionLimit: 6 });
  }
  if (r.canceled || !r.assets?.length) return null;
  const fd = new FormData();
  r.assets.forEach(a => fd.append('photos', assetToFormFile(a)));
  const res = await authFetch(currentUser, `/listings/${listingId}/photos`, { method: 'POST', body: fd });
  const d = await res.json().catch(() => ({}));
  return res.ok ? (d.message || 'Photos updated') : (d.error || 'Could not upload the photos');
}

export function StalePhotosPanel({ currentUser, mine, onUpdated }) {
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState('');
  const due = (mine || []).filter(l => ['available', 'pending_clearance'].includes(l.status) && l.photos_stale);
  if (!due.length) return null;
  const go = async (l, source) => {
    setBusy(l.id); setMsg('');
    try { const m = await pickAndUpload(currentUser, l.id, source); if (m) { setMsg(m); onUpdated && onUpdated(); } }
    catch { setMsg('Could not reach PFUMA'); } finally { setBusy(null); }
  };
  return (
    <View style={s.panel} testID="stale-photos">
      <Text style={s.title}>Your listings need new photos</Text>
      <Text style={s.small}>Buyers trust listings with recent photos. After a month they see a warning; after 45 days the listing is hidden until you add a new photo.</Text>
      {due.map(l => (
        <View key={l.id} style={s.item}>
          <Text style={s.name}>{l.product_name}</Text>
          <Text style={[s.small, l.photos_hidden && { color: COLORS.danger, fontFamily: FONTS.bold }]}>
            {l.photos_hidden ? `Hidden from buyers: photos are ${l.photo_age_days} days old` : `Photos are ${l.photo_age_days} days old · hidden in ${l.photo_days_left} days`}</Text>
          <View style={[s.row, { marginTop: 6, gap: 8 }]}>
            <TouchableOpacity style={s.btn} disabled={busy === l.id} onPress={() => go(l, 'camera')}>
              <Camera size={13} color="#fff" /><Text style={s.btnText}>{busy === l.id ? 'Uploading…' : 'Take photo'}</Text></TouchableOpacity>
            <TouchableOpacity style={[s.btn, s.ghost]} disabled={busy === l.id} onPress={() => go(l, 'library')}>
              <Text style={[s.btnText, { color: COLORS.primary }]}>Choose photos</Text></TouchableOpacity>
          </View>
        </View>
      ))}
      {msg ? <Text style={[s.small, { color: COLORS.text, fontFamily: FONTS.bold, marginTop: 6 }]}>{msg}</Text> : null}
    </View>
  );
}

const s = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  warn: { marginTop: 6, backgroundColor: COLORS.orangeBg, borderRadius: 8, paddingHorizontal: 8, paddingVertical: 5 },
  warnText: { fontSize: 11.5, fontFamily: FONTS.semibold, color: COLORS.orange, flex: 1 },
  small: { fontSize: 11.5, color: COLORS.muted, fontFamily: FONTS.regular, marginTop: 2 },
  panel: { backgroundColor: COLORS.goldBg, borderRadius: 16, padding: 14, marginBottom: 14, borderWidth: 1, borderColor: '#EDD5A6' },
  title: { fontSize: 14, fontFamily: FONTS.extrabold, color: COLORS.text },
  item: { borderTopWidth: 1, borderTopColor: '#EDD5A6', marginTop: 10, paddingTop: 8 },
  name: { fontSize: 13, fontFamily: FONTS.bold, color: COLORS.text },
  btn: { flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: COLORS.primary, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 10 },
  ghost: { backgroundColor: '#fff', borderWidth: 1.5, borderColor: COLORS.primary },
  btnText: { color: '#fff', fontSize: 11, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
});
