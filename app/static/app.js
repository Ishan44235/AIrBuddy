/* PreFlight Copilot frontend. Renders the Briefing JSON from /api/briefing.
   No framework, no build step. Minimums + pilot profile live in localStorage. */
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
const S = { view: "plan", brief: null, mins: null, defaults: null, local: false, busy: false, error: "", steps: [], t0: 0 };
const STEPS = [
  ["airports", "Finding the airports"],
  ["route", "Plotting the route"],
  ["weather", "Fetching METARs and TAFs along the route"],
  ["terrain", "Checking terrain under the route"],
  ["rules", "Checking your minimums at each point's ETA"],
  ["risk", "Scoring risk against past weather accidents"],
  ["fix", "Looking for a better departure time"],
  ["outs", "Finding ways out"],
];
function resetSteps() { S.steps = STEPS.map(([id, label]) => ({ id, label, state: "pending", detail: "" })); S.t0 = performance.now(); }
function progressHtml() {
  const secs = ((performance.now() - S.t0) / 1000).toFixed(1);
  return `<ol class="steps" aria-live="polite">${S.steps.map(s => `
    <li class="st ${s.state}"><span class="dot" aria-hidden="true"></span>
      <span class="txt"><span class="lab">${esc(s.label)}</span>${s.detail ? `<span class="det">${esc(s.detail)}</span>` : ""}</span></li>`).join("")}
    </ol><div class="elapsed mono">${secs} s</div>`;
}
function paintProgress() { const el = $("#progress"); if (el) el.innerHTML = progressHtml(); }
setInterval(() => { if (S.busy) paintProgress(); }, 200);

const fmt = {
  ft: v => v == null ? "none" : Math.round(v).toLocaleString("en-US"),
  sm: v => v == null ? "—" : (v >= 10 ? "10" : (+v).toFixed(v % 1 ? 1 : 0)),
  wind: (d, s, g) => s == null ? "—" : `${d == null ? "VRB" : String(Math.round(d)).padStart(3, "0")}/${Math.round(s)}${g ? "G" + Math.round(g) : ""}`,
  z: iso => { const d = new Date(iso); return S.local ? d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", hour12: false}) + "L"
                                                       : d.toISOString().slice(11, 16).replace(":", "") + "Z"; },
};

/* ---------------- header: tabs, clock, night ---------------- */
function setView(v) {
  S.view = v;
  document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  render();
}
document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => setView(b.dataset.view));
$("#clockBtn").onclick = () => { S.local = !S.local; tick(); render(); };
$("#nightBtn").onclick = e => {
  const on = !document.body.classList.contains("night");
  document.body.classList.toggle("night", on); e.currentTarget.setAttribute("aria-pressed", on); store.set("night", on);
};
if (store.get("night", false)) { document.body.classList.add("night"); $("#nightBtn").setAttribute("aria-pressed", true); }
function tick() { $("#clockBtn").textContent = fmt.z(new Date().toISOString()); }
setInterval(tick, 15000); tick();

/* ---------------- plan ---------------- */
function localInputValue(d) {
  const p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
function planDefaults() {
  const soon = new Date(Date.now() + 30 * 60000); soon.setMinutes(Math.ceil(soon.getMinutes() / 15) * 15, 0, 0);
  return store.get("plan", { dep: "KUNV", arr: "KAOO", etd: localInputValue(soon), cruise: 3500, tas: 105, demo: false, route: "vor", via: "" })
}
function pilotDefaults() { return store.get("pilot", { total_h: "", h90: "", make_h: "", cert_level: 0, instrument: false }); }

function viewPlan() {
  const p = planDefaults(), pl = pilotDefaults();
  if (new Date(p.etd) < new Date()) { const s = new Date(Date.now() + 30 * 60000); p.etd = localInputValue(s); }
  return `
  <section class="card plan">
    <h1>Should you fly this route right now?</h1>
    <p class="lead">Enter the trip. PreFlight checks the weather along the whole route against your own minimums,
      looks at the cloud base over the terrain, and compares the conditions with past weather accidents.</p>
  </section>
  <form id="planForm" class="card" novalidate>
    <div class="form">
      <div class="field"><label for="dep">From</label><input id="dep" class="icao" list="aptList" value="${esc(p.dep)}" autocomplete="off" required></div>
      <div class="field"><label for="arr">To</label><input id="arr" class="icao" list="aptList" value="${esc(p.arr)}" autocomplete="off" required></div>
      <div class="field"><label for="etd">Departure (your local time)</label><input id="etd" type="datetime-local" value="${esc(p.etd)}" required></div>
      <div class="field"><label for="cruise">Cruise altitude, ft MSL</label><input id="cruise" type="number" step="500" min="1000" max="17500" value="${p.cruise}"></div>
      <div class="field"><div class="lblrow"><label for="acsel">Aircraft</label>
        <button type="button" class="link sm" data-goto="aircraft">${acEdited(acCurrent().model) ? "edited · change" : "numbers"}</button></div>
        <select id="acsel">${acOptions(acCurrent().model)}</select></div>
      <div class="field"><label for="rmode">Route</label><select id="rmode">
        <option value="vor" ${p.route !== "direct" ? "selected" : ""}>VOR to VOR</option><option value="direct" ${p.route === "direct" ? "selected" : ""}>Direct (GPS)</option><option value="custom" ${p.route === "custom" ? "selected" : ""}>Custom (as drawn)</option></select></div>
      <div class="field wide"><label for="via">Via (optional, in order: VOR idents or airport K-codes)</label><input id="via" class="icao" placeholder="VORs (SEG) or airports (KMDT)" value="${esc(p.via || "")}" autocomplete="off"></div>
    </div>
    <datalist id="aptList"></datalist>
    ${S.busy ? "" : `<div class="prevwrap"><div id="planMap" class="leaf plan"></div><div class="prevside" id="prevSide">${prevHtml(S.preview)}</div></div>`}
    <h3 class="lbl" style="margin:22px 0 12px">Your experience (optional, stays in this browser)</h3>
    <div class="form">
      <div class="field"><label for="total">Total hours</label><input id="total" type="number" min="0" value="${esc(pl.total_h)}"></div>
      <div class="field"><label for="h90">Hours last 90 days</label><input id="h90" type="number" min="0" value="${esc(pl.h90)}"></div>
      <div class="field"><label for="make">Hours in this aircraft type</label><input id="make" type="number" min="0" value="${esc(pl.make_h)}"></div>
      <div class="field"><label for="cert">Certificate</label><select id="cert">
        ${[["0","Student"],["1","Sport / Recreational"],["2","Private"],["3","Commercial"],["4","ATP"]].map(([v,t]) => `<option value="${v}" ${+pl.cert_level === +v ? "selected" : ""}>${t}</option>`).join("")}
      </select></div>
      <label class="check"><input id="inst" type="checkbox" ${pl.instrument ? "checked" : ""}> Instrument rated</label>
    </div>
    <div class="actions" style="margin-top:22px">
      <button class="btn primary" id="go" type="submit" ${S.busy ? "disabled" : ""}>${S.busy ? "Checking the route…" : "Get briefing"}</button>
      <label class="check"><input id="demo" type="checkbox" ${p.demo ? "checked" : ""}> Use sample weather (works offline)</label>
    </div>
    ${S.busy ? `<div class="livewrap"><div id="progress" class="progress">${progressHtml()}</div><div id="liveMap" class="leaf live"></div></div>` : ""}
    ${S.error ? `<p class="err" role="alert">${esc(S.error)}</p>` : ""}
  </form>`;
}

function bindPlan() {
  const f = $("#planForm"); if (!f) return;
  let t;
  ["dep", "arr"].forEach(id => $("#" + id).addEventListener("input", e => {
    clearTimeout(t); const q = e.target.value;
    t = setTimeout(async () => {
      if (q.length < 2) return;
      const r = await fetch(`/api/airports?q=${encodeURIComponent(q)}`).then(r => r.json()).catch(() => []);
      $("#aptList").innerHTML = r.map(a => `<option value="${esc(a.icao)}">${esc(a.icao)}${a.iata ? " / " + esc(a.iata) : ""} · ${esc(a.name)}${a.city ? ", " + esc(a.city) : ""}</option>`).join("");
    }, 200);
  }));
  f.onsubmit = e => { e.preventDefault(); submitPlan(); };
  const keep = () => store.set("plan", { ...planDefaults(), dep: $("#dep").value.trim().toUpperCase(), arr: $("#arr").value.trim().toUpperCase(),
    etd: $("#etd").value, cruise: +$("#cruise").value, demo: $("#demo").checked, route: $("#rmode").value, via: $("#via").value.toUpperCase() });
  f.addEventListener("change", keep);
  $("#acsel").onchange = e => { keep(); store.set("ac_model", e.target.value); render(); };
  document.querySelectorAll("[data-goto]").forEach(x => x.onclick = () => setView(x.dataset.goto));
  if (S.busy) S.liveMap = PFMap.create($("#liveMap"), { compact: true });
  else if ($("#planMap")) {
    S.planMap = PFMap.create($("#planMap"), { editor: true });
    if (S.preview) drawPreview();
    refreshPreview();
    let pt;
    ["dep", "arr"].forEach(id => $("#" + id).addEventListener("input", () => { clearTimeout(pt); pt = setTimeout(refreshPreview, 700); }));
    ["via", "rmode", "cruise"].forEach(id => $("#" + id).addEventListener("change", refreshPreview));
    $("#prevSide").addEventListener("click", e => { if (e.target.id === "autoRoute") { $("#rmode").value = "vor"; $("#via").value = ""; keep(); refreshPreview(); } });
  }
}

async function submitPlan(etdOverrideIso, cruiseOverride) {
  const p = {
    dep: $("#dep")?.value.trim().toUpperCase() ?? planDefaults().dep, arr: $("#arr")?.value.trim().toUpperCase() ?? planDefaults().arr,
    etd: $("#etd")?.value ?? planDefaults().etd, cruise: +($("#cruise")?.value ?? planDefaults().cruise),
    tas: acSpec().tas_kt, demo: $("#demo")?.checked ?? planDefaults().demo,
    route: $("#rmode")?.value ?? planDefaults().route ?? "vor", via: ($("#via")?.value ?? planDefaults().via ?? "").toUpperCase(),
  };
  const pl = $("#total") ? { total_h: $("#total").value, h90: $("#h90").value, make_h: $("#make").value,
                             cert_level: +$("#cert").value, instrument: $("#inst").checked } : pilotDefaults();
  if (cruiseOverride) p.cruise = cruiseOverride;
  if (!etdOverrideIso) { store.set("plan", p); store.set("pilot", pl); }
  const num = v => v === "" || v == null ? null : +v;
  const body = { dep: p.dep, arr: p.arr, etd_utc: etdOverrideIso || new Date(p.etd).toISOString(), cruise_ft: p.cruise,
                 cruise_ft: cruiseOverride || p.cruise, aircraft: acSpec(), demo: p.demo, mins: S.mins, route_mode: p.route,
                 via: p.via.split(/[\s,]+/).filter(Boolean),
                 pilot: { total_h: num(pl.total_h), h90: num(pl.h90), make_h: num(pl.make_h), cert_level: pl.cert_level, instrument: pl.instrument } };
  S.busy = true; S.error = ""; resetSteps(); render();
  try {
    const r = await fetch("/api/briefing/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok || !r.body) { const j = await r.json().catch(() => ({})); throw new Error(j.detail || `Server error ${r.status}`); }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "", result = null;
    while (!result) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim(); buf = buf.slice(nl + 1);
        if (!line) continue;
        const msg = JSON.parse(line);
        if (msg.type === "step") {
          const s = S.steps.find(x => x.id === msg.step);
          if (s) { s.state = msg.state; s.detail = msg.detail; }
          if (msg.data) PFMap.live(S.liveMap, msg.data);
          paintProgress();
        } else if (msg.type === "error") {
          const s = S.steps.find(x => x.state === "active"); if (s) { s.state = "fail"; s.detail = msg.detail; }
          throw new Error(msg.detail);
        } else if (msg.type === "result") { result = msg.data; }
      }
    }
    if (!result) throw new Error("The connection closed before the briefing finished. Try again.");
    S.brief = result; S.busy = false;
    document.querySelectorAll(".tabs button:disabled").forEach(b => b.disabled = false);
    setView("brief");
  } catch (err) { S.busy = false; S.error = err.message; setView("plan"); }
}

/* ---------------- route preview (Plan screen) ---------------- */
function formBody() {
  return { dep: $("#dep").value.trim().toUpperCase(), arr: $("#arr").value.trim().toUpperCase(), etd_utc: new Date().toISOString(),
           cruise_ft: +$("#cruise").value || 3500, aircraft: acSpec(), route_mode: $("#rmode").value,
           via: $("#via").value.toUpperCase().split(/[\s,]+/).filter(Boolean) };
}
let prevSeq = 0;
async function refreshPreview() {
  const body = formBody(); if (body.dep.length < 3 || body.arr.length < 3) return;
  const seq = ++prevSeq;
  const side = $("#prevSide"); if (side) side.classList.add("loading");
  try {
    const r = await fetch("/api/route/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (seq !== prevSeq) return;
    if (!r.ok) { S.preview = { error: j.detail || "Could not plan the route" }; }
    else S.preview = j;
  } catch { if (seq === prevSeq) S.preview = { error: "Route preview unavailable" }; }
  drawPreview();
}
function drawPreview() {
  const side = $("#prevSide"); if (!side) return;
  side.classList.remove("loading"); side.innerHTML = prevHtml(S.preview);
  if (S.preview && !S.preview.error) PFMap.editor(S.planMap, S.preview, { add: prevAdd, remove: prevRemove, move: prevMove });
}
const hav = (a, b) => { const R = 3440.065, p1 = a[0] * Math.PI / 180, p2 = b[0] * Math.PI / 180, dp = p2 - p1, dl = (b[1] - a[1]) * Math.PI / 180;
  return 2 * R * Math.asin(Math.sqrt(Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2)); };
function viaIds() { return S.preview.waypoints.slice(1, -1).map(w => w.id); }
function setVia(ids) { $("#via").value = ids.join(" "); $("#rmode").value = "custom"; $("#via").dispatchEvent(new Event("change", { bubbles: true })); }
function prevAdd(lat, lon, id) {
  const w = S.preview.waypoints.map(x => [x.lat, x.lon]), p = [lat, lon];
  let best = 0, cost = 1e9;
  for (let i = 0; i < w.length - 1; i++) { const c = hav(w[i], p) + hav(p, w[i + 1]) - hav(w[i], w[i + 1]); if (c < cost) { cost = c; best = i; } }
  const ids = viaIds(); ids.splice(best, 0, id || `${lat.toFixed(3)}/${lon.toFixed(3)}`); setVia(ids);
}
function prevRemove(i) { const ids = viaIds(); ids.splice(i, 1); setVia(ids); }
function prevMove(i, lat, lon) { const ids = viaIds(); ids[i] = `${lat.toFixed(3)}/${lon.toFixed(3)}`; setVia(ids); }
function prevHtml(d) {
  if (!d) return `<span class="lbl">Route preview</span><p class="dim">Enter From and To to see the route.</p>`;
  if (d.error) return `<span class="lbl">Route preview</span><p class="err" style="margin-top:10px">${esc(d.error)}</p>`;
  const hm = m => `${Math.floor(m / 60)}:${String(Math.round(m % 60)).padStart(2, "0")}`;
  let n = 0; const name = w => w.kind === "user" ? `WP${++n}` : w.id;
  const bad = d.legs.some(g => g.status === "bad"), near = d.legs.some(g => g.status === "near");
  return `<span class="lbl">Route preview · ${esc(d.how)}</span>
    <div class="prevpath mono">${d.waypoints.map(name).map(esc).join(" ")}</div>
    <div class="prevnums"><div><div class="k">Distance</div><div class="v mono">${d.total_nm} NM</div><small>direct ${d.direct_nm}</small></div>
      <div><div class="k">En route</div><div class="v mono">${hm(d.ete_min)}</div><small>${esc(d.aircraft)}</small></div>
      <div><div class="k">Top of climb</div><div class="v mono">NM ${d.profile.toc_nm}</div><small>${d.profile.top_ft.toLocaleString()} ft</small></div></div>
    ${!d.terrain_ok ? `<p class="note">No terrain data, so legs aren't checked against terrain.</p>`
      : bad ? `<p class="note bad">Red legs: terrain within 1,000 ft of your ${d.cruise_ft.toLocaleString()} ft cruise. Climb higher or reroute.</p>`
      : near ? `<p class="note">Amber legs: terrain within 2,000 ft of your cruise altitude.</p>` : `<p class="note ok">Every leg clears terrain by 2,000 ft or more at ${d.cruise_ft.toLocaleString()} ft.</p>`}
    <ul class="tips"><li>Click the map or a leg to add a waypoint</li><li>Click a <span class="hexi">⬡</span> VOR to fly over it</li><li>Drag a waypoint to move it; tap it to remove it</li></ul>
    ${d.how === "as drawn" || ($("#via") ? $("#via").value : planDefaults().via || "").trim() ? `<button type="button" class="link" id="autoRoute">Reset to automatic VOR route</button>` : ""}`;
}

/* ---------------- brief ---------------- */
function strip(b) {
  const p = b.plan;
  const via = (b.route.waypoints || []).slice(1, -1).map(w => w.id).join(" ");
  return `<span class="rt">${p.dep} <i>→</i> ${via ? `<small>${esc(via)}</small> <i>→</i> ` : ""}${p.arr}</span>
    <span><span class="k">ETD</span> ${fmt.z(p.etd_utc)}</span><span><span class="k">ETA</span> ${fmt.z(p.eta_utc)}</span>
    <span><span class="k">DIST</span> ${p.dist_nm} NM</span><span><span class="k">CRZ</span> ${p.cruise_ft.toLocaleString()}</span>
    ${p.aircraft ? `<span><span class="k">ACFT</span> ${esc(p.aircraft.model)}</span>` : ""}
    <span class="pill ${b.verdict}">${b.verdict}</span>`;
}

function aptCard(a, b, tag) {
  if (a.missing) return `<div class="card apt"><div class="hd"><span class="id">${a.icao}</span></div><p class="empty">No weather station within 15 NM of ${a.icao}. Check the nearest METAR yourself.</p></div>`;
  const chk = id => b.checks.find(c => c.id === `${tag}_${id}`)?.status;
  const cls = s => s === "EXCEEDED" ? "bad" : s === "CAUTION" ? "near" : "";
  const trend = b.checks.find(c => c.id === `${tag}_trend` && c.status === "CAUTION");
  const age = a.metar_age_min;
  return `<div class="card apt">
    <div class="hd">${sky(a.cat, a.ceil_ft, 24)}<span class="id">${a.icao}</span><span class="cat ${a.cat}">${a.cat}${a.cat !== a.cat_now ? " at " + (tag === "dep" ? "ETD" : "ETA") : ""}</span>
      <span class="when">${tag === "dep" ? "DEP" : "ARR"} ${fmt.z(a.when)} · ${a.source}${a.night ? " · night" : ""}<br>
      <span style="color:${age > 60 ? "var(--caution)" : "inherit"}">METAR ${age} min old</span></span></div>
    <div class="nums">
      <div><div class="lbl">CIG</div><div class="${cls(chk("ceiling"))}">${fmt.ft(a.ceil_ft)}</div></div>
      <div><div class="lbl">VIS</div><div class="${cls(chk("vis"))}">${fmt.sm(a.vis_sm)}</div></div>
      <div><div class="lbl">WIND</div><div>${fmt.wind(a.wdir, a.wspd, a.wgst)}</div></div>
      <div><div class="lbl">XWND ${a.xwind ? esc(a.xwind.rwy) : ""}</div><div class="${cls(chk("xwind")) || cls(chk("acxw"))}">${a.xwind ? a.xwind.kt : "—"}${a.xwind && a.xwind.max ? `<small class="lim"> / ${a.xwind.max} max</small>` : ""}</div></div>
    </div>
    ${trend ? `<div class="trend">▼ Worsening: ${esc(trend.value)}</div>` : ""}
  </div>`;
}

function viewBrief() {
  const b = S.brief; if (!b) return `<p class="empty">Plan a flight first.</p>`;
  const r = b.risk;
  const bullets = [...new Set(b.checks.filter(c => c.say && c.status !== "OK").map(c => c.say))].slice(3, 6);
  return `
  <section class="card verdict ${b.verdict}">
    <div class="grow">
      <h1>${b.verdict}</h1>
      ${b.reasons.length ? `<ol class="reasons">${b.reasons.map((x, i) => `<li><b>${i + 1}</b><span>${esc(x)}</span></li>`).join("")}</ol>`
                        : `<p style="font-size:18px;margin:14px 0 0">Everything checked is inside your minimums.</p>`}
      <div class="riskline">${r ? `Risk vs past weather accidents: <span class="${r.band}">${r.band}</span> (worst near ${esc(r.station)}, NM ${Math.round(r.at_nm)})${r.reasons.length ? " · " + r.reasons.map(esc).join(" · ") : ""}`
                                : `Risk model not loaded yet: verdict is from your minimums only.`}</div>
    </div>
    <div class="side fix">
      ${b.fix ? `<span class="lbl">Fastest fix</span>
        <div class="big">${b.fix.shift_min < 0 ? "Leave" : "Wait and leave"} at <b class="mono">${fmt.z(b.fix.etd_utc)}</b> → <b>${b.fix.verdict}</b></div>
        <button class="btn primary" id="refix">Re-plan for ${fmt.z(b.fix.etd_utc)}</button>`
        : `<span class="lbl">Fastest fix</span><div class="big">${b.verdict === "GO" ? "Nothing to fix." : "No departure time in the next 6 hours improves this. Consider another day or route."}</div>`}
      <button class="link" id="replan">Change the plan</button>
    </div>
  </section>
  <section class="card" style="padding:0;overflow:hidden">
    <div class="maphd"><span class="lbl">Route</span><span class="mono">${(b.route.waypoints || []).map(w => esc(w.id)).join(" ")}</span>
      <span class="mono dim">${esc(b.route.how || "")} · ${b.plan.dist_nm} NM${b.route.direct_nm && b.route.direct_nm < b.plan.dist_nm - 1 ? ` (direct ${b.route.direct_nm})` : ""}</span>
      <button class="link" data-goto="route">Full map</button></div>
    ${PFMap.ready() ? `<div id="briefMap" class="leaf sm"></div>` : `<div class="mapbox">${mapSvg(b)}</div>`}
  </section>
  ${altCard(b)}
  <section class="apts">${aptCard(b.dep, b, "dep")}${aptCard(b.arr, b, "arr")}</section>
  ${bullets.length ? `<section class="card"><span class="lbl">Also worth knowing</span><ul style="margin:10px 0 0;padding-left:20px;font-size:16px;line-height:1.6;color:var(--ink2)">${bullets.map(x => `<li>${esc(x)}</li>`).join("")}</ul></section>` : ""}
  <details class="card"><summary><span>All ${b.checks.length} checks and the raw weather behind them</span><span class="mono">Show</span></summary>
    <div class="tblwrap"><table class="tbl"><tbody>
      ${b.checks.map(c => `<tr><td>${esc(c.label)}</td><td><b>${esc(c.value)}</b></td><td style="color:var(--mute)">${esc(c.limit)}</td><td><span class="chip ${c.status}">${c.status}</span></td><td class="src">${esc(c.src)}</td></tr>`).join("")}
    </tbody></table></div>
    <div class="mono" style="padding:14px 20px;font-size:12px;color:var(--ink2);border-top:1px solid var(--line2);display:flex;flex-direction:column;gap:6px;word-break:break-word">
      ${[b.dep, b.arr].filter(a => !a.missing).map(a => `<div>${esc(a.metar)}</div>${a.taf ? `<div>${esc(a.taf)}</div>` : ""}`).join("")}
      <div style="color:var(--mute)">Weather: ${b.mode === "sample" ? "SAMPLE data (offline mode), not real" : "aviationweather.gov"} · generated ${fmt.z(b.generated_utc)}${r ? " · model: " + esc(r.model) : ""}</div>
    </div>
  </details>`;
}
function bindBrief() {
  $("#replan")?.addEventListener("click", () => setView("plan"));
  $("#refix")?.addEventListener("click", () => submitPlan(S.brief.fix.etd_utc));
  $("#useAlt")?.addEventListener("click", () => submitPlan(null, S.brief.plan.suggest.alt));
  document.querySelectorAll("[data-goto]").forEach(x => x.onclick = () => setView(x.dataset.goto));
  if ($("#briefMap")) PFMap.brief(PFMap.create($("#briefMap"), { compact: true }), S.brief);
}
function altCard(b) {
  const p = b.plan, s = p.suggest, pr = p.profile, ac = p.aircraft;
  if (!s || !pr) return "";
  const hm = m => `${Math.floor(m / 60)}:${String(Math.round(m % 60)).padStart(2, "0")}`;
  return `<section class="card altcard">
    <div class="alt-a"><span class="lbl">Altitude · ${esc(ac.name)}</span>
      <div class="altrow"><div><div class="k">Planned</div><div class="v mono">${p.cruise_ft.toLocaleString()}</div></div>
        <div><div class="k">Suggested</div><div class="v mono ${s.ok ? (s.same ? "okc" : "sug") : "bad"}">${s.ok ? s.alt.toLocaleString() : "none"}</div></div>
        <div><div class="k">Top of climb</div><div class="v mono">NM ${pr.toc_nm}<small> · ${pr.toc_min} min</small></div></div>
        <div><div class="k">Start descent</div><div class="v mono">NM ${pr.tod_nm}</div></div>
        <div><div class="k">En route</div><div class="v mono">${hm(pr.ete_min)}</div></div></div>
      ${!pr.reached ? `<p class="note">Route too short to reach ${p.cruise_ft.toLocaleString()} ft: you level off around ${pr.top_ft.toLocaleString()} ft.</p>` : ""}
      <p class="why">${esc(s.why)}</p></div>
    ${s.ok && !s.same ? `<button class="btn primary" id="useAlt">Re-plan at ${s.alt.toLocaleString()} ft</button>` : ""}
  </section>`;
}
function bindRoute() { if ($("#routeMap")) PFMap.brief(PFMap.create($("#routeMap")), S.brief); }

/* ---------------- symbols ---------------- */
const CAT = { VFR: "var(--vfr)", MVFR: "var(--mvfr)", IFR: "var(--ifr)", LIFR: "var(--lifr)" };
function sky(cat, ceil, size = 22) {          // filled = ceiling present, half = no ceiling
  const c = CAT[cat] || "var(--mute)", r = size / 2 - 2, h = size / 2;
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true">
    <circle cx="${h}" cy="${h}" r="${r}" fill="${ceil == null ? "none" : c}" stroke="${c}" stroke-width="2"/>
    ${ceil == null ? `<path d="M${h} ${h - r} A${r} ${r} 0 0 1 ${h} ${h + r} Z" fill="${c}"/>` : ""}</svg>`;
}
function riskColor(pct) { return pct == null ? "var(--mute)" : pct > 90 ? "var(--warn)" : pct >= 50 ? "var(--caution)" : "var(--vfr)"; }

/* ---------------- route ---------------- */
function mapSvg(b) {
  const pts = b.route.points, st = b.route.stations;
  const all = [...pts, ...st];
  let la0 = Math.min(...all.map(p => p.lat)), la1 = Math.max(...all.map(p => p.lat));
  let lo0 = Math.min(...all.map(p => p.lon)), lo1 = Math.max(...all.map(p => p.lon));
  const k = Math.cos((la0 + la1) / 2 * Math.PI / 180), W = 900, H = 520, pad = 60;
  const sx = (W - 2 * pad) / Math.max((lo1 - lo0) * k, 1e-3), sy = (H - 2 * pad) / Math.max(la1 - la0, 1e-3), s = Math.min(sx, sy);
  const cx = (lo0 + lo1) / 2, cy = (la0 + la1) / 2;
  const X = lo => W / 2 + (lo - cx) * k * s, Y = la => H / 2 - (la - cy) * s;
  const segs = pts.slice(1).map((p, i) => {
    const a = pts[i]; const pct = Math.max(a.risk ?? -1, p.risk ?? -1);
    return `<line x1="${X(a.lon)}" y1="${Y(a.lat)}" x2="${X(p.lon)}" y2="${Y(p.lat)}" stroke="${riskColor(pct < 0 ? null : pct)}" stroke-width="8" stroke-linecap="round"/>`;
  }).join("");
  const barb = (s0) => {
    if (!s0.wspd) return "";
    const L = 30, d = (s0.wdir ?? 0) * Math.PI / 180, x0 = X(s0.lon), y0 = Y(s0.lat);
    const x1 = x0 + Math.sin(d) * L, y1 = y0 - Math.cos(d) * L;
    const n = Math.round(s0.wspd / 5), full = Math.floor(n / 2), half = n % 2;
    let f = "";
    for (let i = 0; i < full + half; i++) {
      const t = 1 - i * 0.18, bx = x0 + Math.sin(d) * L * t, by = y0 - Math.cos(d) * L * t;
      const len = i < full ? 11 : 6, pd = d + Math.PI / 2.6;
      f += `<line x1="${bx}" y1="${by}" x2="${bx + Math.sin(pd) * len}" y2="${by - Math.cos(pd) * len}"/>`;
    }
    return `<g stroke="var(--ink2)" stroke-width="1.6"><line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}"/>${f}</g>`;
  };
  const stations = st.map(s0 => `<g>${barb(s0)}
      <circle cx="${X(s0.lon)}" cy="${Y(s0.lat)}" r="9" fill="${s0.ceil_ft == null ? "#0D1420" : CAT[s0.cat]}" stroke="${CAT[s0.cat]}" stroke-width="2.5"/>
      ${s0.ceil_ft == null ? `<path d="M${X(s0.lon)} ${Y(s0.lat) - 9} A9 9 0 0 1 ${X(s0.lon)} ${Y(s0.lat) + 9} Z" fill="${CAT[s0.cat]}"/>` : ""}
      <text x="${X(s0.lon) + 14}" y="${Y(s0.lat) + 5}" fill="var(--ink)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="14" font-weight="700">${s0.id}</text>
      <text x="${X(s0.lon) + 14}" y="${Y(s0.lat) + 21}" fill="${CAT[s0.cat]}" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="12">${s0.cat}${s0.trend ? " ▼" : ""}</text></g>`).join("");
  const worst = b.risk ? pts.reduce((a, p) => Math.abs(p.nm - b.risk.at_nm) < Math.abs(a.nm - b.risk.at_nm) ? p : a, pts[0]) : null;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Route map from ${b.plan.dep} to ${b.plan.arr}, colored by risk along the route">
    <line x1="${X(pts[0].lon)}" y1="${Y(pts[0].lat)}" x2="${X(pts.at(-1).lon)}" y2="${Y(pts.at(-1).lat)}" stroke="#0B0F17" stroke-width="14" stroke-linecap="round"/>
    ${segs}
    <line x1="${X(pts[0].lon)}" y1="${Y(pts[0].lat)}" x2="${X(pts.at(-1).lon)}" y2="${Y(pts.at(-1).lat)}" stroke="var(--course)" stroke-width="1.5" stroke-dasharray="2 7"/>
    ${stations}
    ${worst ? `<path d="M${X(worst.lon)} ${Y(worst.lat) - 26} l11 18 l-22 0 z" fill="var(--warn)"/><text x="${X(worst.lon)}" y="${Y(worst.lat) - 11}" text-anchor="middle" fill="#0B0F17" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-weight="700" font-size="13">!</text>` : ""}
  </svg>`;
}

function profileSvg(b) {
  const pts = b.route.points, W = 900, H = 240, L = 64, R = 16, T = 18, B = 34;
  const cr = b.plan.cruise_ft, sug = b.plan.suggest && b.plan.suggest.ok && !b.plan.suggest.same ? b.plan.suggest.alt : null;
  const hasAlt = pts.every(p => p.alt != null);
  const vals = pts.flatMap(p => [p.cloud_msl, p.terrain]).filter(v => v != null).concat([cr]).concat(sug ? [sug] : []);
  const lo = Math.max(0, Math.floor((Math.min(...vals) - 800) / 1000) * 1000), hi = Math.ceil((Math.max(...vals.map(v => Math.min(v, cr + 4000))) + 800) / 1000) * 1000;
  const tot = pts.at(-1).nm || 1;
  const X = nm => L + nm / tot * (W - L - R), Y = ft => T + (1 - (Math.min(ft, hi) - lo) / (hi - lo)) * (H - T - B);
  const gstep = [1000, 2000, 2500, 5000].find(s => (hi - lo) / s <= 8) || 5000;
  const grid = []; for (let f = Math.ceil(lo / gstep) * gstep; f <= hi; f += gstep) grid.push(f);
  const cloud = pts.filter(p => p.cloud_msl != null);
  const cloudPath = cloud.map((p, i) => `${i ? "L" : "M"}${X(p.nm)} ${Y(p.cloud_msl)}`).join(" ");
  const terr = b.route.terrain_ok ? pts.filter(p => p.terrain != null) : [];
  const terrPath = terr.length ? `M${X(terr[0].nm)} ${H - B} ` + terr.map(p => `L${X(p.nm)} ${Y(p.terrain)}`).join(" ") + ` L${X(terr.at(-1).nm)} ${H - B} Z` : "";
  const clash = cloud.filter(p => (hasAlt ? p.alt : cr) > p.cloud_msl - 500 && p.nm > 1 && p.nm < tot - 1);
  const path = hasAlt ? pts.map((p, i) => `${i ? "L" : "M"}${X(p.nm)} ${Y(p.alt)}`).join(" ") : "";
  const pr = b.plan.profile;
  const gapC = b.checks.find(c => c.id === "terrain_gap" && c.at_nm != null);
  const gp = gapC ? pts.reduce((a, p) => Math.abs(p.nm - gapC.at_nm) < Math.abs(a.nm - gapC.at_nm) ? p : a) : null;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Side view: cloud base, terrain and planned cruise altitude along the route">
    ${grid.map(f => `<line x1="${L}" x2="${W - R}" y1="${Y(f)}" y2="${Y(f)}" stroke="#172033"/><text x="8" y="${Y(f) + 4}" fill="var(--faint)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="11">${f.toLocaleString()}</text>`).join("")}
    ${cloud.length ? `<path d="${cloudPath} L${X(cloud.at(-1).nm)} ${T} L${X(cloud[0].nm)} ${T} Z" fill="#CBD5E1" fill-opacity=".16"/><path d="${cloudPath}" fill="none" stroke="#CBD5E1" stroke-width="2.5"/>` : ""}
    ${terrPath ? `<path d="${terrPath}" fill="#1E2738" stroke="var(--terrain)" stroke-width="1.5"/>` : ""}
    ${clash.map(p => { const a = hasAlt ? p.alt : cr, w = Math.max(3, (W - L - R) / tot * Math.max(2, tot / pts.length)); return `<rect x="${X(p.nm) - w / 2}" y="${Y(Math.max(a, p.cloud_msl - 500))}" width="${w}" height="${Math.max(2, Math.abs(Y(p.cloud_msl - 500) - Y(a)) + 2)}" fill="var(--warn)" fill-opacity=".35"/>`; }).join("")}
    ${sug ? `<line x1="${L}" x2="${W - R}" y1="${Y(sug)}" y2="${Y(sug)}" stroke="var(--vfr)" stroke-width="1.5" stroke-dasharray="6 6"/>
      <text x="${W - R - 6}" y="${Y(sug) - 6}" text-anchor="end" fill="var(--vfr)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="12" font-weight="700">SUGGESTED ${sug.toLocaleString()}</text>` : ""}
    ${hasAlt ? `<path d="${path}" fill="none" stroke="var(--course)" stroke-width="2.5" stroke-linejoin="round"/>
      ${pr ? [["TOC", pr.toc_nm], ["TOD", pr.tod_nm]].filter(([, n]) => n > 0.5 && n < tot - 0.5).map(([t, n]) => `<circle cx="${X(n)}" cy="${Y(pr.top_ft)}" r="4" fill="var(--course)"/><text x="${X(n)}" y="${Y(pr.top_ft) + 18}" text-anchor="middle" fill="var(--course)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="11" font-weight="700">${t}</text>`).join("") : ""}`
      : `<line x1="${L}" x2="${W - R}" y1="${Y(cr)}" y2="${Y(cr)}" stroke="var(--course)" stroke-width="2.5"/>`}
    <text x="${L + 8}" y="${Y(pr ? pr.top_ft : cr) - 8}" fill="var(--course)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="13" font-weight="700">CRZ ${(pr ? pr.top_ft : cr).toLocaleString()}</text>
    ${gp && gp.terrain != null && gp.cloud_msl != null ? `<line x1="${X(gp.nm)}" x2="${X(gp.nm)}" y1="${Y(gp.cloud_msl)}" y2="${Y(gp.terrain)}" stroke="var(--warn)" stroke-width="3"/>
       <text x="${X(gp.nm) + 8}" y="${(Y(gp.cloud_msl) + Y(gp.terrain)) / 2 + 5}" fill="var(--warn)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="14" font-weight="700">${Math.round(gp.cloud_msl - gp.terrain).toLocaleString()} FT</text>` : ""}
    ${(() => { let run = 0; return (b.route.legs || []).slice(0, -1).map(l => { run += l.nm; return `<line x1="${X(run)}" x2="${X(run)}" y1="${T}" y2="${H - B}" stroke="var(--line)" stroke-dasharray="3 4"/><text x="${X(run)}" y="${H - B + 14}" text-anchor="middle" fill="var(--ink2)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="11">${esc(l.to)}</text>`; }).join(""); })()}
    <text x="${L}" y="${H - 10}" fill="var(--mute)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="12">${b.plan.dep}</text>
    <text x="${W - R}" y="${H - 10}" text-anchor="end" fill="var(--mute)" font-family="JetBrains Mono, ui-monospace, Consolas, monospace" font-size="12">${b.plan.arr} · ${tot.toFixed(0)} NM</text>
  </svg>`;
}

function viewRoute() {
  const b = S.brief; if (!b) return `<p class="empty">Plan a flight first.</p>`;
  const gap = b.checks.find(c => c.id === "terrain_gap");
  const top = b.checks.find(c => c.status === "EXCEEDED") || b.checks.find(c => c.status === "CAUTION");
  return `
  <section class="row">
    <div class="card grow mapbox" style="padding:0;overflow:hidden">${PFMap.ready() ? `<div id="routeMap" class="leaf lg"></div>` : mapSvg(b)}
      <div class="legend" style="padding:10px 16px">
        <span><span class="VFR">●</span> VFR</span><span><span class="MVFR">●</span> MVFR</span><span><span class="IFR">●</span> IFR</span><span><span class="LIFR">●</span> LIFR</span>
        <span>⬡ VOR</span><span>↩ way out</span><span>Tap a station for its METAR/TAF</span><span>Line: <span style="color:var(--vfr)">low</span> / <span style="color:var(--caution)">elevated</span> / <span style="color:var(--warn)">high</span> risk</span>
      </div></div>
    <div class="side" style="display:flex;flex-direction:column;gap:14px">
      ${top ? `<div class="card ${top.status === "EXCEEDED" ? "hazard" : ""}"><span class="lbl">Top hazard</span>
        <div style="font-size:18px;line-height:1.35;margin-top:8px">${esc(top.say || top.label)}</div>
        <div class="mono" style="font-size:12px;color:var(--mute);margin-top:8px;word-break:break-word">${esc(top.src)}</div></div>` : ""}
      ${(b.route.legs || []).length ? `<div class="card"><span class="lbl">Nav log · ${esc(b.route.how || "")}</span>
        <table class="navlog mono"><thead><tr><th>Leg</th><th>TC</th><th>NM</th></tr></thead><tbody>
        ${b.route.legs.map(l => `<tr><td>${esc(l.from)} → ${esc(l.to)}</td><td>${String(l.trk).padStart(3, "0")}°</td><td>${l.nm}</td></tr>`).join("")}
        <tr class="tot"><td>Total</td><td></td><td>${Math.round(b.plan.dist_nm)}</td></tr></tbody></table></div>` : ""}
      <div class="card"><span class="lbl">Way out from the worst point · VFR only</span>
        ${b.ways_out.length ? b.ways_out.map(o => `<div class="out">${sky(o.cat, 1, 20)}<span class="id">${o.id}</span>
          <span class="meta">${String(o.brg).padStart(3, "0")}° · ${o.nm} NM<br>${o.min} min${o.behind ? " · behind you" : ""}</span></div>`).join("")
          : `<p class="empty">No VFR airport meeting your minimums nearby. That alone is a reason not to go.</p>`}
      </div>
    </div>
  </section>
  <section class="card profbox" style="padding:0;overflow:hidden">
    <div style="display:flex;justify-content:space-between;gap:8px;padding:12px 16px;flex-wrap:wrap"><span class="lbl">Side view: your climb, cruise and descent vs cloud and terrain at each point's ETA</span>
      <span class="mono" style="font-size:13px;color:${gap && gap.status !== "OK" && gap.status !== "INFO" ? "var(--warn)" : "var(--mute)"}">${gap ? (gap.status === "INFO" ? esc(gap.src) : "Cloud base above terrain: " + esc(gap.value)) : ""}</span></div>
    ${profileSvg(b)}
  </section>
  <section class="row mono" style="gap:8px;font-size:14px">
    ${b.route.stations.map(s0 => `<span class="card" style="padding:10px 14px"><span class="${s0.cat}">● ${s0.cat}</span> ${s0.id} ${s0.trend ? '<span style="color:var(--caution)">▼</span>' : ""}</span>`).join("")}
  </section>`;
}

/* ---------------- aircraft ---------------- */
const ACROWS = [["tas_kt", "Cruise true airspeed", "kt", 5], ["climb_kias", "Climb speed", "KIAS", 1], ["climb_fpm", "Climb rate at sea level", "fpm", 25],
                ["ceiling_ft", "Service ceiling", "ft", 500], ["descent_fpm", "Descent rate", "fpm", 50], ["descent_kt", "Descent speed (true)", "kt", 5],
                ["max_xwind_kt", "Max demonstrated crosswind", "kt", 1]];
function acCurrent() { const m = store.get("ac_model", S.ac.default); return { model: S.ac.models[m] ? m : S.ac.default }; }
function acEdits(m) { return store.get("ac_edits", {})[m] || {}; }
function acEdited(m) { return Object.keys(acEdits(m)).length > 0; }
function acSpec() { const m = acCurrent().model; return { model: m, ...S.ac.models[m], ...acEdits(m) }; }
function acOptions(sel) { return Object.entries(S.ac.models).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${esc(v.name)}</option>`).join(""); }
function viewAircraft() {
  const m = acCurrent().model, base = S.ac.models[m], spec = acSpec();
  return `<section class="card" style="padding:0;overflow:hidden">
    <div class="achd"><div class="field" style="min-width:280px"><label for="acsel2">Aircraft</label><select id="acsel2">${acOptions(m)}</select></div>
      <p>Typical POH numbers. Change any of them to match your airplane's POH. They set the climb and descent profile, the ETAs and the crosswind check.</p></div>
    <table class="mtbl"><thead><tr><th>Number</th><th>Value</th><th style="color:var(--mute)">Typical</th></tr></thead><tbody>
    ${ACROWS.map(([k, name, unit, st]) => `<tr><td><div class="name">${name}</div><div class="unit">${unit}</div></td>
      <td><div class="step"><button aria-label="Lower ${name}" data-k="${k}" data-d="-${st}">−</button>
        <input class="acin mono" data-k="${k}" type="number" value="${spec[k]}" aria-label="${name}">
        <button aria-label="Raise ${name}" data-k="${k}" data-d="${st}">+</button></div></td>
      <td class="mono" style="color:${spec[k] !== base[k] ? "var(--caution)" : "var(--mute)"}">${base[k].toLocaleString()}</td></tr>`).join("")}
    </tbody></table>
    <div class="actions" style="padding:16px 20px;border-top:1px solid var(--line)">
      <span style="color:var(--ink2);font-size:15px">Saved in this browser for each model. Weight, temperature and density altitude change real performance, so these are planning numbers only.</span>
      <button class="link" id="acReset">Typical values</button>
    </div></section>`;
}
function bindAircraft() {
  const m = acCurrent().model;
  const set = (k, v) => { const all = store.get("ac_edits", {}); const e = all[m] || {};
    if (+v === S.ac.models[m][k] || !(+v > 0)) delete e[k]; else e[k] = +v; all[m] = e; store.set("ac_edits", all); render(); };
  $("#acsel2").onchange = e => { store.set("ac_model", e.target.value); render(); };
  document.querySelectorAll(".achd ~ table .step button").forEach(b => b.onclick = () => set(b.dataset.k, acSpec()[b.dataset.k] + (+b.dataset.d)));
  document.querySelectorAll(".acin").forEach(i => i.onchange = () => set(i.dataset.k, i.value));
  $("#acReset").onclick = () => { const all = store.get("ac_edits", {}); delete all[m]; store.set("ac_edits", all); render(); };
}

/* ---------------- minimums ---------------- */
const MROWS = [["ceiling_ft", "Ceiling", "ft AGL", 500], ["vis_sm", "Visibility", "SM", 1], ["xwind_kt", "Crosswind", "kt", 1],
               ["gust_spread_kt", "Gust spread", "kt", 1], ["terrain_gap_ft", "Cloud base above terrain", "ft", 250]];
function viewMins() {
  const m = S.mins;
  return `<section class="card" style="padding:0;overflow:hidden">
    <table class="mtbl"><thead><tr><th>Minimum</th><th>Day</th><th style="color:var(--info)">Night</th></tr></thead><tbody>
    ${MROWS.map(([k, name, unit]) => `<tr><td><div class="name">${name}</div><div class="unit">${unit}</div></td>
      ${["day", "night"].map(col => `<td class="${col}"><div class="step">
        <button aria-label="Lower ${col} ${name}" data-k="${k}" data-c="${col}" data-d="-1">−</button><span>${(+m[col][k]).toLocaleString()}</span>
        <button aria-label="Raise ${col} ${name}" data-k="${k}" data-c="${col}" data-d="1">+</button></div></td>`).join("")}</tr>`).join("")}
    </tbody></table>
    <div class="actions" style="padding:16px 20px;border-top:1px solid var(--line)">
      <span style="color:var(--ink2);font-size:15px">Night column applies to any leg after sunset. Saved in this browser; have your CFI confirm changes.</span>
      <button class="link" id="resetMins">Student defaults</button>
    </div></section>`;
}
function bindMins() {
  document.querySelectorAll(".step button").forEach(btn => btn.onclick = () => {
    const { k, c, d } = btn.dataset, step = MROWS.find(r => r[0] === k)[3];
    S.mins[c][k] = Math.max(0, +S.mins[c][k] + (+d) * step); store.set("mins", S.mins); render();
  });
  $("#resetMins")?.addEventListener("click", () => { S.mins = structuredClone(S.defaults); store.set("mins", S.mins); render(); });
}

/* ---------------- render ---------------- */
function render() {
  const b = S.brief;
  $("#strip").hidden = !b || ["plan", "mins", "aircraft"].includes(S.view);
  if (b) $("#strip").innerHTML = strip(b);
  $("#modeBadge").hidden = !(b && b.mode === "sample");
  const v = { plan: viewPlan, brief: viewBrief, route: viewRoute, aircraft: viewAircraft, mins: viewMins }[S.view]();
  $("#view").innerHTML = v;
  ({ plan: bindPlan, brief: bindBrief, route: bindRoute, aircraft: bindAircraft, mins: bindMins })[S.view]();
}

(async function init() {
  const [d, ac] = await Promise.all([fetch("/api/defaults").then(r => r.json()).catch(() => null),
                                     fetch("/api/aircraft").then(r => r.json()).catch(() => null)]);
  S.ac = ac || { default: "C172S", fields: [], models: { C172S: { name: "Cessna 172S Skyhawk SP", tas_kt: 120, climb_kias: 74, climb_fpm: 730, ceiling_ft: 14000, descent_fpm: 500, descent_kt: 120, max_xwind_kt: 15 } } };
  S.defaults = d?.mins || { day: {}, night: {}, margin: {} };
  S.mins = store.get("mins", null) || structuredClone(S.defaults);
  S.mins.margin = S.defaults.margin;
  render();
})();