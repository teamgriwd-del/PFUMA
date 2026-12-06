// Vet → Field: collars farmers chose to share with vets in this province
// (read-only, GET /vet/shared-collars) and the movement-permit queue.
import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, ScrollView, TouchableOpacity, StyleSheet, ActivityIndicator, RefreshControl, Linking } from 'react-native';
import { Phone, Activity, AlertTriangle, Battery } from 'lucide-react-native';
import { COLORS, FONTS } from '../config';
import { authJson } from '../api';
import CollarMap, { STATUS_COLOR } from '../components/CollarMap';
import { VetPermitQueue } from '../components/Permits';

const STATUS = {
  inside: 'Inside its paddock', edge: 'Near the fence', outside: 'Outside its paddock', quiet: 'No update lately',
  waiting: 'Not connected yet', no_paddock: 'No paddock', paused: 'Tracking paused',
};
const ALARM = { removed: 'Collar taken off', sos: 'SOS pressed', low_battery: 'Battery low', powered_off: 'Switched off' };
const attention = (c) => c.not_moving_since || c.status === 'outside' || (c.alarms || []).some(a => ALARM[a]) || c.battery_level === 'critical';

export default function VetFieldScreen({ currentUser, route }) {
  const [tab, setTab] = useState(route?.params?.tab || 'collars');
  const [farms, setFarms] = useState(null);
  const [error, setError] = useState('');
  const [sel, setSel] = useState(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => { if (route?.params?.tab) setTab(route.params.tab); }, [route?.params?.tab]);
  const load = useCallback(async () => {
    const { ok, data } = await authJson(currentUser, '/vet/shared-collars').catch(() => ({ ok: false, data: {} }));
    setFarms(ok && Array.isArray(data) ? data : []);
    setError(ok ? '' : (data.error || 'Could not load shared collars'));
  }, [currentUser]);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);

  const farm = farms?.find(f => f.farmer.id === sel) || farms?.[0];
  const collars = (farm?.collars || []).map(c => ({ ...c, display_name: c.animal_name || c.display_name || 'Collar not on an animal yet' }));

  return (
    <View style={{ flex: 1, backgroundColor: COLORS.bg }}>
      <View style={s.header}>
        <Text style={s.eyebrow}>Field work</Text>
        <Text style={s.title}>{tab === 'collars' ? 'Shared collars' : 'Movement permits'}</Text>
        <View style={[s.row, { marginTop: 12 }]}>
          {[['collars', 'Shared collars'], ['permits', 'Permits']].map(([k, l]) => (
            <TouchableOpacity key={k} onPress={() => setTab(k)} style={[s.tab, tab === k && s.tabOn]}>
              <Text style={[s.tabText, tab === k && { color: COLORS.teal }]}>{l}</Text></TouchableOpacity>))}
        </View>
      </View>
      <ScrollView contentContainerStyle={{ padding: 16, paddingBottom: 90 }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} />}>
        {tab === 'permits' ? <VetPermitQueue currentUser={currentUser} /> : (
          <>
            <Text style={s.small}>Farmers in your province who chose to share their GPS collars with vets. You also get their &quot;hasn&apos;t moved&quot;
              warnings. Read-only: call the farmer before visiting.</Text>
            {error ? <Text style={[s.small, { color: COLORS.danger }]}>{error}</Text> : null}
            {farms === null ? <ActivityIndicator color={COLORS.teal} style={{ marginTop: 20 }} /> : farms.length === 0 ? (
              <View style={s.card}><Text style={s.small}>No farmer in your province shares their collars yet.</Text></View>
            ) : (
              <>
                <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginTop: 10 }}>
                  {farms.map(f => {
                    const n = f.collars.filter(attention).length;
                    const on = farm?.farmer.id === f.farmer.id;
                    return (
                      <TouchableOpacity key={f.farmer.id} onPress={() => setSel(f.farmer.id)} style={[s.farm, on && { borderColor: COLORS.teal }]} testID="shared-farm">
                        <Text style={s.bold} numberOfLines={1}>{f.farmer.org_name || f.farmer.full_name}</Text>
                        <Text style={s.small}>{f.collars.length} collar{f.collars.length === 1 ? '' : 's'}{n ? ` · ${n} need${n === 1 ? 's' : ''} attention` : ''}</Text>
                      </TouchableOpacity>
                    );
                  })}
                </ScrollView>
                {farm && (
                  <>
                    <TouchableOpacity style={[s.row, s.call]} onPress={() => Linking.openURL(`tel:${farm.farmer.phone}`)}>
                      <Phone size={14} color={COLORS.teal} />
                      <Text style={[s.bold, { color: COLORS.teal }]}>{farm.farmer.full_name}, {farm.farmer.phone}</Text>
                      <Text style={s.small}>{[farm.farmer.district, farm.farmer.province].filter(Boolean).join(', ')}</Text>
                    </TouchableOpacity>
                    <CollarMap collars={collars} fit={farm.farmer.id} height={280} />
                    {collars.map(c => (
                      <View key={c.id} style={[s.card, attention(c) && { borderColor: '#E3B45C' }]} testID="shared-collar">
                        <View style={s.row}>
                          <View style={[s.dot, { backgroundColor: STATUS_COLOR[c.status] || COLORS.muted }]} />
                          <Text style={s.bold}>{c.display_name}</Text>
                          <Text style={s.small}>{c.animal_species}{c.animal_tag ? ` · ${c.animal_tag}` : ''}</Text>
                        </View>
                        <Text style={s.small}>{STATUS[c.status] || c.status} · heard {c.seen_ago}{c.paddock_name ? ` · ${c.paddock_name}` : ''}</Text>
                        <View style={[s.row, { marginTop: 3 }]}><Battery size={13} color={COLORS.muted} /><Text style={s.small}>{c.battery_pct != null ? `${c.battery_pct}%` : 'not reported yet'}</Text></View>
                        {c.not_moving_since ? <View style={[s.row, { marginTop: 4 }]}><Activity size={13} color={COLORS.orange} /><Text style={[s.small, { color: COLORS.orange, fontFamily: FONTS.bold }]}>Hasn&apos;t moved since {c.not_moving_since}</Text></View> : null}
                        {(c.alarms || []).filter(a => ALARM[a]).map(a => (
                          <View key={a} style={[s.row, { marginTop: 4 }]}><AlertTriangle size={13} color={COLORS.danger} /><Text style={[s.small, { color: COLORS.danger, fontFamily: FONTS.bold }]}>{ALARM[a]}</Text></View>))}
                      </View>
                    ))}
                  </>
                )}
              </>
            )}
          </>
        )}
      </ScrollView>
    </View>
  );
}

const s = StyleSheet.create({
  header: { backgroundColor: COLORS.teal, paddingHorizontal: 20, paddingTop: 52, paddingBottom: 14 },
  eyebrow: { color: 'rgba(255,255,255,0.7)', fontSize: 10, fontFamily: FONTS.extrabold, textTransform: 'uppercase', letterSpacing: 2 },
  title: { color: '#fff', fontSize: 24, fontFamily: FONTS.extrabold, marginTop: 2 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  tab: { flex: 1, paddingVertical: 9, borderRadius: 10, alignItems: 'center', backgroundColor: 'rgba(255,255,255,0.14)' },
  tabOn: { backgroundColor: '#fff' },
  tabText: { color: '#fff', fontSize: 11, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
  card: { backgroundColor: COLORS.card, borderRadius: 16, padding: 12, marginTop: 10, borderWidth: 1, borderColor: COLORS.border },
  farm: { backgroundColor: COLORS.card, borderRadius: 14, padding: 10, marginRight: 8, borderWidth: 2, borderColor: COLORS.border, width: 190 },
  call: { flexWrap: 'wrap', marginVertical: 12 },
  dot: { width: 11, height: 11, borderRadius: 6 },
  bold: { fontSize: 13, fontFamily: FONTS.bold, color: COLORS.text },
  small: { fontSize: 11.5, color: COLORS.muted, marginTop: 3, fontFamily: FONTS.regular },
});
