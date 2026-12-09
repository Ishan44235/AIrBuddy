"""Live METAR/TAF from aviationweather.gov (no key), parsed into one shape.

Station dict:
  {"id","lat","lon","elev_ft",
   "metars":[{"time","ceil_ft","vis_sm","wdir","wspd","wgst","temp_c","dew_c","altim_inhg","wx","raw","cat"}],  # oldest -> newest
   "taf": {"raw","issued","periods":[{"start","end","kind","prob","ceil_ft","vis_sm","wdir","wspd","wgst","wx","text"}]} | None}

DEMO mode returns built-in SAMPLE weather for central PA so the app runs offline.
"""
import asyncio
import math
import time
from datetime import datetime, timedelta, timezone

import httpx

from .config import AWC, USER_AGENT, WX_CACHE_S

_cache = {}
CEIL_COVERS = {"BKN", "OVC", "OVX", "VV"}


# ------------------------------------------------------------------ parsing helpers
def _t(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    s = str(v).replace("Z", "+00:00").replace(" ", "T")
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = v.replace("+", "").strip()
        if v.upper() in ("VRB", "M"):
            return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _vis(v):
    if isinstance(v, str) and v.strip().endswith("+"):
        return 10.0
    x = _num(v)
    return None if x is None else min(x, 10.0)


def _ceiling(clouds):
    bases = [_num(c.get("base")) for c in clouds or [] if str(c.get("cover", "")).upper() in CEIL_COVERS]
    bases = [b for b in bases if b is not None]
    return min(bases) if bases else None          # None = no ceiling


def _altim(v):
    x = _num(v)
    if x is None:
        return None
    return x / 33.8639 if x > 100 else x          # AWC gives hPa


def flight_cat(ceil, vis):
    c = 1e9 if ceil is None else ceil
    v = 99 if vis is None else vis
    if c < 500 or v < 1: return "LIFR"
    if c < 1000 or v < 3: return "IFR"
    if c <= 3000 or v <= 5: return "MVFR"
    return "VFR"


def _period_text(p):
    w = ""
    if p["wspd"] is not None:
        d = "VRB" if p["wdir"] is None else f"{int(p['wdir']):03d}"
        w = f"{d}{int(p['wspd']):02d}" + (f"G{int(p['wgst']):02d}" if p["wgst"] else "") + "KT"
    v = "" if p["vis_sm"] is None else ("P6SM" if p["vis_sm"] >= 6 else f"{p['vis_sm']:g}SM")
    c = "" if p["ceil_ft"] is None else f"CIG {int(p['ceil_ft'])}"
    head = (p["kind"] or "BASE") + (f"{int(p['prob'])}" if p.get("prob") else "")
    return " ".join(x for x in [head, p["start"].strftime("%d%H%MZ"), w, v, p["wx"] or "", c] if x)


def parse_metar(m):
    clouds = m.get("clouds") or []
    ceil, vis = _ceiling(clouds), _vis(m.get("visib"))
    return {"time": _t(m.get("obsTime") or m.get("reportTime")), "ceil_ft": ceil, "vis_sm": vis,
            "wdir": _num(m.get("wdir")), "wspd": _num(m.get("wspd")) or 0.0, "wgst": _num(m.get("wgst")),
            "temp_c": _num(m.get("temp")), "dew_c": _num(m.get("dewp")), "altim_inhg": _altim(m.get("altim")),
            "wx": m.get("wxString") or "", "raw": m.get("rawOb") or "", "cat": m.get("fltCat") or flight_cat(ceil, vis)}


def parse_taf(t):
    periods = []
    for f in t.get("fcsts") or []:
        p = {"start": _t(f.get("timeFrom")), "end": _t(f.get("timeTo")),
             "kind": (f.get("fcstChange") or None), "prob": _num(f.get("probability")),
             "ceil_ft": _ceiling(f.get("clouds")), "vis_sm": _vis(f.get("visib")),
             "wdir": _num(f.get("wdir")), "wspd": _num(f.get("wspd")), "wgst": _num(f.get("wgst")),
             "wx": f.get("wxString") or ""}
        if p["start"] and p["end"]:
            p["text"] = _period_text(p)
            periods.append(p)
    return {"raw": t.get("rawTAF") or "", "issued": _t(t.get("issueTime")), "periods": periods}


# ------------------------------------------------------------------ live fetch
async def fetch_live(bbox):
    """bbox = (lat0, lon0, lat1, lon1)."""
    key = tuple(round(x, 1) for x in bbox)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < WX_CACHE_S:
        return hit[1]
    b = ",".join(f"{x:.3f}" for x in bbox)
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=20) as c:
        rm, rt = await asyncio.gather(c.get(f"{AWC}/metar", params={"bbox": b, "hours": 3, "format": "json"}),
                                      c.get(f"{AWC}/taf", params={"bbox": b, "format": "json"}))
    rm.raise_for_status(); rt.raise_for_status()
    stations = {}
    for m in rm.json() or []:
        sid = m.get("icaoId")
        if not sid or m.get("lat") is None:
            continue
        s = stations.setdefault(sid, {"id": sid, "lat": float(m["lat"]), "lon": float(m["lon"]),
                                      "elev_ft": (_num(m.get("elev")) or 0) * 3.281, "metars": [], "taf": None})
        s["metars"].append(parse_metar(m))
    for t in rt.json() or []:
        sid = t.get("icaoId")
        if sid in stations:
            stations[sid]["taf"] = parse_taf(t)
    for s in stations.values():
        s["metars"] = sorted([m for m in s["metars"] if m["time"]], key=lambda m: m["time"])
    out = {k: v for k, v in stations.items() if v["metars"]}
    _cache[key] = (time.time(), out)
    return out


# ------------------------------------------------------------------ demo (SAMPLE) weather
def demo_stations(now=None):
    """SAMPLE weather for central PA, built relative to 'now'. Not real weather."""
    now = (now or datetime.now(timezone.utc)).replace(minute=53, second=0, microsecond=0)
    if now > datetime.now(timezone.utc):
        now -= timedelta(hours=1)
    spec = {  # id: lat, lon, elev, [ceil 2h ago, 1h ago, now], vis, wind (dir, spd, gst), temp, dew, taf_ceil_later, tempo
        "KUNV": (40.8493, -77.8487, 1239, [5000, 4500, 3500], 10, (260, 12, 18), 6, -1, 3000, None),
        "KAOO": (40.2964, -78.3200, 1504, [5000, 4000, 3200], 10, (250, 12, 18), 5, 1, 2500, (1600, 4, "-SHRA")),
        "KPSB": (40.8844, -78.0873, 1948, [3200, 3000, 2800], 8, (270, 14, 20), 3, 0, 2500, None),
        "KJST": (40.3161, -78.8339, 2284, [1500, 1100, 800], 3, (240, 10, None), 4, 3, 700, (500, 2, "BR")),
        "KHMZ": (40.0853, -78.5139, 1162, [2600, 2400, 2200], 6, (240, 9, None), 7, 2, 2000, None),
        "KIPT": (41.2418, -76.9211, 529, [4000, 4500, 5000], 10, (280, 8, None), 7, -3, None, None),
        "KMDT": (40.1935, -76.7634, 310, [None, None, None], 10, (270, 10, 16), 8, -4, None, None),
    }
    out = {}
    for sid, (la, lo, el, ceils, vis, (wd, ws, wg), t, d, later, tempo) in spec.items():
        metars = []
        for k, c in enumerate(ceils):
            tm = now - timedelta(hours=2 - k)
            v = vis if k == 2 else min(10, vis + 2 * (2 - k))
            cov = f"BKN{int(c/100):03}" if c else "SCT050"
            raw = (f"METAR {sid} {tm:%d%H%M}Z {wd:03}{ws:02}{'G%02d' % wg if wg else ''}KT "
                   f"{'10' if v >= 10 else int(v)}SM {cov} {t:02}/{'M%02d' % -d if d < 0 else '%02d' % d} A3001")
            metars.append({"time": tm, "ceil_ft": c, "vis_sm": float(v), "wdir": float(wd), "wspd": float(ws),
                           "wgst": float(wg) if wg else None, "temp_c": float(t), "dew_c": float(d),
                           "altim_inhg": 30.01, "wx": "", "raw": raw, "cat": flight_cat(c, v)})
        taf = None
        if later is not None or tempo:
            issued = now - timedelta(hours=3)
            base = {"start": issued, "end": now + timedelta(hours=1), "kind": None, "prob": None,
                    "ceil_ft": ceils[-1], "vis_sm": float(vis), "wdir": float(wd), "wspd": float(ws),
                    "wgst": float(wg) if wg else None, "wx": ""}
            fm = dict(base, start=now + timedelta(hours=1), end=now + timedelta(hours=24), kind="FM",
                      ceil_ft=later, vis_sm=6.0 if tempo else float(vis), wx="-SHRA" if tempo else "")
            periods = [base, fm]
            if tempo:
                periods.append(dict(base, start=now + timedelta(hours=1, minutes=7), end=now + timedelta(hours=5),
                                    kind="TEMPO", ceil_ft=tempo[0], vis_sm=float(tempo[1]), wx=tempo[2]))
            for p in periods:
                p["text"] = _period_text(p)
            taf = {"raw": f"TAF {sid} {issued:%d%H%M}Z (SAMPLE) " + " ".join(p["text"] for p in periods[1:]),
                   "issued": issued, "periods": periods}
        out[sid] = {"id": sid, "lat": la, "lon": lo, "elev_ft": float(el), "metars": metars, "taf": taf}
    return out


async def get_stations(bbox, demo=False):
    if demo:
        return demo_stations(), "sample"
    return await fetch_live(bbox), "live"
