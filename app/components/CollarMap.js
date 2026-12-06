// Satellite map of paddocks, collars and a trail, drawn by Leaflet inside a
// WebView (an iframe when the app runs in a browser for testing). The page is
// built once; data goes in by message so markers move without reloading tiles.
//
// Props:
//   paddocks  [{id, name, polygon: [[lat, lon], ...]}]
//   collars   [{id, last_lat, last_lon, status, display_name}]
//   track     [[lat, lon], ...]   one path, drawn dashed blue
//   fit       any value; when it changes the map zooms to show everything
//   onSelect  (collarId) => void, when a marker is tapped
//   trails    {collarId: [[lat, lon], ...]}  live paths, one colour per animal
//   draw      {points: [[lat, lon], ...], onChange(updater), onTooFar()}  paddock drawing:
//             a tap adds a corner (only when zoomed in enough), corners can be dragged
//   me        [lat, lon] or null   the phone's own position (blue dot)
//   goto      {key, lat, lon, zoom}  when key changes the map moves there
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Platform, View, Text } from 'react-native';
import { WebView } from 'react-native-webview';

export const STATUS_COLOR = {
  inside: '#2E7D32', edge: '#D97706', outside: '#DC2626', quiet: '#78716C',
  waiting: '#A8A29E', no_paddock: '#7A3F0B', paused: '#64748B', stolen: '#B91C1C',
};

const HTML = `<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#m{margin:0;height:100%;background:#2b2b2b}.lb{padding:1px 6px;border-radius:6px;background:rgba(255,255,255,.94);
font:600 11px/1.4 system-ui;color:#1c1917;white-space:nowrap;box-shadow:0 1px 3px rgba(0,0,0,.25)}</style></head>
<body><div id="m"></div><script>
function post(o){var s=JSON.stringify(o);if(window.ReactNativeWebView)window.ReactNativeWebView.postMessage(s);else parent.postMessage(s,'*')}
if(typeof L==='undefined'){post({failed:'lib'})}else{
var m=L.map('m',{zoomControl:true,maxZoom:22}).setView([-19,30],6);
var sat=L.layerGroup([L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxZoom:22,maxNativeZoom:17,attribution:'Imagery © Esri'}),
 L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',{maxZoom:22,maxNativeZoom:17})]).addTo(m);
var osm=L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:22,maxNativeZoom:19,attribution:'© OpenStreetMap'});
L.control.layers({'Satellite':sat,'Map':osm},null,{position:'topright'}).addTo(m);
L.control.scale({metric:true,imperial:false,position:'bottomleft'}).addTo(m);
var pads=L.layerGroup().addTo(m),trl=L.layerGroup().addTo(m),trk=L.layerGroup().addTo(m),dots=L.layerGroup().addTo(m),drw=L.layerGroup().addTo(m),fitKey=null,goKey=null,drawing=false,tileErr=0,tileOk=0;
var TC=['#2563EB','#9333EA','#0891B2','#DB2777','#4F46E5','#0D9488'];
m.on('click',function(e){if(!drawing)return;if(m.getZoom()<15){post({tooFar:1});return}post({tap:[+e.latlng.lat.toFixed(7),+e.latlng.lng.toFixed(7)]})});
function corner(n){return L.divIcon({className:'',iconSize:[0,0],html:'<div style="transform:translate(-50%,-50%);width:30px;height:30px;border-radius:99px;background:#fff;border:3px solid #7A3F0B;display:flex;align-items:center;justify-content:center;font:700 13px system-ui;color:#7A3F0B;box-shadow:0 2px 6px rgba(0,0,0,.4)">'+n+'</div>'})}
m.on('tileerror',function(){if(++tileErr===8&&!tileOk)post({failed:'tiles'})});m.on('tileload',function(){tileOk++});
function esc(s){return String(s==null?'':s).replace(/[<>&"]/g,'')}
function draw(d){
 pads.clearLayers();trl.clearLayers();trk.clearLayers();dots.clearLayers();drw.clearLayers();var pts=[];
 Object.keys(d.trails||{}).forEach(function(k,i){var t=d.trails[k];if(t&&t.length>1){L.polyline(t,{color:'#fff',weight:5,opacity:.55}).addTo(trl);L.polyline(t,{color:TC[i%TC.length],weight:3}).addTo(trl);pts=pts.concat(t)}});
 drawing=!!d.draw;
 if(d.draw){var dp=d.draw;if(dp.length>=2)L.polygon(dp,{color:'#FACC15',weight:3,dashArray:dp.length<3?'6 6':null,fillOpacity:.15,interactive:false}).addTo(drw);
  dp.forEach(function(p,i){L.marker(p,{icon:corner(i+1),draggable:true,keyboard:false}).on('dragend',function(e){var ll=e.target.getLatLng();post({move:{i:i,p:[+ll.lat.toFixed(7),+ll.lng.toFixed(7)]}})}).addTo(drw)});pts=pts.concat(dp)}
 if(d.me){L.circleMarker(d.me,{radius:8,color:'#fff',weight:3,fillColor:'#2563EB',fillOpacity:1,interactive:false}).addTo(drw)}
 (d.paddocks||[]).forEach(function(p){if(p.polygon&&p.polygon.length>2){L.polygon(p.polygon,{color:'#FACC15',weight:2,fillOpacity:.08}).bindTooltip(esc(p.name)).addTo(pads);pts=pts.concat(p.polygon)}});
 if(d.track&&d.track.length>1){L.polyline(d.track,{color:'#fff',weight:5,opacity:.7}).addTo(trk);L.polyline(d.track,{color:'#2563EB',weight:3,dashArray:'6 6'}).addTo(trk);pts=pts.concat(d.track)}
 (d.collars||[]).forEach(function(c){if(c.last_lat==null)return;var p=[+c.last_lat,+c.last_lon];pts.push(p);
  var ic=L.divIcon({className:'',iconSize:[0,0],html:'<div style="transform:translate(-50%,-50%);display:flex;flex-direction:column;align-items:center">'
   +'<div style="width:18px;height:18px;border-radius:99px;background:'+esc(c.color)+';border:3px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,.4)"></div>'
   +'<div class="lb" style="margin-top:3px">'+esc(c.display_name)+'</div></div>'});
  // While drawing, animals don't catch taps, so a corner can go right next to one.
  var mk=L.marker(p,{icon:ic,interactive:!d.draw});if(!d.draw)mk.on('click',function(){post({select:c.id})});mk.addTo(dots)});
 if(d.go&&d.go.key!==goKey){goKey=d.go.key;m.setView([d.go.lat,d.go.lon],d.go.zoom||17);fitKey=d.fit;return}
 if(d.fit!==fitKey){fitKey=d.fit;if(pts.length===1)m.setView(pts[0],17);else if(pts.length>1)m.fitBounds(L.latLngBounds(pts).pad(.25),{maxZoom:18})}
}
function onMsg(e){try{var d=typeof e.data==='string'?JSON.parse(e.data):e.data;if(d&&d.pfuma)draw(d)}catch(x){}}
window.addEventListener('message',onMsg);document.addEventListener('message',onMsg);post({ready:1});
}
</script></body></html>`;

export default function CollarMap({ paddocks = [], collars = [], track = [], trails = null, draw = null, me = null, goto = null, fit = 0, onSelect, height = 320 }) {
  const ref = useRef(null);
  const ready = useRef(false);
  const [failed, setFailed] = useState(null);
  const payload = useMemo(() => JSON.stringify({
    pfuma: 1, fit: String(fit),
    paddocks: paddocks.map(p => ({ name: p.name, polygon: p.polygon })),
    collars: collars.map(c => ({ id: c.id, last_lat: c.last_lat, last_lon: c.last_lon, display_name: c.display_name,
      color: STATUS_COLOR[c.status] || '#78716C' })),
    track, trails, me, go: goto,
    draw: draw ? draw.points : null,
  }), [paddocks, collars, track, trails, draw, me, goto, fit]);
  const latest = useRef(payload);
  latest.current = payload;
  const drawRef = useRef(draw);
  drawRef.current = draw;

  const send = (s) => {
    if (Platform.OS === 'web') ref.current?.contentWindow?.postMessage(s, '*');
    else ref.current?.postMessage(s);
  };
  const onMessage = (raw) => {
    let d; try { d = JSON.parse(raw); } catch { return; }
    if (d.failed) setFailed(d.failed);
    if (d.ready) { ready.current = true; send(latest.current); }
    if (d.select != null && onSelect) onSelect(d.select);
    const dr = drawRef.current;
    // Updaters, so two quick taps both land even before the screen re-renders.
    if (dr && d.tap) dr.onChange(prev => [...prev, d.tap]);
    if (dr && d.move) dr.onChange(prev => (prev[d.move.i] ? prev.map((p, i) => (i === d.move.i ? d.move.p : p)) : prev));
    if (dr && d.tooFar && dr.onTooFar) dr.onTooFar();
  };
  useEffect(() => { if (ready.current) send(payload); }, [payload]);

  // Browser build (used for testing): same page in an iframe.
  useEffect(() => {
    if (Platform.OS !== 'web') return undefined;
    const h = (e) => { if (e.source === ref.current?.contentWindow) onMessage(typeof e.data === 'string' ? e.data : JSON.stringify(e.data)); };
    window.addEventListener('message', h);
    return () => window.removeEventListener('message', h);
  });

  if (Platform.OS === 'web') {
    return (
      <View style={{ height, borderRadius: 14, overflow: 'hidden' }}>
        <iframe ref={ref} srcDoc={HTML} title="Collar map" style={{ border: 0, width: '100%', height: '100%' }} />
        {failed && (
          <View style={{ position: 'absolute', left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(41,35,30,0.88)', padding: 10 }}>
            <Text style={{ color: '#fff', fontSize: 12 }}>The map couldn&apos;t load. Check your internet connection; the list below still works.</Text>
          </View>
        )}
      </View>
    );
  }
  return (
    <View style={{ height, borderRadius: 14, overflow: 'hidden' }}>
      <WebView ref={ref} originWhitelist={['*']} source={{ html: HTML, baseUrl: 'https://pfuma.local/' }}
        onMessage={(e) => onMessage(e.nativeEvent.data)} javaScriptEnabled domStorageEnabled
        nestedScrollEnabled setSupportMultipleWindows={false} />
      {failed && (
        <View style={{ position: 'absolute', left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(41,35,30,0.88)', padding: 10 }}>
          <Text style={{ color: '#fff', fontSize: 12 }}>The map couldn&apos;t load. Check your internet connection; the list below still works.</Text>
        </View>
      )}
    </View>
  );
}
