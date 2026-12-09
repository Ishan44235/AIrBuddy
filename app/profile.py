"""Vertical profile: climb, cruise, descent along the route distance.

Climb rate falls off linearly with altitude (to ~0 near the absolute ceiling).
Climb TAS = climb IAS + 2 % per 1,000 ft. Descent at the aircraft's descent rate
and speed down to pattern altitude (1,000 ft above the destination). If the
route is too short to reach cruise, the plane levels off where climb meets descent.
No winds aloft yet: groundspeed = TAS.
"""
from bisect import bisect_left


def _climb(h0, h1, ac):
    """Table of (nm, alt, min) from h0 to h1."""
    rows, nm, t, h = [(0.0, h0, 0.0)], 0.0, 0.0, h0
    absc = ac["ceiling_ft"] * 1.08
    while h < h1:
        dh = min(100.0, h1 - h)
        roc = max(60.0, ac["climb_fpm"] * (1 - h / absc))
        dt = dh / roc
        tas = ac["climb_kias"] * (1 + 0.02 * h / 1000)
        nm += tas * dt / 60; t += dt; h += dh
        rows.append((nm, h, t))
    return rows


def _descent(h_top, h_bot, ac):
    dt = max(0.0, h_top - h_bot) / ac["descent_fpm"]
    return ac["descent_kt"] * dt / 60, dt


class Profile:
    def __init__(self, total_nm, dep_elev, arr_elev, cruise_ft, ac):
        self.total, self.ac = total_nm, ac
        pat = arr_elev + 1000
        base = max(dep_elev, pat)
        want = max(float(cruise_ft), base)

        def fits(h):
            return _climb(dep_elev, h, ac)[-1][0] + _descent(h, pat, ac)[0] <= total_nm

        if fits(want):
            top = want
        else:                                                # highest level where climb meets descent
            lo, hi = base, want
            for _ in range(30):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if fits(mid) else (lo, mid)
            top = lo
        self.top = top
        self.reached = top >= float(cruise_ft) - 50
        self.climb = _climb(dep_elev, top, ac)
        dn, ddt = _descent(top, pat, ac)
        self.toc_nm, self.toc_min = self.climb[-1][0], self.climb[-1][2]
        self.tod_nm = max(self.toc_nm, total_nm - dn)
        cruise_nm = self.tod_nm - self.toc_nm
        self.tod_min = self.toc_min + cruise_nm / ac["tas_kt"] * 60
        self.dn, self.ddt, self.pat = dn, ddt, pat
        self.ete_min = self.tod_min + (total_nm - self.tod_nm) / ac["descent_kt"] * 60
        self._cx = [r[0] for r in self.climb]

    def alt(self, nm):
        if nm <= self.toc_nm:
            i = min(bisect_left(self._cx, nm), len(self._cx) - 1)
            return self.climb[i][1]
        if nm <= self.tod_nm:
            return self.top
        f = (nm - self.tod_nm) / max(self.total - self.tod_nm, 1e-6)
        return self.top - f * (self.top - self.pat)

    def minutes(self, nm):
        if nm <= self.toc_nm:
            i = min(bisect_left(self._cx, nm), len(self._cx) - 1)
            return self.climb[i][2]
        if nm <= self.tod_nm:
            return self.toc_min + (nm - self.toc_nm) / self.ac["tas_kt"] * 60
        return self.tod_min + (nm - self.tod_nm) / self.ac["descent_kt"] * 60

    def summary(self):
        return {"toc_nm": round(self.toc_nm, 1), "toc_min": round(self.toc_min), "tod_nm": round(self.tod_nm, 1),
                "top_ft": round(self.top), "reached": self.reached, "ete_min": round(self.ete_min)}
