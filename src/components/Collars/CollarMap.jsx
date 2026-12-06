import React, { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';

// Status → dot colour. Kept in one place so the map, the list and the
// legend always agree.
export const STATUS_COLOR = {
  inside: '#2E7D32',
  edge: '#D97706',
  outside: '#DC2626',
  quiet: '#78716C',
  waiting: '#A8A29E',
  no_paddock: '#7A3F0B',
  paused: '#64748B',
};

// Trails get their own colours so two animals' paths never look like one.
const TRAIL_COLORS = ['#2563EB', '#9333EA', '#0891B2', '#DB2777', '#4F46E5', '#0D9488'];
export const trailColor = (i) => TRAIL_COLORS[i % TRAIL_COLORS.length];

const ZIMBABWE = [[-22.4, 25.2], [-15.6, 33.1]];
// Corners tapped further out than this would land tens of metres off.
export const DRAW_MIN_ZOOM = 15;

const esc = (s) => String(s ?? '').replace(/[<>&"]/g, '');

const dot = (color, label, selected, heading) => L.divIcon({
  className: '',
  iconSize: [0, 0],
  html: `<div style="transform:translate(-50%,-50%);display:flex;flex-direction:column;align-items:center;pointer-events:auto;cursor:pointer">
    <div style="position:relative;width:${selected ? 24 : 18}px;height:${selected ? 24 : 18}px">
      ${heading != null ? `<div style="position:absolute;left:50%;top:50%;width:0;height:0;transform:translate(-50%,-50%) rotate(${heading}deg)">
        <div style="position:absolute;left:-5px;top:${selected ? -23 : -19}px;border-left:5px solid transparent;border-right:5px solid transparent;border-bottom:8px solid ${color}"></div></div>` : ''}
      <div style="width:100%;height:100%;border-radius:999px;background:${color};border:3px solid #fff;
        box-shadow:0 0 0 ${selected ? 3 : 1}px ${selected ? color : 'rgba(0,0,0,.35)'},0 2px 6px rgba(0,0,0,.4)"></div>
    </div>
    <div style="margin-top:3px;padding:1px 6px;border-radius:6px;background:rgba(255,255,255,.94);font:600 11px/1.4 system-ui;
      color:#1c1917;white-space:nowrap;box-shadow:0 1px 3px rgba(0,0,0,.25)">${esc(label)}</div>
  </div>`,
});

const corner = (n) => L.divIcon({
  className: '',
  iconSize: [0, 0],
  html: `<div style="transform:translate(-50%,-50%);width:28px;height:28px;border-radius:999px;background:#fff;
    border:3px solid #7A3F0B;display:flex;align-items:center;justify-content:center;font:700 12px system-ui;color:#7A3F0B;
    box-shadow:0 2px 6px rgba(0,0,0,.4);cursor:grab">${n}</div>`,
});

const stopGlide = (marker) => { if (marker._pfAnim) { cancelAnimationFrame(marker._pfAnim); marker._pfAnim = null; } };

/** Slide a marker to a new position instead of jumping (ms). */
function glide(marker, to, ms = 900) {
  stopGlide(marker);
  const from = marker.getLatLng();
  if (Math.abs(from.lat - to[0]) < 1e-9 && Math.abs(from.lng - to[1]) < 1e-9) return;
  const t0 = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - t0) / ms);
    const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; // ease in-out
    marker.setLatLng([from.lat + (to[0] - from.lat) * e, from.lng + (to[1] - from.lng) * e]);
    marker._pfAnim = t < 1 ? requestAnimationFrame(step) : null;
  };
  marker._pfAnim = requestAnimationFrame(step);
}

/**
 * Satellite map of paddocks and collars.
 * - `trails` {collarId: [[lat, lon, ...], ...]} draws each animal's recent path.
 * - `track` [{lat, lon, dist_m}] draws one detailed path (red dots = outside).
 * - `followId` keeps that collar centred as it moves.
 * - `draw` {points, onChange, onTooFar} turns taps into paddock corners.
 */
export default function CollarMap({
  paddocks = [], collars = [], track = [], trails, selectedId, onSelectCollar, followId,
  draw, fitKey, className = 'h-[420px]',
}) {
  const el = useRef(null);
  const map = useRef(null);
  const layers = useRef({});
  const markers = useRef(new Map());
  const drawRef = useRef(draw);
  drawRef.current = draw;
  const selectRef = useRef(onSelectCollar);
  selectRef.current = onSelectCollar;

  useEffect(() => {
    const m = L.map(el.current, { zoomControl: true, attributionControl: true, tap: true, maxZoom: 22 });
    // Detailed imagery stops at zoom 17 in parts of Zimbabwe (zoom 18 shows
    // "Map data not yet available" even in Marondera). Past 17 Leaflet
    // enlarges the last real tiles, so you can still zoom in to see 1 m moves.
    const sat = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      maxZoom: 22, maxNativeZoom: 17, attribution: 'Imagery © Esri',
    });
    const labels = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}', { maxZoom: 22, maxNativeZoom: 17 });
    const streets = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 22, maxNativeZoom: 19, attribution: '© OpenStreetMap',
    });
    const satellite = L.layerGroup([sat, labels]).addTo(m);
    L.control.layers({ 'Satellite': satellite, 'Map': streets }, null, { position: 'topright' }).addTo(m);
    L.control.scale({ metric: true, imperial: false, maxWidth: 140, position: 'bottomright' }).addTo(m);
    m.fitBounds(ZIMBABWE);
    m.on('click', (e) => {
      const d = drawRef.current;
      if (!d) return;
      if (m.getZoom() < DRAW_MIN_ZOOM) { d.onTooFar && d.onTooFar(); return; }
      d.onChange([...d.points, [+e.latlng.lat.toFixed(7), +e.latlng.lng.toFixed(7)]]);
    });
    layers.current = {
      paddocks: L.layerGroup().addTo(m),
      trails: L.layerGroup().addTo(m),
      track: L.layerGroup().addTo(m),
      collars: L.layerGroup().addTo(m),
      draw: L.layerGroup().addTo(m),
    };
    map.current = m;
    // The map is often created inside a box that is still sizing itself (a
    // modal opening, a phone layout settling). Re-measure whenever the box
    // changes size, or Leaflet never asks for the tiles that are now visible.
    const ro = new ResizeObserver(() => m.invalidateSize());
    ro.observe(el.current);
    const ms = markers.current;
    return () => { ro.disconnect(); ms.forEach(stopGlide); ms.clear(); m.remove(); map.current = null; };
  }, []);

  // Paddocks
  useEffect(() => {
    const g = layers.current.paddocks; if (!g) return;
    g.clearLayers();
    paddocks.forEach(p => {
      L.polygon(p.polygon, { color: '#FACC15', weight: 3, fillColor: '#FACC15', fillOpacity: 0.12, interactive: false })
        .bindTooltip(p.name, { permanent: true, direction: 'center', className: 'pf-paddock-label' }).addTo(g);
    });
  }, [paddocks]);

  // Collars: one persistent marker each, gliding to new positions.
  useEffect(() => {
    const g = layers.current.collars; if (!g) return;
    const seen = new Set();
    collars.filter(c => c.last_lat != null).forEach(c => {
      seen.add(c.id);
      const pos = [Number(c.last_lat), Number(c.last_lon)];
      const sel = c.id === selectedId;
      const color = STATUS_COLOR[c.status] || '#78716C';
      const key = `${color}|${c.display_name}|${sel}|${c.heading ?? ''}`;
      let mk = markers.current.get(c.id);
      if (!mk) {
        mk = L.marker(pos, { icon: dot(color, c.display_name, sel, c.heading), keyboard: false })
          .on('click', () => selectRef.current && selectRef.current(c.id)).addTo(g);
        mk._pfKey = key;
        markers.current.set(c.id, mk);
      } else {
        if (mk._pfKey !== key) { mk.setIcon(dot(color, c.display_name, sel, c.heading)); mk._pfKey = key; }
        glide(mk, pos);
      }
      mk.setZIndexOffset(sel ? 1000 : 0);
    });
    markers.current.forEach((mk, id) => {
      if (!seen.has(id)) { stopGlide(mk); g.removeLayer(mk); markers.current.delete(id); }
    });
    // Follow mode: keep the chosen animal in view as it walks.
    const f = followId != null && collars.find(c => c.id === followId && c.last_lat != null);
    if (f && map.current) {
      const p = L.latLng(Number(f.last_lat), Number(f.last_lon));
      const b = map.current.getBounds().pad(-0.25);
      if (!b.contains(p)) map.current.panTo(p, { animate: true, duration: 0.8 });
    }
  }, [collars, selectedId, followId]);

  // Recent trails of every collar
  useEffect(() => {
    const g = layers.current.trails; if (!g) return;
    g.clearLayers();
    if (!trails) return;
    collars.forEach((c, i) => {
      const t = trails[c.id] || trails[String(c.id)];
      if (!t || t.length < 2) return;
      const pts = t.map(p => [p[0], p[1]]);
      const sel = c.id === selectedId;
      L.polyline(pts, { color: '#fff', weight: sel ? 7 : 5, opacity: 0.55, interactive: false }).addTo(g);
      L.polyline(pts, { color: trailColor(i), weight: sel ? 4 : 2.5, opacity: sel ? 1 : 0.8, interactive: false }).addTo(g);
      if (sel) {
        t.forEach(p => {
          L.circleMarker([p[0], p[1]], {
            radius: 3, weight: 1, color: '#fff', fillOpacity: 1,
            fillColor: p[3] != null && p[3] < 0 ? '#DC2626' : trailColor(i), interactive: false,
          }).addTo(g);
        });
      }
    });
  }, [trails, collars, selectedId]);

  // One detailed path (the "Paddocks & collars" view)
  useEffect(() => {
    const g = layers.current.track; if (!g) return;
    g.clearLayers();
    if (track.length > 1) {
      L.polyline(track.map(p => [p.lat, p.lon]), { color: '#fff', weight: 5, opacity: 0.7, interactive: false }).addTo(g);
      L.polyline(track.map(p => [p.lat, p.lon]), { color: '#2563EB', weight: 3, dashArray: '6 6', interactive: false }).addTo(g);
    }
    track.forEach(p => {
      if (p.dist_m != null && p.dist_m < 0) {
        L.circleMarker([p.lat, p.lon], { radius: 4, color: '#DC2626', fillOpacity: 1, weight: 1, interactive: false }).addTo(g);
      }
    });
  }, [track]);

  // Draw mode
  useEffect(() => {
    const g = layers.current.draw; if (!g) return;
    g.clearLayers();
    if (!draw) return;
    const pts = draw.points;
    if (pts.length >= 2) {
      L.polygon(pts, { color: '#FACC15', weight: 3, dashArray: pts.length < 3 ? '6 6' : null, fillOpacity: 0.15, interactive: false }).addTo(g);
    }
    pts.forEach((p, i) => {
      L.marker(p, { icon: corner(i + 1), draggable: true, keyboard: false })
        .on('dragend', (e) => {
          const ll = e.target.getLatLng();
          const next = pts.slice(); next[i] = [+ll.lat.toFixed(7), +ll.lng.toFixed(7)];
          drawRef.current.onChange(next);
        })
        .addTo(g);
    });
  }, [draw]);

  // Zoom to what matters when asked (first load, a new paddock, "show on map",
  // a place search). {lat, lon, zoom, exact} goes to that spot.
  useEffect(() => {
    const m = map.current; if (!m || fitKey == null) return;
    if (typeof fitKey === 'object' && fitKey.lat != null) {
      m.setView([fitKey.lat, fitKey.lon], fitKey.exact ? fitKey.zoom : Math.max(m.getZoom(), fitKey.zoom || 17));
      return;
    }
    const pts = [
      ...paddocks.flatMap(p => p.polygon),
      ...collars.filter(c => c.last_lat != null).map(c => [Number(c.last_lat), Number(c.last_lon)]),
      ...(draw ? draw.points : []),
    ];
    if (pts.length === 1) m.setView(pts[0], 18);
    else if (pts.length > 1) m.fitBounds(L.latLngBounds(pts).pad(0.25), { maxZoom: 19 });
  }, [fitKey]); // eslint-disable-line react-hooks/exhaustive-deps

  return <div ref={el} className={`w-full rounded-2xl overflow-hidden border border-gray-200 z-0 ${className}`} role="application" aria-label="Map of your paddocks and collars" />;
}
