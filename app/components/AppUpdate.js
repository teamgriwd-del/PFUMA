// "App updates" in More: compares this app's version with pfuma-version.json on
// the PFUMA server (uploaded next to pfuma.apk with each new APK) and, when there
// is a newer one, opens the same download link as the QR code. Android then
// downloads the APK and the user taps Install. Checks once when More opens, and
// again on "Check for updates".
import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet, Linking, ActivityIndicator } from 'react-native';
import Constants from 'expo-constants';
import { Download, RefreshCw, CheckCircle2 } from 'lucide-react-native';
import { API, COLORS, FONTS } from '../config';

// https://…:8443/api → https://…:8443/pfuma-version.json. EXPO_PUBLIC_UPDATE_URL is for local testing only.
const SITE = API.replace(/\/api\/?$/, '');
const VERSION_URL = process.env.EXPO_PUBLIC_UPDATE_URL || `${SITE}/pfuma-version.json`;
export const CURRENT = Constants.expoConfig?.version || '0.0.0';

// 1.10.0 > 1.9.2, compared number by number.
export function newer(a, b) {
  const x = String(a).split('.').map(n => parseInt(n, 10) || 0);
  const y = String(b).split('.').map(n => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  }
  return false;
}

export default function AppUpdate() {
  const [state, setState] = useState('checking');   // checking | latest | update | offline
  const [info, setInfo] = useState(null);
  const check = useCallback(async () => {
    setState('checking');
    try {
      const r = await fetch(`${VERSION_URL}?t=${Date.now()}`, { headers: { 'Cache-Control': 'no-cache' } });
      if (!r.ok) throw new Error();
      const d = await r.json();
      if (!d?.version) throw new Error();
      setInfo(d);
      setState(newer(d.version, CURRENT) ? 'update' : 'latest');
    } catch { setState('offline'); }
  }, []);
  useEffect(() => { check(); }, [check]);

  const url = info?.url || `${SITE}/pfuma.apk`;
  return (
    <View style={s.card} testID="app-update">
      <View style={s.row}>
        <View style={{ flex: 1 }}>
          <Text style={s.title}>App updates</Text>
          <Text style={s.small}>You have version {CURRENT}</Text>
        </View>
        {state === 'checking' ? <ActivityIndicator color={COLORS.primary} />
          : state === 'latest' ? <CheckCircle2 size={22} color={COLORS.primary} /> : null}
      </View>

      {state === 'latest' && <Text style={s.msg}>You have the latest version.</Text>}
      {state === 'offline' && <Text style={s.msg}>Couldn&apos;t check right now. Check your internet connection and try again.</Text>}
      {state === 'update' && (
        <View style={s.newBox}>
          <Text style={s.newTitle}>Version {info.version} is ready</Text>
          {info.notes ? <Text style={s.small}>{info.notes}</Text> : null}
          <TouchableOpacity style={[s.btn, { marginTop: 10 }]} onPress={() => Linking.openURL(url)} testID="download-update">
            <Download size={15} color="#fff" /><Text style={s.btnText}>Download and install</Text></TouchableOpacity>
          <Text style={[s.small, { marginTop: 8 }]}>
            Your phone downloads the new app. Open the download and tap Install. If the phone asks, allow installing
            from this browser. Your account and farm stay as they are.</Text>
        </View>
      )}
      {state !== 'checking' && state !== 'update' && (
        <TouchableOpacity style={[s.btn, s.ghost, { marginTop: 10 }]} onPress={check} testID="check-update">
          <RefreshCw size={14} color={COLORS.primary} /><Text style={[s.btnText, { color: COLORS.primary }]}>Check for updates</Text></TouchableOpacity>
      )}
    </View>
  );
}

const s = StyleSheet.create({
  card: { backgroundColor: '#fff', borderRadius: 16, padding: 16, borderWidth: 1, borderColor: COLORS.border },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  title: { fontSize: 15, fontFamily: FONTS.extrabold, color: COLORS.text },
  small: { fontSize: 12, color: COLORS.muted, fontFamily: FONTS.regular, marginTop: 2 },
  msg: { fontSize: 13, color: COLORS.text, fontFamily: FONTS.regular, marginTop: 8 },
  newBox: { marginTop: 10, padding: 12, borderRadius: 12, backgroundColor: COLORS.goldBg, borderWidth: 1, borderColor: '#EDD5A6' },
  newTitle: { fontSize: 14, fontFamily: FONTS.extrabold, color: COLORS.text },
  btn: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, backgroundColor: COLORS.primary, paddingVertical: 12, borderRadius: 12 },
  ghost: { backgroundColor: '#fff', borderWidth: 1.5, borderColor: COLORS.primary },
  btnText: { color: '#fff', fontSize: 12.5, fontFamily: FONTS.extrabold, textTransform: 'uppercase' },
});
