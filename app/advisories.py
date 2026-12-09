"""SIGMETs and G-AIRMETs from aviationweather.gov, for the map and a route check.

Convective SIGMET touching the route -> EXCEEDED (red). IFR or mountain-obscuration
AIRMET over the route -> CAUTION. Parsed defensively: the API returns a list of
objects with a coords list of {lat, lon}.
"""
import asyncio
import time
from datetime import datetime, timezone

import httpx

from .config import AWC, USER_AGENT, WX_CACHE_S

_cache = {}
COLORS = {"CONVECTIVE": "#FF3B30", "IFR": "#B26BFF", "MTN OBSCN": "#E68A5C", "TURB": "#FFB020",
          "TURB-HI": "#FFB020", "TURB-LO": "#FFB020", "ICE": "#4FC3F7", "FZLVL": "#4FC3F7", "LLWS": "#FF7AA2", "SFC_WND": "#FF7AA2"}


def _coords(o):
    c = o.get("coords") or o.get("coordinates") or []
    out = []
    for p in c:
        if isinstance(p, dict) and p.get("lat") is not None:
            out.append([float(p["lat"]), float(p["lon"])])
        elif isinstance(p, (list, tuple)) and len(p) >= 2:
            out.append([float(p[1]), float(p[0])])          # geojson order lon, lat
    return out


def _t(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, timezone.utc)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


async def fetch():
    hit = _cache.get("all")
    if hit and time.time() - hit[0] < WX_CACHE_S:
        return hit[1]
    out = []
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=20) as c:
        rs, rg = await asyncio.gather(c.get(f"{AWC}/airsigmet", params={"format": "json"}),
                                      c.get(f"{AWC}/gairmet", params={"format": "json"}), return_exceptions=True)
    if not isinstance(rs, Exception) and rs.status_code == 200:
        for o in rs.json() or []:
            pts = _coords(o)
            if len(pts) < 3:
                continue
            hz = (o.get("hazard") or "").upper()
            out.append({"kind": (o.get("airSigmetType") or "SIGMET").upper(), "hazard": "CONVECTIVE" if "CONV" in hz else hz,
                        "coords": pts, "from": _t(o.get("validTimeFrom")), "to": _t(o.get("validTimeTo")),
                        "raw": o.get("rawAirSigmet") or ""})
    if not isinstance(rg, Exception) and rg.status_code == 200:
        for o in rg.json() or []:
            pts = _coords(o)
            if len(pts) < 3 or int(o.get("forecastHour") or o.get("fcstHr") or 0) > 3:
                continue
            hz = (o.get("hazard") or "").upper()
            vt = _t(o.get("validTime"))
            out.append({"kind": "G-AIRMET", "hazard": hz, "coords": pts, "from": vt, "to": vt,
                        "raw": f"G-AIRMET {hz} valid {vt:%d %H%MZ}" if vt else f"G-AIRMET {hz}"})
    for a in out:
        a["color"] = COLORS.get(a["hazard"], "#9AA4B2")
    _cache["all"] = (time.time(), out)
    return out


def inside(lat, lon, poly):
    """Ray casting, fine at these scales."""
    hit, n = False, len(poly)
    for i in range(n):
        y1, x1 = poly[i]; y2, x2 = poly[(i + 1) % n]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / ((y2 - y1) or 1e-12) + x1:
            hit = not hit
    return hit


def route_checks(advs, pts):
    """Advisories over the route at each point's ETA (G-AIRMET snapshots match within 90 min)."""
    checks, seen = [], set()
    for a in advs:
        if a["hazard"] not in ("CONVECTIVE", "IFR", "MTN OBSCN"):
            continue
        for p in pts:
            t = p["eta"]
            if a["kind"] == "G-AIRMET":
                if a["from"] and abs((a["from"] - t).total_seconds()) > 5400:
                    continue
            elif (a["from"] and t < a["from"]) or (a["to"] and t > a["to"]):
                continue
            if inside(p["lat"], p["lon"], a["coords"]):
                key = (a["kind"], a["hazard"])
                if key in seen:
                    break
                seen.add(key)
                conv = a["hazard"] == "CONVECTIVE"
                name = "Convective SIGMET" if conv else f"{a['kind'].title().replace('G-Airmet', 'G-AIRMET')} {a['hazard']}"
                checks.append({"id": f"adv_{a['hazard'].lower().replace(' ', '_')}", "label": name + " on route",
                               "value": f"NM {p['nm']:.0f}", "limit": "none", "status": "EXCEEDED" if conv else "CAUTION",
                               "src": (a["raw"] or name)[:220], "at_nm": p["nm"],
                               "say": f"{name} covers the route from NM {p['nm']:.0f}"})
                break
    return checks
