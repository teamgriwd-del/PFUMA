// Movement permits (DVS Form V27) on the phone, same API as the website:
// the farmer asks for one from the animal's passport; a vet in that province
// signs it (rank + a photo of their signature) or turns it down with a reason.
import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, Image, ActivityIndicator, Alert } from 'react-native';
import * as ImagePicker from 'expo-image-picker';
import { FileText, Camera } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import { authFetch, authJson, assetToFormFile } from '../api';

const JSON_H = { 'Content-Type': 'application/json' };
const COUNT_FIELDS = {
  Cattle: ['cows', 'bulls', 'calves', 'oxen', 'steers'],
  Pig: ['pigs'], Pigs: ['pigs'], Sheep: ['sheep'], Goat: ['goats'], Goats: ['goats'],
};
const fieldsFor = (species) => COUNT_FIELDS[species] || ['cows', 'bulls', 'calves', 'oxen', 'steers', 'pigs', 'sheep', 'goats'];
// Dates come as 'Sat, 06 Dec 2026 10:00:00 GMT' (Flask) or '2026-12-06 10:00:00'.
const day = (s) => { if (!s) return ''; let d = new Date(s); if (isNaN(d)) d = new Date(String(s).replace(' ', 'T')); return isNaN(d) ? '' : d.toLocaleDateString(); };
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const STATUS = { pending: ['Waiting for a vet', COLORS.orange], issued: ['Issued', '#2E7D32'], rejected: ['Turned down', COLORS.danger] };

function counts(p) {
  return ['bulls', 'calves', 'cows', 'oxen', 'steers', 'pigs', 'sheep', 'goats'].filter(k => p[k] > 0).map(k => `${p[k]} ${k}`)
    .concat(p.other_count > 0 ? [`${p.other_count} ${p.other_description || 'other'}`] : []).join(', ') || '–';
}

// ── Farmer: on the animal's passport ─────────────────────────────────────────
export function PermitCard({ animal, currentUser }) {
  const [permits, setPermits] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    const { ok, data } = await authJson(currentUser, '/movement-permits/mine').catch(() => ({ ok: false }));
    setPermits(ok && Array.isArray(data) ? data.filter(x => x.animal_id === animal.id) : []);
  }, [animal.id, currentUser]);
  useEffect(() => { load(); }, [load]);

  const start = () => {
    const first = fieldsFor(animal.species)[0];
    setForm({ from_district: currentUser?.district || '', to_district: '', period_days: '7', route_method: '', special_instructions: '', [first]: '1' });
    setError('');
  };
  const submit = async () => {
    setBusy(true); setError('');
    const { ok, data } = await authJson(currentUser, '/movement-permits', {
      method: 'POST', headers: JSON_H, body: JSON.stringify({ ...form, animal_id: animal.id }),
    }).catch(() => ({ ok: false, data: { error: 'Could not reach PFUMA. Check your connection.' } }));
    setBusy(false);
    if (!ok) { setError(data.error || 'Could not send the request.'); return; }
    setForm(null); load();
  };

  return (
    <View style={s.card} testID="permit-card">
      <View style={s.row}><FileText size={15} color={COLORS.primary} /><Text style={s.label}>Movement permit</Text></View>
      <Text style={s.help}>Moving animals to another district needs a vet-signed permit (DVS Form V27). Ask for one here; a vet in your province signs it.</Text>
      {permits === null ? <ActivityIndicator color={COLORS.primary} /> : permits.map(p => {
        const [lbl, col] = STATUS[p.status] || [p.status, COLORS.muted];
        return (
          <View key={p.id} style={s.permit}>
            <View style={[s.row, { justifyContent: 'space-between' }]}>
              <Text style={s.permitTitle}>{p.from_district} → {p.to_district}</Text>
              <Text style={[s.badge, { color: col, borderColor: col }]}>{lbl}</Text>
            </View>
            <Text style={s.small}>{counts(p)} · {p.period_days} days · asked {day(p.created_at)}</Text>
            {p.status === 'issued' && <Text style={[s.small, { color: '#2E7D32', fontFamily: FONTS.bold }]}>Permit {p.permit_number} · signed by {p.vet_name_block} ({p.vet_rank}){p.expires_at ? ` · expires ${day(p.expires_at)}` : ''}</Text>}
            {p.status === 'rejected' && p.rejection_reason ? <Text style={[s.small, { color: COLORS.danger }]}>Reason: {p.rejection_reason}</Text> : null}
          </View>
        );
      })}
      {!form ? (
        <TouchableOpacity style={[s.btn, { alignSelf: 'flex-start', marginTop: 8 }]} onPress={start}><Text style={s.btnText}>Ask for a permit</Text></TouchableOpacity>
      ) : (
        <View style={{ gap: 6, marginTop: 8 }}>
          <View style={s.row}>
            <View style={{ flex: 1 }}><Text style={s.q}>From district</Text>
              <TextInput style={s.input} value={form.from_district} onChangeText={t => setForm({ ...form, from_district: t })} accessibilityLabel="From district" /></View>
            <View style={{ flex: 1 }}><Text style={s.q}>To district</Text>
              <TextInput style={s.input} value={form.to_district} onChangeText={t => setForm({ ...form, to_district: t })} accessibilityLabel="To district" /></View>
          </View>
          <Text style={s.q}>How many animals</Text>
          <View style={[s.row, { flexWrap: 'wrap' }]}>
            {fieldsFor(animal.species).map(k => (
              <View key={k} style={{ width: 64 }}><Text style={s.tiny}>{cap(k)}</Text>
                <TextInput style={s.input} keyboardType="number-pad" value={form[k] || ''} onChangeText={t => setForm({ ...form, [k]: t.replace(/\D/g, '') })} accessibilityLabel={cap(k)} /></View>
            ))}
            <View style={{ width: 64 }}><Text style={s.tiny}>Days</Text>
              <TextInput style={s.input} keyboardType="number-pad" value={form.period_days} onChangeText={t => setForm({ ...form, period_days: t.replace(/\D/g, '') })} accessibilityLabel="Days" /></View>
          </View>
          <Text style={s.q}>Route and how (walking, truck…)</Text>
          <TextInput style={s.input} value={form.route_method} onChangeText={t => setForm({ ...form, route_method: t })} accessibilityLabel="Route" />
          <Text style={s.q}>Anything else</Text>
          <TextInput style={s.input} value={form.special_instructions} onChangeText={t => setForm({ ...form, special_instructions: t })} accessibilityLabel="Notes" />
          {error ? <Text style={s.err}>{error}</Text> : null}
          <View style={s.row}>
            <TouchableOpacity style={s.btn} disabled={busy} onPress={submit}><Text style={s.btnText}>{busy ? 'Sending…' : 'Send to a vet'}</Text></TouchableOpacity>
            <TouchableOpacity style={[s.btn, s.ghost]} onPress={() => setForm(null)}><Text style={[s.btnText, { color: COLORS.muted }]}>Cancel</Text></TouchableOpacity>
          </View>
        </View>
      )}
    </View>
  );
}

// ── Vet: the queue for their province ────────────────────────────────────────
function QueueItem({ p, currentUser, onDone }) {
  const [rank, setRank] = useState(null);
  const [sig, setSig] = useState(null);
  const [reason, setReason] = useState('');
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);

  const pick = async () => {
    const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], quality: 0.7 });
    if (!r.canceled && r.assets?.[0]) setSig(r.assets[0]);
  };
  const issue = async () => {
    if (!rank) { Alert.alert('Choose your rank first', 'VEA, AHI or GVO.'); return; }
    if (!sig) { Alert.alert('Add your signature', 'Take or choose a photo of your signature.'); return; }
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('vet_rank', rank);
      fd.append('signature', assetToFormFile(sig));
      const res = await authFetch(currentUser, `/movement-permits/${p.id}/issue`, { method: 'POST', body: fd });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) { Alert.alert('Could not issue the permit', d.error || 'Try again.'); return; }
      onDone(`Permit ${d.permit_number} issued`);
    } catch { Alert.alert('Could not reach PFUMA'); } finally { setBusy(false); }
  };
  const reject = async () => {
    setBusy(true);
    const { ok, data } = await authJson(currentUser, `/movement-permits/${p.id}/reject`, {
      method: 'PATCH', headers: JSON_H, body: JSON.stringify({ reason }),
    }).catch(() => ({ ok: false, data: {} }));
    setBusy(false);
    if (!ok) { Alert.alert('Could not turn it down', data.error || 'Try again.'); return; }
    onDone('Request turned down. The farmer sees your reason.');
  };

  return (
    <View style={s.card} testID="permit-request">
      <Text style={s.permitTitle}>{p.animal_name} · {p.species}{p.tag_id ? ` · tag ${p.tag_id}` : ''}</Text>
      <Text style={s.small}>{p.owner_name} · {p.owner_phone}</Text>
      <Text style={s.small}>{p.from_district} → {p.to_district} · {p.period_days} days · {counts(p)}</Text>
      {p.route_method ? <Text style={s.small}>Route: {p.route_method}</Text> : null}
      {p.special_instructions ? <Text style={s.small}>Note: {p.special_instructions}</Text> : null}
      {!rejecting ? (
        <>
          <View style={[s.row, { marginTop: 10 }]}>
            {['VEA', 'AHI', 'GVO'].map(r => (
              <TouchableOpacity key={r} onPress={() => setRank(r)} style={[s.chip, rank === r && s.chipOn]}>
                <Text style={[s.chipText, rank === r && { color: '#fff' }]}>{r}</Text></TouchableOpacity>))}
            <TouchableOpacity onPress={pick} style={[s.chip, s.row, { gap: 4 }]}>
              <Camera size={13} color={COLORS.primary} /><Text style={s.chipText}>{sig ? 'Change signature' : 'Signature photo'}</Text></TouchableOpacity>
          </View>
          {sig && <Image source={{ uri: sig.uri }} style={s.sig} resizeMode="contain" />}
          <View style={[s.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[s.btn, { backgroundColor: COLORS.teal, flex: 1 }]} disabled={busy} onPress={issue}>
              <Text style={s.btnText}>{busy ? 'Issuing…' : 'Sign and issue'}</Text></TouchableOpacity>
            <TouchableOpacity style={[s.btn, s.ghost]} onPress={() => setRejecting(true)}><Text style={[s.btnText, { color: COLORS.danger }]}>Turn down</Text></TouchableOpacity>
          </View>
        </>
      ) : (
        <View style={{ marginTop: 10, gap: 6 }}>
          <Text style={s.q}>Why? (the farmer sees this)</Text>
          <TextInput style={s.input} value={reason} onChangeText={setReason} accessibilityLabel="Reason" />
          <View style={s.row}>
            <TouchableOpacity style={[s.btn, { backgroundColor: COLORS.danger }]} disabled={busy} onPress={reject}><Text style={s.btnText}>Turn down</Text></TouchableOpacity>
            <TouchableOpacity style={[s.btn, s.ghost]} onPress={() => setRejecting(false)}><Text style={[s.btnText, { color: COLORS.muted }]}>Back</Text></TouchableOpacity>
          </View>
        </View>
      )}
    </View>
  );
}

export function VetPermitQueue({ currentUser }) {
  const [list, setList] = useState(null);
  const [msg, setMsg] = useState('');
  const load = useCallback(async () => {
    const { ok, data } = await authJson(currentUser, '/movement-permits?status=pending').catch(() => ({ ok: false, data: {} }));
    setList(ok && Array.isArray(data) ? data : []);
    if (!ok && data?.error) setMsg(data.error);
  }, [currentUser]);
  useEffect(() => { load(); }, [load]);
  if (list === null) return <ActivityIndicator color={COLORS.teal} style={{ marginTop: 20 }} />;
  return (
    <View>
      {msg ? <Text style={[s.small, { marginBottom: 8, color: COLORS.text, fontFamily: FONTS.bold }]}>{msg}</Text> : null}
      {list.length === 0 ? <Text style={s.help}>No movement permit requests waiting in your province.</Text>
        : list.map(p => <QueueItem key={p.id} p={p} currentUser={currentUser} onDone={(m) => { setMsg(m); load(); }} />)}
    </View>
  );
}

const s = StyleSheet.create({
  card: { backgroundColor: COLORS.card, borderRadius: 16, padding: 14, marginTop: 12, borderWidth: 1, borderColor: COLORS.border },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  label: { fontSize: 11, fontFamily: FONTS.extrabold, color: COLORS.muted, textTransform: 'uppercase', letterSpacing: 0.5 },
  help: { fontSize: 12, color: COLORS.muted, marginVertical: 8, fontFamily: FONTS.regular },
  q: { fontSize: 12, fontFamily: FONTS.bold, color: COLORS.text, marginBottom: 3 },
  tiny: { fontSize: 10, fontFamily: FONTS.bold, color: COLORS.muted, marginBottom: 2 },
  small: { fontSize: 11.5, color: COLORS.muted, marginTop: 3, fontFamily: FONTS.regular },
  permit: { borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: 8, marginTop: 8 },
  permitTitle: { fontSize: 13, fontFamily: FONTS.extrabold, color: COLORS.text },
  badge: { fontSize: 10, fontFamily: FONTS.extrabold, textTransform: 'uppercase', borderWidth: 1, borderRadius: 8, paddingHorizontal: 6, paddingVertical: 2 },
  input: { borderWidth: 1, borderColor: COLORS.border, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 8, fontSize: 13, color: COLORS.text, backgroundColor: '#fff' },
  btn: { backgroundColor: COLORS.primary, paddingHorizontal: 14, paddingVertical: 10, borderRadius: 10, alignItems: 'center' },
  ghost: { backgroundColor: '#fff', borderWidth: 1.5, borderColor: COLORS.border },
  btnText: { color: '#fff', fontSize: 11, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999, borderWidth: 1, borderColor: COLORS.border, backgroundColor: '#fff' },
  chipOn: { backgroundColor: COLORS.teal, borderColor: COLORS.teal },
  chipText: { fontSize: 12, fontFamily: FONTS.semibold, color: COLORS.text },
  sig: { width: '100%', height: 80, marginTop: 8, backgroundColor: '#fff', borderRadius: 8, borderWidth: 1, borderColor: COLORS.border },
  err: { color: COLORS.danger, fontSize: 12, fontFamily: FONTS.bold },
});
