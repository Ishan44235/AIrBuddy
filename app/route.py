"""Realistic VFR route: VOR to VOR, the way a student plans a cross-country.

A* over US VORs between the airports. A leg can't be longer than VOR_LEG_NM
(reception range at low altitude). Each extra waypoint costs a few NM so the
route doesn't zig-zag, and the whole route must stay within MAX_DETOUR of the
direct distance, otherwise it falls back to direct. Pilot-typed waypoints
(airports or VORs) are always flown in order.
"""
import heapq

from .airports import navaids
from .geo import dist_nm, cross_track_nm

VOR_LEG_NM = 80.0        # max leg between VORs (110 NM when cruising 8,000 ft or higher)
FIRST_LEG_NM = 50.0      # airport to first VOR / last VOR to airport (70 NM on long routes)
HOP_COST_NM = 4.0        # discourages extra waypoints
MAX_DETOUR = 1.15        # route ≤ 115 % of direct (125 % on routes over 200 NM)
DIRECT_BELOW_NM = 45.0   # short trips: fly direct
MTN_FT = 6000.0          # terrain above this counts as high
MTN_COST = 0.1           # leg cost x (1 + 0.1 * (thousands of ft above MTN_FT)^2): strongly prefers valleys and passes
CLEAR_FT = 2000.0        # a leg whose terrain comes within this of cruise altitude is heavily penalised
BLOCK_MULT = 2.0         # ...and costs double


def _vor_leg(a, b, cruise_ft=3500, grid=None):
    """A* from waypoint a to b through VORs. Returns the list of VORs in between, or None."""
    d = dist_nm(a["lat"], a["lon"], b["lat"], b["lon"])
    if d < DIRECT_BELOW_NM:
        return []
    long = d > 200
    leg_max = 110.0 if cruise_ft >= 8000 else (100.0 if long else VOR_LEG_NM)
    first_max = 70.0 if long else FIRST_LEG_NM
    detour = 1.25 if long else MAX_DETOUR
    hi_direct = grid.typical_along(a, b) if grid is not None else None
    if hi_direct is not None and (hi_direct + CLEAR_FT > cruise_ft or hi_direct > 8000):
        detour = 1.5                                  # mountains on the direct line: allow going well around
    cand = [v for v in navaids()
            if cross_track_nm(v["lat"], v["lon"], a["lat"], a["lon"], b["lat"], b["lon"]) <= max(15.0, (0.3 if long else 0.18) * d)]
    nodes = [a] + cand + [b]
    goal = len(nodes) - 1

    def h(i):
        return dist_nm(nodes[i]["lat"], nodes[i]["lon"], b["lat"], b["lon"])

    best = {0: 0.0}
    prev = {}
    pq = [(h(0), 0.0, 0)]
    while pq:
        _, g, i = heapq.heappop(pq)
        if i == goal:
            break
        if g > best.get(i, 1e18):
            continue
        for j in range(1, len(nodes)):
            if j == i:
                continue
            leg = dist_nm(nodes[i]["lat"], nodes[i]["lon"], nodes[j]["lat"], nodes[j]["lon"])
            lim = first_max if (i == 0 or j == goal) else leg_max
            if leg > lim or (i == 0 and j == goal):
                continue
            g2 = g + leg * _leg_factor(nodes[i], nodes[j], cruise_ft, grid) + (HOP_COST_NM if j != goal else 0)
            if g2 < best.get(j, 1e18):
                best[j] = g2; prev[j] = i
                heapq.heappush(pq, (g2 + h(j), g2, j))
    if goal not in prev:
        return None
    path, k = [], prev[goal]
    while k != 0:
        path.append(nodes[k]); k = prev[k]
    path.reverse()
    path = [v for v in path if dist_nm(v["lat"], v["lon"], a["lat"], a["lon"]) > 8 and dist_nm(v["lat"], v["lon"], b["lat"], b["lon"]) > 8]
    length = sum(dist_nm(p["lat"], p["lon"], q["lat"], q["lon"]) for p, q in zip([a] + path, path + [b]))
    if length <= detour * d:
        return path
    if hi_direct is not None and hi_direct > 7000 and length <= 2.0 * d:
        return path                                   # big mountains: a long way around beats over the top
    return None


def _leg_factor(a, b, cruise_ft, grid):
    """Cost multiplier from the terrain under a leg. Grows with the square of the height above MTN_FT, so
    crossing a 12,000 ft range costs far more than a 9,000 ft pass; legs you can't clear by CLEAR_FT cost double."""
    key = (a["id"], b["id"])
    if grid is not None:
        if key not in _cache:
            _cache[key] = grid.typical_along(a, b)
        hi = _cache[key]
    else:
        hi = None
    if hi is None:
        hi = max(a.get("elev", 0.0), b.get("elev", 0.0))
    x = max(0.0, hi - MTN_FT) / 1000
    f = 1 + MTN_COST * x * x
    if hi + CLEAR_FT > cruise_ft:
        f *= BLOCK_MULT
    return f


_cache = {}


def plan(dep, arr, via=(), mode="vor", cruise_ft=3500, grid=None):
    """dep/arr: Airport. via: list of fix dicts. Returns (waypoints, how)."""
    ends = [{"id": dep.icao, "name": dep.name, "kind": "apt", "lat": dep.lat, "lon": dep.lon}] + list(via) + \
           [{"id": arr.icao, "name": arr.name, "kind": "apt", "lat": arr.lat, "lon": arr.lon}]
    if mode in ("direct", "custom"):
        return ends, ("as drawn" if mode == "custom" else "direct") if via else "direct"
    out, used_vor, failed = [ends[0]], False, False
    for a, b in zip(ends, ends[1:]):
        _cache.clear()
        mid = _vor_leg(a, b, cruise_ft, grid)
        if mid is None:
            failed = True
        if mid:
            used_vor = True
            out += [{**v, "kind": "vor", "name": f"{v['name']} {v['type']} {v['freq']}"} for v in mid]
        out.append(b)
    how = "VOR to VOR" if used_vor else ("direct (no VOR route within range)" if failed else "direct (short trip)")
    if via:
        how += " via your waypoints"
    return out, how
