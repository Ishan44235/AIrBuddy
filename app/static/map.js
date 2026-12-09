/* Satellite / topo / sectional map with live radar, SIGMETs/G-AIRMETs, stations and the route.
   Leaflet is vendored in /static/vendor/leaflet, so the map code works without a CDN. */
const PFMap = (() => {
  const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services";
  const BASES = {
    "Satellite": { url: `${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`, attr: "Imagery © Esri, Maxar, Earthstar Geographics", max: 19, shade: true },
    "Topographic": { url: `${ESRI}/World_Topo_Map/MapServer/tile/{z}/{y}/{x}`, attr: "© Esri, USGS, NOAA", max: 19 },
    "VFR sectional": { url: "https://tiles.arcgis.com/tiles/ssFJjBXIUyZDrSYZ/arcgis/rest/services/VFR_Sectional/MapServer/tile/{z}/{y}/{x}", attr: "FAA VFR Sectional", max: 12 },
  };
  const radarUrl = () => `https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png?t=${Math.floor(Date.now() / 300000)}`;
  const CAT = { VFR: "#22C55E", MVFR: "#3B82F6", IFR: "#EF4444", LIFR: "#D946EF" };
  const RISK = p => p == null ? "#94A3B8" : p > 90 ? "#EF4444" : p >= 50 ? "#F5A524" : "#22C55E";
  const pref = (k, d) => { try { const v = localStorage.getItem("pf_map_" + k); return v == null ? d : JSON.parse(v); } catch { return d; } };
  const save = (k, v) => { try { localStorage.setItem("pf_map_" + k, JSON.stringify(v)); } catch {} };
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const maps = {};
  let advCache = null, advAt = 0;

  async function advisories() {
    if (advCache && Date.now() - advAt < 300000) return advCache;
    const r = await fetch("/api/advisories").then(r => r.json()).catch(() => []);
    advCache = Array.isArray(r) ? r : []; advAt = Date.now();
    return advCache;
  }

  function create(el, { compact = false, editor = false } = {}) {
    if (!window.L || !el) return null;
    if (maps[el.id]) { maps[el.id].map.remove(); delete maps[el.id]; }
    const map = L.map(el, { zoomControl: !compact, attributionControl: true, scrollWheelZoom: !compact, preferCanvas: false });
    const smallLegend = compact || editor;
    const baseLayers = {}, shade = L.tileLayer(`${ESRI}/Elevation/World_Hillshade/MapServer/tile/{z}/{y}/{x}`, { opacity: 0.35, maxZoom: 16, attribution: "Hillshade © Esri" });
    const labels = L.tileLayer(`${ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}`, { maxZoom: 19, opacity: 0.9 });
    for (const [name, b] of Object.entries(BASES)) baseLayers[name] = L.tileLayer(b.url, { attribution: b.attr, maxZoom: b.max, maxNativeZoom: b.max });
    const radar = L.tileLayer(radarUrl(), { opacity: 0.6, attribution: "Radar: NEXRAD via Iowa Environmental Mesonet", zIndex: 20 });
    const adv = L.layerGroup(), stations = L.layerGroup(), route = L.layerGroup();
    const base = BASES[pref("base", "Satellite")] ? pref("base", "Satellite") : "Satellite";
    baseLayers[base].addTo(map);
    if (BASES[base].shade) { shade.addTo(map); labels.addTo(map); }
    if (pref("radar", true)) radar.addTo(map);
    if (pref("adv", true)) adv.addTo(map);
    stations.addTo(map); route.addTo(map);
    const over = { "Radar (live NEXRAD)": radar, "SIGMET / G-AIRMET": adv, "Terrain shading": shade, "Place names": labels, "Weather stations": stations };
    L.control.layers(baseLayers, over, { collapsed: true, position: "topright" }).addTo(map);
    map.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    L.control.scale({ imperial: true, metric: false, position: "bottomleft" }).addTo(map);
    map.on("baselayerchange", e => { save("base", e.name); const s = BASES[e.name]?.shade; s ? (shade.addTo(map), labels.addTo(map)) : (map.removeLayer(shade), map.removeLayer(labels)); });
    map.on("overlayadd overlayremove", e => {
      if (e.layer === radar) save("radar", e.type === "overlayadd");
      if (e.layer === adv) save("adv", e.type === "overlayadd");
    });
    const legend = L.control({ position: "bottomright" });
    legend.onAdd = () => {
      const d = L.DomUtil.create("div", "pf-legend");
      d.innerHTML = smallLegend ? `<span><i style="background:${CAT.VFR}"></i>VFR</span><span><i style="background:${CAT.MVFR}"></i>MVFR</span><span><i style="background:${CAT.IFR}"></i>IFR</span><span><i style="background:${CAT.LIFR}"></i>LIFR</span>`
        : `<span><i style="background:${CAT.VFR}"></i>VFR</span><span><i style="background:${CAT.MVFR}"></i>MVFR</span><span><i style="background:${CAT.IFR}"></i>IFR</span><span><i style="background:${CAT.LIFR}"></i>LIFR</span>
           <span><b style="border-color:#FF3B30"></b>Conv SIGMET</span><span><b style="border-color:#B26BFF"></b>IFR</span><span><b style="border-color:#E68A5C"></b>Mtn obscn</span>
           <span><b style="border-color:#FFB020"></b>Turb</span><span><b style="border-color:#4FC3F7"></b>Icing</span><span class="rad">Radar: light → heavy</span>`;
      L.DomEvent.disableClickPropagation(d); return d;
    };
    legend.addTo(map);
    const timer = setInterval(() => radar.setUrl(radarUrl()), 300000);        // radar frames update every 5 min
    map.on("unload", () => clearInterval(timer));
    const m = { map, adv, stations, route, compact };
    maps[el.id] = m;
    map.setView([40.8, -77.8], 8);
    drawAdvisories(m);
    return m;
  }

  async function drawAdvisories(m) {
    const list = await advisories();
    m.adv.clearLayers();
    for (const a of list) {
      if (!a.coords || a.coords.length < 3) continue;
      const conv = a.hazard === "CONVECTIVE";
      L.polygon(a.coords, { color: a.color, weight: conv ? 3 : 2, dashArray: conv ? null : "6 5", fillColor: a.color, fillOpacity: conv ? 0.18 : 0.07 })
        .bindPopup(`<b>${esc(a.kind)} ${esc(a.hazard)}</b><div class="pf-raw">${esc(a.raw)}</div>`).addTo(m.adv);
    }
  }

  const icon = (cls, html, size = [18, 18]) => L.divIcon({ className: "pf-ic " + cls, html, iconSize: size, iconAnchor: [size[0] / 2, size[1] / 2] });

  function waypoints(m, wps) {
    for (const w of wps) {
      const vor = w.kind === "vor";
      L.marker([w.lat, w.lon], { icon: icon(vor ? "vor" : "apt", vor ? `<svg viewBox="0 0 20 20"><path d="M6 2h8l4 8-4 8H6l-4-8z" /><circle cx="10" cy="10" r="2"/></svg>` : "", vor ? [20, 20] : [16, 16]), keyboard: false })
        .bindTooltip(w.id, { permanent: true, direction: "right", offset: [10, 0], className: "pf-tip" })
        .bindPopup(`<b>${esc(w.id)}</b> ${esc(w.name || "")}`).addTo(m.route);
    }
  }

  function stationLayer(m, list) {
    m.stations.clearLayers();
    for (const s of list) {
      const c = CAT[s.cat] || "#94A3B8";
      const pop = s.raw ? `<b>${esc(s.id)}</b> <span style="color:${c}">${esc(s.cat)}</span>${s.trend ? " ▼ worsening" : ""}
        <div class="pf-raw">${esc(s.raw)}</div>${s.taf ? `<div class="pf-raw">${esc(s.taf)}</div>` : ""}${s.age_min != null ? `<div class="pf-age">METAR ${s.age_min} min old</div>` : ""}` : `<b>${esc(s.id)}</b> ${esc(s.cat)}`;
      L.circleMarker([s.lat, s.lon], { radius: 7, color: "#0B0F17", weight: 2, fillColor: c, fillOpacity: 1 })
        .bindTooltip(`${s.id} ${s.cat}`, { direction: "top", offset: [0, -6], className: "pf-tip" }).bindPopup(pop).addTo(m.stations);
    }
  }

  /* Live view while the briefing is computed: route first, then stations. */
  function live(m, data) {
    if (!m) return;
    if (data.waypoints) {
      m.route.clearLayers();
      const ll = data.waypoints.map(w => [w.lat, w.lon]);
      L.polyline(ll, { color: "#0B0F17", weight: 8, opacity: 0.7 }).addTo(m.route);
      L.polyline(ll, { color: "#F8FAFC", weight: 3, dashArray: "8 7" }).addTo(m.route);
      waypoints(m, data.waypoints);
      m.map.fitBounds(L.latLngBounds(ll).pad(0.25));
    }
    if (data.stations) stationLayer(m, data.stations);
  }

  /* Finished briefing: route coloured by risk at each point, worst point, stations with METAR/TAF. */
  function brief(m, b) {
    if (!m) return;
    m.route.clearLayers();
    const pts = b.route.points, ll = pts.map(p => [p.lat, p.lon]);
    L.polyline(ll, { color: "#0B0F17", weight: 11, opacity: 0.75 }).addTo(m.route);
    for (let i = 1; i < pts.length; i++) {
      const pct = Math.max(pts[i - 1].risk ?? -1, pts[i].risk ?? -1);
      L.polyline([ll[i - 1], ll[i]], { color: RISK(pct < 0 ? null : pct), weight: 6, opacity: 0.95 })
        .bindTooltip(`NM ${pts[i].nm} · ETA ${pts[i].eta.slice(11, 16)}Z${pts[i].cloud_msl ? ` · cloud ${Math.round(pts[i].cloud_msl).toLocaleString()} ft MSL` : ""}${pts[i].terrain != null ? ` · terrain ${Math.round(pts[i].terrain).toLocaleString()} ft` : ""}`, { sticky: true, className: "pf-tip" })
        .addTo(m.route);
    }
    waypoints(m, b.route.waypoints || [{ id: b.plan.dep, kind: "apt", ...b.route.dep }, { id: b.plan.arr, kind: "apt", ...b.route.arr }]);
    if (b.risk) {
      const w = pts.reduce((a, p) => Math.abs(p.nm - b.risk.at_nm) < Math.abs(a.nm - b.risk.at_nm) ? p : a, pts[0]);
      L.marker([w.lat, w.lon], { icon: icon("worst", "!", [24, 24]) }).bindPopup(`<b>Highest risk</b>: ${esc(b.risk.band)} near ${esc(b.risk.station)}<br>${(b.risk.reasons || []).map(esc).join(", ")}`).addTo(m.route);
    }
    for (const o of b.ways_out || []) {
      const s = b.route.stations.find(x => x.id === o.id);
      if (s) L.marker([s.lat, s.lon], { icon: icon("out", "↩", [20, 20]) }).bindPopup(`<b>Way out: ${esc(o.id)}</b><br>${String(o.brg).padStart(3, "0")}° · ${o.nm} NM · ${o.min} min`).addTo(m.route);
    }
    stationLayer(m, b.route.stations);
    m.map.fitBounds(L.latLngBounds(ll).pad(m.compact ? 0.15 : 0.2));
  }

  /* Editable route preview on the Plan screen (no weather yet). h = {add(lat, lon, id), remove(i), move(i, lat, lon)} */
  const LEGC = { ok: "#F8FAFC", near: "#F5A524", bad: "#EF4444" };
  function editor(m, d, h) {
    if (!m) return;
    m.route.clearLayers(); m.stations.clearLayers();
    if (!m.vors) { m.vors = L.layerGroup().addTo(m.map); }
    m.vors.clearLayers();
    const wps = d.waypoints, ll = wps.map(w => [w.lat, w.lon]);
    for (const v of d.vors || []) {
      L.marker([v.lat, v.lon], { icon: icon("vor cand", `<svg viewBox="0 0 20 20"><path d="M6 2h8l4 8-4 8H6l-4-8z" /><circle cx="10" cy="10" r="2"/></svg>`, [16, 16]) })
        .bindTooltip(`${v.id} · click to fly over it`, { direction: "top", className: "pf-tip" })
        .on("click", e => { L.DomEvent.stop(e); h.add(v.lat, v.lon, v.id); }).addTo(m.vors);
    }
    L.polyline(ll, { color: "#0B0F17", weight: 9, opacity: 0.7, interactive: false }).addTo(m.route);
    d.legs.forEach((g, i) => {
      L.polyline([ll[i], ll[i + 1]], { color: LEGC[g.status] || "#CBD5E1", weight: 4, dashArray: g.status ? null : "8 7" })
        .bindTooltip(`${g.from} → ${g.to} · ${g.nm} NM · ${String(g.trk).padStart(3, "0")}°${g.hi_ft != null ? ` · terrain up to ${g.hi_ft.toLocaleString()} ft` : ""}`, { sticky: true, className: "pf-tip" })
        .on("click", e => { L.DomEvent.stop(e); h.add(e.latlng.lat, e.latlng.lng); })
        .addTo(m.route);
    });
    let n = 0;
    wps.forEach((w, i) => {
      const end = i === 0 || i === wps.length - 1, vor = w.kind === "vor", user = w.kind === "user";
      const label = user ? `WP${++n}` : w.id;
      const html = vor ? `<svg viewBox="0 0 20 20"><path d="M6 2h8l4 8-4 8H6l-4-8z" /><circle cx="10" cy="10" r="2"/></svg>` : "";
      const mk = L.marker([w.lat, w.lon], { draggable: !end, icon: icon(vor ? "vor" : user ? "user" : "apt", html, vor ? [20, 20] : [16, 16]) })
        .bindTooltip(label, { permanent: true, direction: "right", offset: [10, 0], className: "pf-tip" }).addTo(m.route);
      if (!end) {
        const box = L.DomUtil.create("div", "pf-pop");
        box.innerHTML = `<b>${esc(label)}</b> ${esc(user ? "map point" : w.name || "")}<br><button class="pf-rm">Remove from route</button>`;
        box.querySelector("button").onclick = () => h.remove(i - 1);
        mk.bindPopup(box);
        mk.on("dragend", e => { const p = e.target.getLatLng(); h.move(i - 1, p.lat, p.lng); });
      }
    });
    if (!m._clickBound) { m.map.on("click", e => m._onclick && m._onclick(e)); m._clickBound = true; }
    m._onclick = e => h.add(e.latlng.lat, e.latlng.lng);
    const key = wps[0].id + wps.at(-1).id;
    if (m._key !== key) { m.map.invalidateSize(); m.map.fitBounds(L.latLngBounds(ll), { paddingTopLeft: [40, 40], paddingBottomRight: [60, 70] }); m._key = key; }
  }

  function resize() { Object.values(maps).forEach(m => m.map.invalidateSize()); }
  window.addEventListener("resize", resize);
  return { create, live, brief, editor, resize, ready: () => !!window.L };
})();
