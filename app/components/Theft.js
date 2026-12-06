// Stock theft on the phone: the farmer's "Report stolen" card (animal passport)
// and the police "Stolen" panel. Same rules as the website (backend/theft.py):
// police see a collar only while the farmer's report is open, and every look is
// shown to the farmer.
import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, Alert, ActivityIndicator, Linking } from 'react-native';
import { ShieldAlert, Radio, Phone, CheckCircle, MapPin } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import { authJson } from '../api';
import CollarMap from './CollarMap';
import ask from './ask';

const JSON_H = { 'Content-Type': 'application/json' };
const fmtLocal = (s) => (s ? new Date(String(s).replace(' ', 'T')).toLocaleString() : '');
const fmtUtc = (s) => (s ? new Date(String(s).replace(' ', 'T') + 'Z').toLocaleString() : '');
// Zimbabwe local time (UTC+2), h hours ago, as the backend expects: "YYYY-MM-DDTHH:MM".
const zimHoursAgo = (h) => new Date(Date.now() - h * 3600e3 + 2 * 3600e3).toISOString().slice(0, 16);
const AGO = [{ h: 1, l: '1 hour ago' }, { h: 3, l: '3 hours' }, { h: 6, l: '6 hours' }, { h: 12, l: '12 hours' }, { h: 24, l: 'Yesterday' }];
const ACTION = {
  reported: 'reported it stolen', viewed_trail: 'looked at the collar trail', tracked: 'asked the collar to track live',
  case_no: 'took the case', recovered: 'marked it recovered', withdrawn: 'withdrew the report',
};

const confirm = (title, msg, ok, okText = 'Yes') => ask(title, msg, ok, okText);

// ── Farmer ──────────────────────────────────────────────────────────────────
export function StolenCard({ animal, currentUser, onChanged }) {
  const [report, setReport] = useState(undefined);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    const { ok, data } = await authJson(currentUser, '/theft-reports').catch(() => ({ ok: false }));
    setReport(ok && Array.isArray(data) ? (data.find(r => r.animal_id === animal.id && r.status === 'open') || null) : null);
  }, [animal.id, currentUser]);
  useEffect(() => { load(); }, [load]);

  const send = async (path, method, body) => {
    setBusy(true); setError('');
    try {
      const { ok, data } = await authJson(currentUser, path, { method, headers: JSON_H, body: JSON.stringify(body) });
      if (!ok) { setError(data.error || 'Something went wrong. Please try again.'); return false; }
      await load(); onChanged && onChanged();
      return true;
    } catch { setError('Could not reach PFUMA. Check your connection.'); return false; } finally { setBusy(false); }
  };

  const submit = () => confirm(`Report ${animal.name} stolen?`,
    'The police are told straight away. If it wears a GPS collar they can follow it until you close the report. '
    + "Until then it can't be sold, transferred or moved.",
    async () => {
      const body = { last_seen_place: form.place, details: form.details };
      if (form.h != null) body.last_seen_at = zimHoursAgo(form.h);
      if (await send(`/animals/${animal.id}/report-stolen`, 'POST', body)) setForm(null);
    }, 'Report');

  if (report === undefined) return null;
  if (report) {
    const looks = (report.log || []).filter(l => l.role === 'Police');
    return (
      <View style={[f.card, f.redCard]} testID="stolen-card">
        <View style={f.row}><ShieldAlert size={16} color={COLORS.danger} /><Text style={f.redTitle}>Reported stolen on {fmtLocal(report.reported_at)}</Text></View>
        <Text style={f.redText}>
          The police have been told{report.handled_by ? `, and ${report.handled_by} is handling it` : ''}{report.police_case_no ? ` (case ${report.police_case_no})` : ''}.
          {report.collar ? ' They can follow its collar until you close this report.' : ' It has no collar, so they rely on your description.'}
        </Text>
        {report.collar && (
          <Text style={f.redSmall}>Collar last heard {report.collar.seen_ago}
            {report.collar.live_left_min ? `, tracking live (${report.collar.live_left_min} min left)` : report.collar.live_requested ? ', live tracking asked for' : ''}
            {report.collar.removed ? '. It says it was taken off the animal.' : '.'}</Text>
        )}
        <Text style={f.redSmall}>While open it can&apos;t be sold, cleared, transferred or given a movement permit.</Text>
        {looks.length > 0 && (
          <View style={{ marginTop: 6 }}>
            <Text style={[f.redSmall, { fontFamily: FONTS.bold }]}>The police looked at it {looks.length} time{looks.length === 1 ? '' : 's'}:</Text>
            {looks.slice(-6).map((l, i) => <Text key={i} style={f.redSmall}>• {fmtLocal(l.at)}: {l.by} {ACTION[l.action] || l.action}</Text>)}
          </View>
        )}
        {error ? <Text style={f.err}>{error}</Text> : null}
        <View style={[f.row, { marginTop: 10 }]}>
          <TouchableOpacity style={[f.btn, { backgroundColor: '#2E7D32' }]} disabled={busy}
            onPress={() => confirm(`Mark ${animal.name} as recovered?`, 'The police stop following its collar.', () => send(`/theft-reports/${report.id}`, 'PATCH', { status: 'recovered' }))}>
            <Text style={f.btnText}>It&apos;s back: recovered</Text></TouchableOpacity>
          <TouchableOpacity style={[f.btn, f.btnGhost]} disabled={busy}
            onPress={() => confirm('Withdraw the theft report?', `Use this if ${animal.name} was found or reported by mistake. The police stop following its collar.`,
              () => send(`/theft-reports/${report.id}`, 'PATCH', { status: 'withdrawn' }), 'Withdraw')}>
            <Text style={[f.btnText, { color: COLORS.danger }]}>Withdraw</Text></TouchableOpacity>
        </View>
      </View>
    );
  }
  return (
    <View style={f.card} testID="stolen-card">
      <View style={f.row}><ShieldAlert size={15} color={COLORS.danger} /><Text style={f.label}>Stock theft</Text></View>
      {!form ? (
        <>
          <Text style={f.help}>Missing and you think it was stolen? Report it here: the police are told at once
            {animal.collar ? ', and they can follow its GPS collar until you close the report' : ''}. Report it at the police station too.</Text>
          <TouchableOpacity style={[f.btn, { backgroundColor: COLORS.danger, alignSelf: 'flex-start' }]} onPress={() => setForm({ h: null, place: '', details: '' })}>
            <Text style={f.btnText}>Report stolen</Text></TouchableOpacity>
        </>
      ) : (
        <View style={{ gap: 8, marginTop: 4 }}>
          <Text style={f.q}>When did you last see it?</Text>
          <View style={[f.row, { flexWrap: 'wrap' }]}>
            {AGO.map(a => (
              <TouchableOpacity key={a.h} onPress={() => setForm({ ...form, h: a.h })} style={[f.chip, form.h === a.h && f.chipOn]}>
                <Text style={[f.chipText, form.h === a.h && { color: '#fff' }]}>{a.l}</Text></TouchableOpacity>))}
          </View>
          <Text style={f.q}>Where?</Text>
          <TextInput style={f.input} value={form.place} onChangeText={t => setForm({ ...form, place: t })}
            placeholder="e.g. grazing by the dam, near Chivhu road" placeholderTextColor={COLORS.muted} accessibilityLabel="Last seen place" />
          <Text style={f.q}>Anything else the police should know</Text>
          <TextInput style={[f.input, { minHeight: 70, textAlignVertical: 'top' }]} multiline value={form.details}
            onChangeText={t => setForm({ ...form, details: t })} placeholder="Marks, brand, a vehicle you saw…" placeholderTextColor={COLORS.muted} accessibilityLabel="Details" />
          {error ? <Text style={f.err}>{error}</Text> : null}
          <View style={f.row}>
            <TouchableOpacity style={[f.btn, { backgroundColor: COLORS.danger }]} disabled={busy} onPress={submit}>
              <Text style={f.btnText}>{busy ? 'Reporting…' : 'Report to the police'}</Text></TouchableOpacity>
            <TouchableOpacity style={[f.btn, f.btnGhost]} onPress={() => { setForm(null); setError(''); }}>
              <Text style={[f.btnText, { color: COLORS.muted }]}>Cancel</Text></TouchableOpacity>
          </View>
        </View>
      )}
    </View>
  );
}

// ── Police ──────────────────────────────────────────────────────────────────
function ReportDetail({ r, currentUser, onChanged }) {
  const [trail, setTrail] = useState(null);
  const [caseNo, setCaseNo] = useState(r.police_case_no || '');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);

  const loadTrail = useCallback(async () => {
    if (!r.collar) return;
    const { ok, data } = await authJson(currentUser, `/theft-reports/${r.id}/trail`).catch(() => ({ ok: false, data: {} }));
    setTrail(ok ? data : { positions: [], error: data.error || 'Could not load the trail' });
  }, [r.id, r.collar, currentUser]);
  useEffect(() => { loadTrail(); const t = setInterval(loadTrail, 30000); return () => clearInterval(t); }, [loadTrail]);

  const act = async (path, method, body, okMsg) => {
    setBusy(true);
    const { ok, data } = await authJson(currentUser, path, { method, headers: JSON_H, body: JSON.stringify(body || {}) })
      .catch(() => ({ ok: false, data: { error: 'Could not reach PFUMA' } }));
    setMsg(ok ? (okMsg || data.message) : (data.error || 'Something went wrong'));
    setBusy(false); onChanged();
    if (ok) loadTrail();
  };

  const pos = trail?.positions || [];
  const last = pos[pos.length - 1];
  return (
    <View style={{ marginTop: 10 }}>
      <Text style={p.detail}>{[r.animal.species, r.animal.breed].filter(Boolean).join(', ')}{r.animal.tag_id ? ` · tag ${r.animal.tag_id}` : ''}{r.animal.brand_id ? ` · brand ${r.animal.brand_id}` : ''}</Text>
      <Text style={p.detail}>Farm: {[r.farmer.farm, r.farmer.district, r.farmer.province].filter(Boolean).join(', ') || '–'}</Text>
      <Text style={p.detail}>Last seen: {r.last_seen_at ? fmtUtc(r.last_seen_at) : '–'}{r.last_seen_place ? `, ${r.last_seen_place}` : ''}</Text>
      {r.details ? <Text style={[p.detail, p.box]}>{r.details}</Text> : null}
      <TouchableOpacity style={[p.row, { marginTop: 6 }]} onPress={() => Linking.openURL(`tel:${r.farmer.phone}`)}>
        <Phone size={13} color="#D5A85C" /><Text style={p.link}>Call {r.farmer.name}, {r.farmer.phone}</Text></TouchableOpacity>

      <Text style={p.formLabel}>ZRP case number</Text>
      <View style={p.row}>
        <TextInput style={p.input} value={caseNo} onChangeText={setCaseNo} placeholder="e.g. CR 123/12/26"
          placeholderTextColor={COLORS.mutedDark} accessibilityLabel="Case number" />
        <TouchableOpacity style={[p.btn, { backgroundColor: 'rgba(255,255,255,0.14)' }]} disabled={busy}
          onPress={() => act(`/theft-reports/${r.id}`, 'PATCH', { police_case_no: caseNo }, 'Saved. The farmer was told you are handling it.')}>
          <Text style={p.btnText}>{r.handled_by ? 'Update' : 'Take the case'}</Text></TouchableOpacity>
      </View>
      <View style={[p.row, { marginTop: 8 }]}>
        {r.collar && (
          <TouchableOpacity style={[p.btn, { backgroundColor: COLORS.danger, flex: 1 }]} disabled={busy} onPress={() => act(`/theft-reports/${r.id}/track`, 'POST')}>
            <Radio size={13} color="#fff" /><Text style={p.btnText}>Track live 30 min</Text></TouchableOpacity>
        )}
        <TouchableOpacity style={[p.btn, { backgroundColor: '#57633E', flex: 1 }]} disabled={busy}
          onPress={() => confirm('Mark this animal recovered?', 'The report closes and you stop seeing its collar.',
            () => act(`/theft-reports/${r.id}`, 'PATCH', { status: 'recovered' }, 'Marked recovered. The farmer was told.'), 'Recovered')}>
          <CheckCircle size={13} color="#fff" /><Text style={p.btnText}>Recovered</Text></TouchableOpacity>
      </View>
      {msg ? <Text style={p.msg}>{msg}</Text> : null}

      {r.collar ? (
        <View style={{ marginTop: 12 }}>
          <View style={p.row}><MapPin size={13} color="#E57373" /><Text style={p.trailHead}>Collar trail · last heard {trail?.collar?.seen_ago || r.collar.seen_ago}
            {trail?.collar?.live_left_min ? ` · live, ${trail.collar.live_left_min} min left` : trail?.collar?.live_requested ? ' · live asked for' : ''}
            {trail?.collar?.battery_pct != null ? ` · battery ${trail.collar.battery_pct}%` : ''}</Text></View>
          {trail?.error ? <Text style={p.msg}>{trail.error}</Text> : null}
          <View style={{ marginTop: 8 }}>
            <CollarMap height={300} fit={`${r.id}-${last ? 1 : 0}`} track={pos.map(x => [x.lat, x.lon])}
              collars={last ? [{ id: r.id, last_lat: last.lat, last_lon: last.lon, status: 'stolen', display_name: r.animal.name || 'Stolen animal' }] : []} />
          </View>
          <Text style={p.small}>{pos.length} position{pos.length === 1 ? '' : 's'} from 24 hours before it was last seen
            {last ? `; newest ${fmtUtc(last.t)}` : '. None yet: press Track live, or wait for the collar to report.'}</Text>
        </View>
      ) : <Text style={p.small}>No GPS collar. Use the description and the farmer&apos;s contact.</Text>}
    </View>
  );
}

export function PoliceStolenPanel({ currentUser, reports, onChanged }) {
  const [openId, setOpenId] = useState(null);
  if (!reports) return <ActivityIndicator color="#fff" style={{ marginTop: 30 }} />;
  const open = reports.filter(r => r.status === 'open');
  const closed = reports.filter(r => r.status !== 'open');
  return (
    <View>
      <Text style={p.intro}>Animals farmers reported stolen, from every province. Where it wears a GPS collar you can follow it until the
        report is closed. The farmer sees each time you open its trail.</Text>
      {open.length === 0 && <View style={p.card}><Text style={p.detail}>No open theft reports.</Text></View>}
      {open.map(r => (
        <View key={r.id} style={[p.card, openId === r.id && { borderColor: '#E57373' }]} testID="theft-report">
          <TouchableOpacity onPress={() => setOpenId(openId === r.id ? null : r.id)} activeOpacity={0.8}>
            <View style={p.row}><ShieldAlert size={14} color="#E57373" /><Text style={p.name}>{r.animal.name || r.animal.tag_id}</Text></View>
            <Text style={p.sub}>{[r.farmer.district, r.farmer.province].filter(Boolean).join(', ')} · reported {fmtLocal(r.reported_at)}</Text>
            <Text style={[p.sub, r.collar && { color: '#E57373', fontFamily: FONTS.bold }]}>
              {r.collar ? `GPS collar · last heard ${r.collar.seen_ago}${r.collar.removed ? ' · taken off' : ''}` : 'No collar'}
              {r.police_case_no ? ` · case ${r.police_case_no}` : ''}</Text>
          </TouchableOpacity>
          {openId === r.id && <ReportDetail r={r} currentUser={currentUser} onChanged={onChanged} />}
        </View>
      ))}
      {closed.length > 0 && (
        <View style={p.card}>
          <Text style={p.formLabel}>Closed in the last 30 days</Text>
          {closed.map(r => <Text key={r.id} style={p.small}>{r.animal.name || r.animal.tag_id}: {r.status} {fmtLocal(r.closed_at)}{r.police_case_no ? ` (case ${r.police_case_no})` : ''}</Text>)}
        </View>
      )}
    </View>
  );
}

const f = StyleSheet.create({
  card: { backgroundColor: COLORS.card, borderRadius: 16, padding: 14, marginTop: 12, borderWidth: 1, borderColor: COLORS.border },
  redCard: { backgroundColor: COLORS.dangerBg, borderColor: '#E8A49E', borderWidth: 2 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  label: { fontSize: 11, fontFamily: FONTS.extrabold, color: COLORS.muted, textTransform: 'uppercase', letterSpacing: 0.5 },
  help: { fontSize: 12, color: COLORS.muted, marginVertical: 8, fontFamily: FONTS.regular },
  q: { fontSize: 12, fontFamily: FONTS.bold, color: COLORS.text },
  redTitle: { fontSize: 13, fontFamily: FONTS.extrabold, color: '#7F1D1D', flex: 1 },
  redText: { fontSize: 12.5, color: '#7F1D1D', marginTop: 6, fontFamily: FONTS.regular },
  redSmall: { fontSize: 11.5, color: '#8B2C24', marginTop: 4, fontFamily: FONTS.regular },
  btn: { paddingHorizontal: 14, paddingVertical: 10, borderRadius: 10 },
  btnGhost: { backgroundColor: '#fff', borderWidth: 1.5, borderColor: '#E8A49E' },
  btnText: { color: '#fff', fontSize: 11, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999, borderWidth: 1, borderColor: COLORS.border, backgroundColor: '#fff' },
  chipOn: { backgroundColor: COLORS.danger, borderColor: COLORS.danger },
  chipText: { fontSize: 12, fontFamily: FONTS.semibold, color: COLORS.text },
  input: { borderWidth: 1, borderColor: COLORS.border, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 9, fontSize: 13, color: COLORS.text, backgroundColor: '#fff' },
  err: { color: COLORS.danger, fontSize: 12, fontFamily: FONTS.bold, marginTop: 6 },
});

const p = StyleSheet.create({
  intro: { fontSize: 12, color: COLORS.mutedDark, marginBottom: 12, fontFamily: FONTS.regular },
  card: { backgroundColor: COLORS.cardDark, borderRadius: 18, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: COLORS.borderDark },
  row: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  name: { fontSize: 14, fontFamily: FONTS.extrabold, color: COLORS.textDark },
  sub: { fontSize: 11, color: COLORS.mutedDark, marginTop: 3, fontFamily: FONTS.regular },
  detail: { fontSize: 12, color: 'rgba(247,243,237,0.8)', marginTop: 3, fontFamily: FONTS.regular },
  box: { backgroundColor: 'rgba(255,255,255,0.05)', borderRadius: 10, padding: 8, marginTop: 6 },
  link: { fontSize: 12, color: '#D5A85C', fontFamily: FONTS.bold },
  formLabel: { fontSize: 9, fontFamily: FONTS.extrabold, color: COLORS.mutedDark, textTransform: 'uppercase', letterSpacing: 0.5, marginTop: 12, marginBottom: 5 },
  input: { flex: 1, borderWidth: 1, borderColor: COLORS.borderDark, backgroundColor: 'rgba(255,255,255,0.06)', borderRadius: 10, paddingHorizontal: 10, paddingVertical: 8, color: COLORS.textDark, fontSize: 13 },
  btn: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 10 },
  btnText: { color: '#fff', fontSize: 10.5, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
  msg: { fontSize: 12, color: COLORS.textDark, marginTop: 8, fontFamily: FONTS.semibold },
  trailHead: { fontSize: 11.5, color: COLORS.textDark, fontFamily: FONTS.bold, flex: 1 },
  small: { fontSize: 11, color: COLORS.mutedDark, marginTop: 6, fontFamily: FONTS.regular },
});
