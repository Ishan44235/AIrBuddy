"""Builds the one Briefing object the screens render.

route -> weather along it (TAF at each point's ETA) -> terrain -> rules ->
risk model at each point (worst point wins) -> verdict, reasons, fastest fix,
ways out.
"""
import asyncio
import math
from datetime import datetime, timedelta, timezone

from . import advisories, aircraft as acdb, airports, route as router, rules, taf, terrain, wx
from .profile import Profile
from .config import ROUTE_STEP_NM, MAX_POINTS, MAX_ETE_MIN, STATION_RADIUS_NM, SLICE_H, DEFAULT_MINS
from .features_live import build as build_features
from .geo import dist_nm, bearing, interpolate, cross_track_nm, angle_diff
from .risk import get as get_scorer

import sys
from .config import ROOT
for _d in ("scripts", "pipeline"):          # wherever features.py lives
    if (ROOT / _d / "features.py").exists():
        sys.path.insert(0, str(ROOT / _d)); break
from features import best_runway, sun_info  # noqa: E402


class PlanError(ValueError):
    pass


def _runway_xw(apt, w):
    if not apt.runways or not w["wspd"]:
        return None if not apt.runways else (apt.runways[0]["ident"], 0.0)
    gust = w["wgst"] or w["wspd"]
    if w["wdir"] is None:                                         # VRB
        return ("any", float(gust))
    best = None
    for r in apt.runways:
        a = math.radians(w["wdir"] - r["hdg_true"])
        x, t = abs(gust * math.sin(a)), -gust * math.cos(a)
        k = (t > 0, x)
        if best is None or k < best[0]:
            best = (k, r["ident"], x)
    return best[1], best[2]


def _station_for(apt, stations):
    if apt.icao in stations:
        return stations[apt.icao]
    near = sorted(stations.values(), key=lambda s: dist_nm(apt.lat, apt.lon, s["lat"], s["lon"]))
    return near[0] if near and dist_nm(apt.lat, apt.lon, near[0]["lat"], near[0]["lon"]) <= 15 else None


def _route(wps, etd, ac, cruise_ft, dep, arr):
    """Sample points along the waypoint polyline. Each point carries its leg's track,
    the plane's altitude from the climb/cruise/descent profile, and its ETA."""
    legs = [(a, b, dist_nm(a["lat"], a["lon"], b["lat"], b["lon"])) for a, b in zip(wps, wps[1:])]
    total = sum(d for *_, d in legs)
    vp = Profile(total, dep.elev_ft, arr.elev_ft, cruise_ft, ac)
    step = max(ROUTE_STEP_NM, total / (MAX_POINTS - 1))          # 5 NM, wider on long routes
    pts, run = [], 0.0
    for li, (a, b, d) in enumerate(legs):
        trk = bearing(a["lat"], a["lon"], b["lat"], b["lon"])
        n = max(1, int(math.ceil(d / step)))
        for k in range(n + (1 if li == len(legs) - 1 else 0)):
            f = k / n
            la, lo = interpolate(a["lat"], a["lon"], b["lat"], b["lon"], f)
            nm = run + d * f
            pts.append({"i": len(pts), "lat": la, "lon": lo, "nm": nm, "track": trk, "alt": vp.alt(nm),
                        "eta": etd + timedelta(minutes=vp.minutes(nm))})
        run += d
    return pts, total, vp.ete_min, legs, vp


def _near_route(s, pts, radius):
    return min(dist_nm(s["lat"], s["lon"], p["lat"], p["lon"]) for p in pts) <= radius + ROUTE_STEP_NM / 2


def _evaluate(dep, arr, pts, st_route, st_dep, st_arr, terr, etd, eta, cruise_ft, mins, track, ac=None):
    """Everything time-dependent. Re-run with a shifted ETD for the fastest fix."""
    checks = []
    night_dep, _ = sun_info(dep.lat, dep.lon, etd)
    night_arr, to_ss_arr = sun_info(arr.lat, arr.lon, eta)
    w_dep = taf.at(st_dep, etd, SLICE_H) if st_dep else None
    w_arr = taf.at(st_arr, eta, SLICE_H) if st_arr else None
    if w_dep:
        checks += rules.airport_checks("dep", dep, w_dep, bool(night_dep), mins, _runway_xw(dep, w_dep))
    if w_arr:
        checks += rules.airport_checks("arr", arr, w_arr, bool(night_arr), mins, _runway_xw(arr, w_arr))
    for tag, apt, w in (("dep", dep, w_dep), ("arr", arr, w_arr)):           # crosswind vs the aircraft
        xw = _runway_xw(apt, w) if (w and ac) else None
        if xw:
            lim = ac["max_xwind_kt"]
            checks.append(rules.threshold(f"{tag}_acxw", f"{apt.icao} crosswind vs {ac['name']}", round(xw[1]), lim, 3, False,
                                          f"Max demonstrated crosswind {lim:g} kt ({ac['name']}, typical POH)", " kt",
                                          say=f"{round(xw[1])} kt crosswind at {apt.icao} is above the {ac['name']}'s max demonstrated {lim:g} kt"
                                          if xw[1] > lim else f"{round(xw[1])} kt crosswind at {apt.icao} is close to the {ac['name']}'s max demonstrated {lim:g} kt"))
    for tag, s in (("dep", st_dep), ("arr", st_arr)):
        if s:
            c = rules.trend_check(tag, s)
            if c: checks.append(c)

    if night_arr and not night_dep:
        checks.append({"id": "sunset", "label": "Landing vs sunset", "value": f"{-to_ss_arr:.0f} min after",
                       "limit": "before sunset", "status": "INFO", "src": "Computed sun position at destination",
                       "say": f"You land {-to_ss_arr:.0f} min after sunset, so night minimums apply at {arr.icao}"})
    elif 0 <= to_ss_arr <= 20:
        checks.append({"id": "sunset", "label": "Landing vs sunset", "value": f"{to_ss_arr:.0f} min before",
                       "limit": "> 20 min margin", "status": "CAUTION", "src": "Computed sun position at destination",
                       "say": f"Landing only {to_ss_arr:.0f} min before sunset: any delay puts you in night conditions"})

    # weather at every route point (nearest stations, TAF at that point's ETA)
    prof, ts_hits = [], []
    for p in pts:
        near = sorted(((dist_nm(p["lat"], p["lon"], s["lat"], s["lon"]), s) for s in st_route), key=lambda t: t[0])[:3]
        near = [t for t in near if t[0] <= STATION_RADIUS_NM] or near[:1]
        num = den = 0.0
        for d, s in near:
            w = taf.at(s, p["eta"], SLICE_H)
            agl = w["ceil_ft"] if w["ceil_ft"] is not None else 12000.0
            k = 1.0 / max(d, 1.0) ** 2
            num += k * (s["elev_ft"] + agl); den += k
            if w["ts"]: ts_hits.append((p["nm"], s["id"]))
        prof.append({"nm": p["nm"], "cloud_msl": num / den if den else None,
                     "terrain": terr[p["i"]] if terr else None, "station": near[0][1]["id"] if near else None,
                     "night": bool(sun_info(p["lat"], p["lon"], p["eta"])[0])})

    if terr:
        gaps = [(q["cloud_msl"] - q["terrain"], q) for q in prof if q["cloud_msl"] and q["terrain"] is not None]
        if gaps:
            g, q = min(gaps, key=lambda t: t[0])
            lim = mins["night" if q["night"] else "day"]["terrain_gap_ft"]
            c = rules.threshold("terrain_gap", "Cloud base above terrain (route)", round(g), lim, mins["margin"]["terrain_ft"],
                                True, f"Cloud base {q['cloud_msl']:,.0f} ft MSL (from {q['station']}), terrain {q['terrain']:,.0f} ft MSL ({terrain.LAST_SOURCE or 'elevation model'}, ±3 NM)",
                                " ft", say=f"Only {g:,.0f} ft between cloud base and terrain at NM {q['nm']:.0f}; you want {lim:,} ft")
            c["at_nm"] = q["nm"]; checks.append(c)
    else:
        checks.append({"id": "terrain_gap", "label": "Cloud base above terrain (route)", "value": "—", "limit": "—",
                       "status": "INFO", "src": "Terrain service unreachable: check sectional chart", "say": None})

    total = pts[-1]["nm"]
    clash = [(p, q) for p, q in zip(pts[1:-1], prof[1:-1]) if q["cloud_msl"] and p["alt"] > q["cloud_msl"] - 500]
    if clash:
        p, q = clash[0]
        checks.append({"id": "cloud_clear", "label": "Your altitude vs cloud base", "value": f"{q['cloud_msl'] - p['alt']:+,.0f} ft",
                       "limit": "≥ 500 ft below cloud", "status": "EXCEEDED", "at_nm": p["nm"],
                       "src": f"Plane at {p['alt']:,.0f} ft MSL (climb/cruise/descent profile); cloud base {q['cloud_msl']:,.0f} ft MSL near {q['station']}",
                       "say": f"At NM {p['nm']:.0f} you'd be at {p['alt']:,.0f} ft, within 500 ft of the cloud base at {q['cloud_msl']:,.0f} ft (14 CFR 91.155)"})
    if terr:
        clr = [(p["alt"] - q["terrain"], p) for p, q in zip(pts, prof) if q["terrain"] is not None and 5 < p["nm"] < total - 5]
        if clr:
            g, p = min(clr, key=lambda t: t[0])
            c = rules.threshold("alt_terrain", "Your altitude above terrain (route)", round(g), 500, 500, True,
                                f"Plane at {p['alt']:,.0f} ft MSL, highest terrain within 3 NM {p['alt'] - g:,.0f} ft MSL", " ft",
                                say=f"Only {g:,.0f} ft above terrain at NM {p['nm']:.0f} at {p['alt']:,.0f} ft; climb higher or route around")
            c["at_nm"] = p["nm"]; checks.append(c)
    if ts_hits:
        nm_, sid = ts_hits[0]
        checks.append({"id": "route_ts", "label": "Thunderstorms near route", "value": sid, "limit": "none",
                       "status": "EXCEEDED", "src": f"TS forecast at {sid}", "say": f"Thunderstorms forecast near the route ({sid})"})
    return checks, prof, w_dep, w_arr, bool(night_dep), bool(night_arr)


def _suggest_alt(dep, arr, pts, prof, terr, ac, cruise):
    """VFR cruise altitude: east/west rule (14 CFR 91.159), clears terrain, stays 500 ft below cloud (91.155),
    within the aircraft's ceiling and below Class A. Lowest altitude that works."""
    tc = bearing(dep.lat, dep.lon, arr.lat, arr.lon)
    mid = pts[len(pts) // 2]
    mc = (tc - airports.mag_var(mid["lat"], mid["lon"])) % 360
    east = mc < 180
    total = pts[-1]["nm"]
    core = [(p, q) for p, q in zip(pts, prof) if min(10, total * 0.15) <= p["nm"] <= total - min(10, total * 0.15)] or list(zip(pts, prof))
    t_hi = max([q["terrain"] for _, q in core if q["terrain"] is not None] or [max(dep.elev_ft, arr.elev_ft)])
    mountains = t_hi >= 5000
    clear = 2000 if mountains else 1000
    c_lo = min([q["cloud_msl"] for _, q in core if q["cloud_msl"]] or [99999])
    top = min(17500, ac["ceiling_ft"] - 1500)
    cands = [k * 1000 + 500 for k in range(1, 18) if (k % 2 == 1) == east]
    floor_ft, roof_ft = t_hi + clear, c_lo - 500
    ok = [a for a in cands if floor_ft <= a <= roof_ft and a <= top]
    rule = f"{'eastbound' if east else 'westbound'} {mc:03.0f}° magnetic → {'odd' if east else 'even'} thousands + 500"
    terr_txt = f"terrain {t_hi:,.0f} ft + {clear:,} ft{' (mountains)' if mountains else ''}" + ("" if terr else " (field elevations only)")
    cloud_txt = f"cloud base {c_lo:,.0f} ft − 500" if c_lo < 99999 else "no ceiling along the route"
    if not ok:                         # below 3,000 ft AGL the east/west rule doesn't apply: any 500-ft step
        low = [a for a in range(int(math.ceil(floor_ft / 500) * 500), int(min(roof_ft, top, t_hi + 3000)) + 1, 500)]
        if low:
            a = low[-1]
            return {"ok": True, "alt": a, "same": a == cruise, "east": east, "mc": round(mc),
                    "why": f"Clouds keep you low: below 3,000 ft above the terrain the east/west rule doesn't apply; "
                           f"above {terr_txt}; below {cloud_txt}"}
    if ok:
        a = ok[0]
        return {"ok": True, "alt": a, "same": a == cruise, "east": east, "mc": round(mc),
                "why": f"{rule}; above {terr_txt}; below {cloud_txt}; {ac['name']} ceiling {ac['ceiling_ft']:,.0f} ft"}
    if floor_ft > roof_ft:
        why = f"Need at least {floor_ft:,.0f} ft to clear terrain but the clouds cap you at {roof_ft:,.0f} ft"
    elif floor_ft > top:
        why = f"Need at least {floor_ft:,.0f} ft to clear terrain, above what the {ac['name']} can comfortably reach ({top:,.0f} ft)"
    else:
        why = f"No legal VFR altitude fits between {floor_ft:,.0f} ft (terrain) and {roof_ft:,.0f} ft (clouds)"
    return {"ok": False, "alt": None, "same": False, "east": east, "mc": round(mc), "why": why + f" ({rule})"}


async def plan_route(plan, dep, arr, ac, cruise, etd, say=None):
    """Waypoints (VOR to VOR around high terrain, direct, or the pilot's own), then points with profile + ETAs."""
    say = say or _noop
    mode_rt = plan.get("route_mode") or "vor"
    via = []
    for code in plan.get("via") or []:
        f = airports.fix(code)
        if not f: raise PlanError(f"Unknown waypoint: {code}. Use an airport or VOR identifier")
        via.append(f)
    await say("route", "active", "Planning VOR to VOR" if mode_rt == "vor" else "Plotting your route")
    grid = None
    direct = dist_nm(dep.lat, dep.lon, arr.lat, arr.lon)
    pad = max(15.0, 0.3 * direct) / 60
    la = [dep.lat, arr.lat] + [f["lat"] for f in via]; lo = [dep.lon, arr.lon] + [f["lon"] for f in via]
    kx = max(math.cos(math.radians(sum(la) / len(la))), 0.3)
    bbox = (min(la) - pad, max(la) + pad, min(lo) - pad / kx, max(lo) + pad / kx)
    await say("route", "active", "Checking terrain along the way")
    grid = await terrain.grid(*bbox)
    if mode_rt == "vor":
        await say("route", "active", "Planning VOR to VOR around high terrain" if grid else "Planning VOR to VOR (no terrain data)")
    wps, how = await asyncio.to_thread(router.plan, dep, arr, via, mode_rt, cruise, grid)
    pts, total, ete_min, legs, vp = _route(wps, etd, ac, cruise, dep, arr)
    if ete_min > MAX_ETE_MIN:
        raise PlanError(f"{total:,.0f} NM is {ete_min / 60:.1f} h en route in the {ac['name']}. PreFlight covers flights up to "
                        f"{MAX_ETE_MIN / 60:.0f} h. Plan a fuel stop and brief each leg.")
    path = " ".join(w["id"] for w in wps)
    await say("route", "done", f"{path}  ({how}, {total:.0f} NM vs {direct:.0f} direct, ETE {ete_min // 60:.0f}:{ete_min % 60:02.0f})",
              {"waypoints": [{"id": w["id"], "kind": w["kind"], "lat": w["lat"], "lon": w["lon"]} for w in wps]})
    return wps, how, grid, pts, total, ete_min, legs, vp, direct


async def preview(plan: dict) -> dict:
    """Route only (no weather): for the editable map on the Plan screen."""
    dep, arr = airports.lookup(plan["dep"]), airports.lookup(plan["arr"])
    if not dep: raise PlanError(f"Unknown airport: {plan['dep']}")
    if not arr: raise PlanError(f"Unknown airport: {plan['arr']}")
    if dep.icao == arr.icao: raise PlanError("Departure and destination are the same airport")
    cruise = int(plan.get("cruise_ft", 3500))
    ac = acdb.resolve(plan.get("aircraft"), plan.get("tas_kt"))
    etd = datetime.now(timezone.utc)
    wps, how, grid, pts, total, ete_min, legs, vp, direct = await plan_route(plan, dep, arr, ac, cruise, etd)
    out_legs = []
    for a, b, d in legs:
        hi = grid.max_along(a, b) if grid else None
        status = None if hi is None else "bad" if hi + 1000 > cruise else "near" if hi + 2000 > cruise else "ok"
        out_legs.append({"from": a["id"], "to": b["id"], "nm": round(d), "trk": round(bearing(a["lat"], a["lon"], b["lat"], b["lon"])),
                         "hi_ft": round(hi) if hi is not None else None, "status": status})
    la0, la1 = min(w["lat"] for w in wps) - 1.0, max(w["lat"] for w in wps) + 1.0
    lo0, lo1 = min(w["lon"] for w in wps) - 1.3, max(w["lon"] for w in wps) + 1.3
    used = {w["id"] for w in wps}
    vors = [{"id": v["id"], "name": f"{v['name']} {v['type']} {v['freq']}", "lat": v["lat"], "lon": v["lon"]}
            for v in airports.navaids() if la0 <= v["lat"] <= la1 and lo0 <= v["lon"] <= lo1 and v["id"] not in used]
    return {"waypoints": [{"id": w["id"], "name": w["name"], "kind": w["kind"], "lat": w["lat"], "lon": w["lon"]} for w in wps],
            "legs": out_legs, "how": how, "total_nm": round(total), "direct_nm": round(direct), "ete_min": round(ete_min),
            "profile": vp.summary(), "terrain_ok": grid is not None, "vors": vors[:400], "aircraft": ac["name"], "cruise_ft": cruise}


async def _noop(*a, **k):
    pass


async def build(plan: dict, progress=None) -> dict:
    """progress(step, state, detail) is awaited at each stage: state in active | done | warn."""
    say = progress or _noop
    await say("airports", "active", f"Looking up {plan['dep'].upper()} and {plan['arr'].upper()}")
    dep, arr = airports.lookup(plan["dep"]), airports.lookup(plan["arr"])
    if not dep: raise PlanError(f"Unknown airport: {plan['dep']}")
    if not arr: raise PlanError(f"Unknown airport: {plan['arr']}")
    if dep.icao == arr.icao: raise PlanError("Departure and destination are the same airport")
    etd = datetime.fromisoformat(plan["etd_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    cruise = int(plan.get("cruise_ft", 3500))
    ac = acdb.resolve(plan.get("aircraft"), plan.get("tas_kt"))
    tas = ac["tas_kt"]
    if cruise > ac["ceiling_ft"]:
        raise PlanError(f"{cruise:,} ft is above the {ac['name']}'s service ceiling of {ac['ceiling_ft']:,.0f} ft. Pick a lower cruise altitude")
    mins = plan.get("mins") or DEFAULT_MINS
    pilot = plan.get("pilot") or {}
    demo = bool(plan.get("demo"))

    await say("airports", "done", f"{dep.icao} {dep.name} → {arr.icao} {arr.name}")
    wps, how, grid, pts, total, ete_min, legs, vp, direct = await plan_route(plan, dep, arr, ac, cruise, etd, say)
    eta = etd + timedelta(minutes=ete_min)
    track = bearing(dep.lat, dep.lon, arr.lat, arr.lon)

    pad = STATION_RADIUS_NM / 60 + 0.1
    lat0, lat1 = min(p["lat"] for p in pts) - pad, max(p["lat"] for p in pts) + pad
    lonpad = pad / max(math.cos(math.radians((lat0 + lat1) / 2)), 0.3)
    lon0, lon1 = min(p["lon"] for p in pts) - lonpad, max(p["lon"] for p in pts) + lonpad
    await say("weather", "active", "Sample weather (offline)" if demo else "Requesting METARs (last 3 h) and TAFs from aviationweather.gov")
    try:
        stations, mode = await wx.get_stations((lat0, lon0, lat1, lon1), demo=demo)
    except Exception as ex:
        raise PlanError(f"Live weather unavailable ({type(ex).__name__}). Turn on sample weather to try the app offline.")
    st_route = [s for s in stations.values() if _near_route(s, pts, STATION_RADIUS_NM)]
    if not st_route:
        raise PlanError("No weather stations reporting within 25 NM of the route")
    st_dep, st_arr = _station_for(dep, stations), _station_for(arr, stations)
    n_taf = sum(1 for s in st_route if s.get("taf"))
    await say("weather", "done", f"{len(st_route)} stations within {STATION_RADIUS_NM:g} NM of the route, {n_taf} with a TAF"
              + (" (SAMPLE data)" if mode == "sample" else ""),
              {"stations": [{"id": s["id"], "lat": s["lat"], "lon": s["lon"], "cat": s["metars"][-1]["cat"]} for s in st_route]})
    await say("terrain", "active", f"Getting elevation at {len(pts) * 3} spots (on course and 3 NM either side)")
    terr = await terrain.corridor_max([(p["lat"], p["lon"]) for p in pts], [p["track"] for p in pts])
    if terr:
        hi = max((t for t in terr if t is not None), default=None)
        await say("terrain", "done", f"Highest terrain near the route {hi:,.0f} ft MSL ({terrain.LAST_SOURCE or 'cached'})"
                  if hi else "No terrain values returned")
    else:
        await say("terrain", "warn", f"Elevation services unreachable ({terrain.LAST_ERROR or 'no data'}): terrain check skipped, use your sectional")
    await say("rules", "active", "Slicing TAFs at each point's ETA and checking your minimums")

    checks, prof, w_dep, w_arr, night_dep, night_arr = _evaluate(
        dep, arr, pts, st_route, st_dep, st_arr, terr, etd, eta, cruise, mins, track, ac)
    suggest = _suggest_alt(dep, arr, pts, prof, terr, ac, cruise)
    advs = []
    if mode == "live":
        try:
            advs = await advisories.fetch()
            checks += advisories.route_checks(advs, pts)
        except Exception:
            advs = []

    n_ex = sum(c["status"] == "EXCEEDED" for c in checks); n_ca = sum(c["status"] == "CAUTION" for c in checks)
    await say("rules", "done", f"{len(checks)} checks: {n_ex} exceeded, {n_ca} caution"
              + (f"; {len(advs)} SIGMET/AIRMET areas checked" if advs else ""))

    # ---- risk model at each point (deduplicated by station + hour + phase)
    scorer = get_scorer()
    await say("risk", "active", f"Building the 28 inputs at each point and scoring with {scorer.kind}" if scorer.ready
              else "No trained model found")
    keys, rows, owners = {}, [], []
    for p, q in zip(pts, prof):
        s = stations[q["station"]]
        is_dep, is_arr = p["i"] == 0, p["i"] == len(pts) - 1
        key = (s["id"], p["eta"].strftime("%Y%m%d%H"), is_dep, is_arr)
        if key not in keys:
            apt = dep if is_dep else arr if is_arr else None
            w = taf.at(s, p["eta"], SLICE_H)
            keys[key] = len(rows)
            rows.append(build_features(s, w, p["lat"], p["lon"], p["eta"], pilot,
                                       runway_headings=apt.headings if apt else None,
                                       field_elev=apt.elev_ft if apt else None, phase_arr=int(is_arr)))
        owners.append(keys[key])
    scores = await asyncio.to_thread(scorer.score_many, rows) if scorer.ready else [None] * len(rows)
    for q, k in zip(prof, owners):
        q["risk"] = scores[k]["percentile"] if scores[k] else None
    risk = None
    if scorer.ready:
        wi = max(range(len(prof)), key=lambda i: prof[i]["risk"] or -1)
        r = scores[owners[wi]]
        risk = {**r, "at_nm": prof[wi]["nm"], "station": prof[wi]["station"], "model": scorer.kind}
        if r["band"] == "HIGH":
            checks.append({"id": "risk", "label": "Risk vs past weather accidents", "value": "HIGH",
                           "limit": "not top 10%", "status": "CAUTION", "src": f"Model: {scorer.kind}",
                           "say": f"Conditions near {prof[wi]['station']} rank in the top 10% of past weather-accident conditions"})

    if risk:
        await say("risk", "done", f"{len(rows)} distinct points scored; worst {risk['band']} near {risk['station']}"
                  + (f" ({', '.join(risk['reasons']).lower()})" if risk["reasons"] else ""))
    else:
        await say("risk", "warn", "Risk model not loaded: verdict uses your minimums only")

    v = rules.verdict(checks)
    await say("fix", "active", "Re-checking earlier and later departure times" if v != "GO" else "Verdict is GO, nothing to fix")

    # ---- fastest fix: earliest/closest ETD shift that improves the verdict
    fix = None
    if v != "GO":
        rank = {"GO": 0, "CAUTION": 1, "NO-GO": 2}
        for off in [-15, -30, -45, -60, -90, -120, 60, 120, 180, 240, 360]:
            etd2 = etd + timedelta(minutes=off)
            if etd2 < datetime.now(timezone.utc) - timedelta(minutes=5):
                continue
            pts2 = [{**p, "eta": p["eta"] + timedelta(minutes=off)} for p in pts]
            c2, *_ = _evaluate(dep, arr, pts2, st_route, st_dep, st_arr, terr, etd2,
                               eta + timedelta(minutes=off), cruise, mins, track, ac)
            v2 = rules.verdict(c2)
            if rank[v2] < rank[v]:
                fix = {"etd_utc": etd2.isoformat(), "shift_min": off, "verdict": v2,
                       "why": rules.reasons(c2, 1)}
                break

    if v != "GO":
        await say("fix", "done", f"Leaving {abs(fix['shift_min'])} min {'earlier' if fix['shift_min'] < 0 else 'later'} gives {fix['verdict']}"
                  if fix else "No departure time in the next 6 h improves the verdict")
    else:
        await say("fix", "done", "Not needed")
    await say("outs", "active", "Looking for VFR airports near the worst point")

    # ---- ways out from the worst point (VFR stations meeting day minimums now)
    worst_nm = risk["at_nm"] if risk else next((c.get("at_nm") for c in checks if c.get("at_nm")), total / 2)
    wp = min(pts, key=lambda p: abs(p["nm"] - worst_nm))
    outs = []
    for s in stations.values():
        if s["id"] == arr.icao:                       # the destination is not a way out
            continue
        m = s["metars"][-1]
        ok = (m["ceil_ft"] is None or m["ceil_ft"] >= mins["day"]["ceiling_ft"]) and (m["vis_sm"] or 0) >= mins["day"]["vis_sm"]
        if ok and m["cat"] == "VFR":
            d = dist_nm(wp["lat"], wp["lon"], s["lat"], s["lon"])
            b = bearing(wp["lat"], wp["lon"], s["lat"], s["lon"])
            outs.append({"id": s["id"], "nm": round(d), "brg": round(b), "min": round(d / tas * 60),
                         "behind": angle_diff(b, wp["track"]) > 90, "cat": m["cat"]})
    outs = sorted(outs, key=lambda o: o["nm"])[:3]
    await say("outs", "done", ", ".join(f"{o['id']} {o['nm']} NM" for o in outs) if outs else "None meet your minimums")

    def card(apt, st, w, night, when):
        if not st:
            return {"icao": apt.icao, "name": apt.name, "missing": True}
        m = st["metars"][-1]
        age = (datetime.now(timezone.utc) - m["time"]).total_seconds() / 60
        xw = _runway_xw(apt, w)
        return {"icao": apt.icao, "name": apt.name, "station": st["id"], "when": when.isoformat(), "night": night,
                "cat": wx.flight_cat(w["ceil_ft"], w["vis_sm"]), "cat_now": m["cat"],
                "ceil_ft": w["ceil_ft"], "vis_sm": w["vis_sm"], "wdir": w["wdir"], "wspd": w["wspd"], "wgst": w["wgst"],
                "xwind": {"rwy": xw[0], "kt": round(xw[1]), "max": ac["max_xwind_kt"]} if xw else None, "source": w["source"],
                "metar": m["raw"], "metar_age_min": round(age), "taf": (st.get("taf") or {}).get("raw", "")}

    st_list = []
    for s in st_route:
        m = s["metars"][-1]
        st_list.append({"id": s["id"], "lat": s["lat"], "lon": s["lon"], "cat": m["cat"], "ceil_ft": m["ceil_ft"],
                        "vis_sm": m["vis_sm"], "wdir": m["wdir"], "wspd": m["wspd"], "wgst": m["wgst"],
                        "trend": (rules.trend_check("x", s) or {}).get("status") == "CAUTION",
                        "raw": m["raw"], "taf": (s.get("taf") or {}).get("raw", ""),
                        "age_min": round((datetime.now(timezone.utc) - m["time"]).total_seconds() / 60)})

    return {
        "mode": mode, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "plan": {"dep": dep.icao, "arr": arr.icao, "etd_utc": etd.isoformat(), "eta_utc": eta.isoformat(),
                 "ete_min": round(ete_min), "dist_nm": round(total, 1), "track": round(track), "tas_kt": tas,
                 "cruise_ft": cruise, "aircraft": ac, "profile": vp.summary(), "suggest": suggest},
        "verdict": v, "reasons": rules.reasons(checks), "fix": fix,
        "checks": sorted(checks, key=lambda c: rules.ORDER[c["status"]]),
        "dep": card(dep, st_dep, w_dep, night_dep, etd) if w_dep else card(dep, None, None, night_dep, etd),
        "arr": card(arr, st_arr, w_arr, night_arr, eta) if w_arr else card(arr, None, None, night_arr, eta),
        "risk": risk, "risk_ready": scorer.ready, "risk_error": None if scorer.ready else scorer.err,
        "route": {"points": [{"lat": p["lat"], "lon": p["lon"], "nm": round(q["nm"], 1), "eta": p["eta"].isoformat(), "alt": round(p["alt"]),
                              "cloud_msl": q["cloud_msl"], "terrain": q["terrain"], "risk": q["risk"],
                              "station": q["station"]} for p, q in zip(pts, prof)],
                  "stations": st_list, "terrain_ok": terr is not None,
                  "dep": {"lat": dep.lat, "lon": dep.lon}, "arr": {"lat": arr.lat, "lon": arr.lon},
                  "waypoints": [{"id": w["id"], "name": w["name"], "kind": w["kind"], "lat": w["lat"], "lon": w["lon"]} for w in wps],
                  "legs": [{"from": a["id"], "to": b["id"], "nm": round(d), "trk": round(bearing(a["lat"], a["lon"], b["lat"], b["lon"]))}
                           for a, b, d in legs],
                  "how": how, "direct_nm": round(direct)},
        "ways_out": outs,
    }
