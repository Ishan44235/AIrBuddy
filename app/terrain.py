"""Terrain along the route.

Primary: Open-Meteo elevation API (Copernicus 90 m DEM). Free, no key, up to
100 points per request, so a whole route is 1-2 requests.
Fallback: USGS EPQS (3DEP), one point per request, with retries.

Each route point gets the highest of 3 samples: on course and CORRIDOR_NM
either side. Results are cached on disk. A few failed points are tolerated;
only if almost nothing comes back does the app say terrain is unavailable.
LAST_ERROR keeps the reason so the UI and /api/terrain/test can show it.
"""
import asyncio
import json
import time

import httpx

from .config import EPQS, CACHE, CORRIDOR_NM, USER_AGENT
from .geo import destination

OPEN_METEO = "https://api.open-meteo.com/v1/elevation"
BUDGET_S = 25          # hard limit for one elevation lookup; whatever came back by then is used
USGS_TIMEOUT_S = 8
USGS_GIVE_UP = 4       # stop asking USGS after this many failures in a row
M_TO_FT = 3.28084
_FILE = CACHE / "terrain_cache.json"
try:
    _mem = json.loads(_FILE.read_text())
except (FileNotFoundError, json.JSONDecodeError):
    _mem = {}
LAST_ERROR = None
_grid_cooldown = {"until": 0.0}
LAST_SOURCE = None


def _key(lat, lon):
    return f"{lat:.3f},{lon:.3f}"


def _err(e):
    return f"{type(e).__name__}: {e}"[:200]


async def _open_meteo(client, pts):
    """pts: [(lat, lon)] -> {key: ft}. Batches of 100."""
    out = {}
    for i in range(0, len(pts), 100):
        chunk = pts[i:i + 100]
        params = {"latitude": ",".join(f"{a:.4f}" for a, _ in chunk), "longitude": ",".join(f"{b:.4f}" for _, b in chunk)}
        r = await client.get(OPEN_METEO, params=params)
        if r.status_code == 429:                                  # rate limited: one short wait, then give up
            await asyncio.sleep(min(float(r.headers.get("Retry-After", 2) or 2), 5))
            r = await client.get(OPEN_METEO, params=params)
        r.raise_for_status()
        vals = r.json().get("elevation") or []
        for (a, b), v in zip(chunk, vals):
            if v is not None and v > -500:
                out[_key(a, b)] = float(v) * M_TO_FT
    return out


async def _epqs_one(client, sem, lat, lon, state):
    if state["fails"] >= USGS_GIVE_UP:
        return None
    for attempt in range(2):
        try:
            async with sem:
                if state["fails"] >= USGS_GIVE_UP:
                    return None
                r = await client.get(EPQS, params={"x": f"{lon:.5f}", "y": f"{lat:.5f}", "units": "Feet", "wkid": 4326},
                                     timeout=USGS_TIMEOUT_S)
            r.raise_for_status()
            j = r.json()
            v = j.get("value", j.get("elevation"))
            v = float(v) if v not in (None, "") else None
            state["fails"] = 0
            return None if v is None or v < -1000 else v
        except (httpx.HTTPError, ValueError) as e:
            global LAST_ERROR
            LAST_ERROR = "USGS " + _err(e)
            state["fails"] += 1
            if state["fails"] >= USGS_GIVE_UP:
                return None
            await asyncio.sleep(0.5)
    return None


async def _epqs(client, pts):
    sem, state = asyncio.Semaphore(8), {"fails": 0}
    vals = await asyncio.gather(*[_epqs_one(client, sem, a, b, state) for a, b in pts])
    return {_key(a, b): v for (a, b), v in zip(pts, vals) if v is not None}


async def elevations(pts, usgs=True):
    """[(lat, lon)] -> {key: ft}: cache, then Open-Meteo, then USGS for short lists.
    Never takes longer than BUDGET_S: on timeout, whatever arrived is kept."""
    global LAST_ERROR, LAST_SOURCE
    need = [(a, b) for a, b in pts if _key(a, b) not in _mem]
    if need:
        got = {}

        async def fetch():
            global LAST_ERROR, LAST_SOURCE
            async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=True) as c:
                try:
                    got.update(await _open_meteo(c, need))
                    LAST_SOURCE = "Open-Meteo (Copernicus DEM)"
                except (httpx.HTTPError, ValueError) as e:
                    LAST_ERROR = "Open-Meteo " + _err(e)
                rest = [(a, b) for a, b in need if _key(a, b) not in got]
                if rest and usgs and len(rest) <= 400:
                    more = await _epqs(c, rest)
                    if more:
                        LAST_SOURCE = (LAST_SOURCE + " + USGS 3DEP") if got else "USGS 3DEP"
                    got.update(more)

        try:
            await asyncio.wait_for(fetch(), BUDGET_S)
        except asyncio.TimeoutError:
            LAST_ERROR = (LAST_ERROR or "") + f" (gave up after {BUDGET_S} s)"
        if got:
            _mem.update(got)
            try:
                _FILE.write_text(json.dumps(_mem))
            except OSError:
                pass
    return {_key(a, b): _mem.get(_key(a, b)) for a, b in pts}


async def corridor_max(points, track_deg):
    """points: [(lat, lon)], track_deg: one track or one per point.
    Returns [max_ft | None], or None if (almost) nothing came back."""
    tracks = track_deg if isinstance(track_deg, (list, tuple)) else [track_deg] * len(points)
    trios = [[(la, lo), destination(la, lo, t + 90, CORRIDOR_NM), destination(la, lo, t - 90, CORRIDOR_NM)]
             for (la, lo), t in zip(points, tracks)]
    elev = await elevations([p for trio in trios for p in trio])
    out = []
    for trio in trios:
        vals = [elev.get(_key(a, b)) for a, b in trio]
        vals = [v for v in vals if v is not None]
        out.append(max(vals) if vals else None)
    if sum(v is not None for v in out) < 0.5 * len(out):
        return None
    return out


class Grid:
    """Coarse elevation grid over the route corridor, used to pick VOR legs that avoid high ground."""

    def __init__(self, lat0, lon0, step, nlat, nlon, vals):
        self.lat0, self.lon0, self.step, self.nlat, self.nlon, self.v = lat0, lon0, step, nlat, nlon, vals

    def at(self, lat, lon):
        """Highest of the 4 surrounding grid nodes (conservative)."""
        i = int((lat - self.lat0) / self.step); j = int((lon - self.lon0) / self.step)
        vals = [self.v.get((a, b)) for a in (i, i + 1) for b in (j, j + 1)]
        vals = [x for x in vals if x is not None]
        return max(vals) if vals else None

    def mean_at(self, lat, lon):
        i = int((lat - self.lat0) / self.step); j = int((lon - self.lon0) / self.step)
        vals = [self.v.get((a, b)) for a in (i, i + 1) for b in (j, j + 1)]
        vals = [x for x in vals if x is not None]
        return sum(vals) / len(vals) if vals else None

    def typical_along(self, a, b):
        """Highest of the cell-averaged terrain along a leg: the ground you'd fly over, without isolated peaks."""
        from .geo import dist_nm, interpolate
        d = dist_nm(a["lat"], a["lon"], b["lat"], b["lon"])
        n = max(2, int(d / (self.step * 30)) + 1)
        vals = [self.mean_at(*interpolate(a["lat"], a["lon"], b["lat"], b["lon"], k / (n - 1))) for k in range(n)]
        vals = [x for x in vals if x is not None]
        return max(vals) if vals else None

    def max_along(self, a, b):
        from .geo import dist_nm, interpolate
        d = dist_nm(a["lat"], a["lon"], b["lat"], b["lon"])
        n = max(2, int(d / (self.step * 30)) + 1)               # about every half grid cell
        vals = [self.at(*interpolate(a["lat"], a["lon"], b["lat"], b["lon"], k / (n - 1))) for k in range(n)]
        vals = [x for x in vals if x is not None]
        return max(vals) if vals else None


async def grid(lat0, lat1, lon0, lon1, max_pts=1500):
    """Fetch a grid of elevations (cached). Returns Grid, or None if the service is unreachable."""
    import math
    raw = math.sqrt(max((lat1 - lat0) * (lon1 - lon0), 1e-6) / max_pts)
    step = next((s for s in (0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1.0) if s >= raw), 1.0)   # fixed steps: cache hits
    lat0, lon0 = math.floor(lat0 / step) * step, math.floor(lon0 / step) * step
    nlat, nlon = int((lat1 - lat0) / step) + 2, int((lon1 - lon0) / step) + 2
    nodes = [(i, j, round(lat0 + i * step, 3), round(lon0 + j * step, 3)) for i in range(nlat) for j in range(nlon)]
    if _grid_cooldown["until"] > time.time():                  # recently rate limited: skip, route without terrain
        return None
    elev = await elevations([(la, lo) for _, _, la, lo in nodes], usgs=False)
    if sum(v is not None for v in elev.values()) < 0.5 * len(nodes):
        _grid_cooldown["until"] = time.time() + 60
    vals = {(i, j): elev.get(_key(la, lo)) for i, j, la, lo in nodes}
    if sum(v is not None for v in vals.values()) < 0.5 * len(vals):
        return None
    return Grid(lat0, lon0, step, nlat, nlon, vals)