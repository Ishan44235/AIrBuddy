"""Airport lookup (position, field elevation, runway true headings).

Uses the OurAirports CSVs (downloaded automatically on first run). If they are missing, a small built-in
table for central Pennsylvania keeps the demo working offline.
"""
from dataclasses import dataclass, field
from functools import lru_cache

import pandas as pd

from .config import OURAIRPORTS, CACHE


@dataclass
class Airport:
    icao: str
    name: str
    lat: float
    lon: float
    elev_ft: float
    runways: list = field(default_factory=list)     # [{"ident": "24", "hdg_true": 237.0, "len_ft": 6701}]

    @property
    def headings(self):
        return [r["hdg_true"] for r in self.runways if r.get("hdg_true") is not None]


BUILTIN = {  # used only when OurAirports isn't downloaded (offline demo)
    "KUNV": ("University Park", 40.8493, -77.8487, 1239, [("06", 57), ("24", 237)]),
    "KAOO": ("Altoona-Blair County", 40.2964, -78.3200, 1504, [("03", 31), ("21", 211), ("07", 69), ("25", 249)]),
    "KPSB": ("Mid-State", 40.8844, -78.0873, 1948, [("06", 54), ("24", 234), ("16", 158), ("34", 338)]),
    "KJST": ("Johnstown-Cambria County", 40.3161, -78.8339, 2284, [("05", 41), ("23", 221), ("15", 141), ("33", 321)]),
    "KHMZ": ("Bedford County", 40.0853, -78.5139, 1162, [("14", 132), ("32", 312)]),
    "KIPT": ("Williamsport Regional", 41.2418, -76.9211, 529, [("09", 85), ("27", 265), ("12", 116), ("30", 296)]),
    "KMDT": ("Harrisburg Intl", 40.1935, -76.7634, 310, [("13", 122), ("31", 302)]),
}


OA_URL = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/{}.csv"


def ensure_data():
    """Download the OurAirports CSVs once (about 18 MB) if they aren't there."""
    OURAIRPORTS.mkdir(parents=True, exist_ok=True)
    for name in ("airports", "runways", "navaids"):
        f = OURAIRPORTS / f"{name}.csv"
        if f.exists() and f.stat().st_size > 1000:
            continue
        try:
            import httpx
            r = httpx.get(OA_URL.format(name), timeout=60, follow_redirects=True)
            r.raise_for_status()
            f.write_bytes(r.content)
            print(f"[airports] downloaded {name}.csv")
        except Exception as e:                       # offline: built-in table still works
            print(f"[airports] could not download {name}.csv ({e})")


@lru_cache(maxsize=1)
def _tables():
    ensure_data()
    ap_csv, rw_csv = OURAIRPORTS / "airports.csv", OURAIRPORTS / "runways.csv"
    if not ap_csv.exists():
        return None
    cache = CACHE / "airports_v2.parquet"
    if cache.exists() and cache.stat().st_mtime > ap_csv.stat().st_mtime:
        ap = pd.read_parquet(cache)
    else:
        ap = pd.read_csv(ap_csv, usecols=["ident", "type", "name", "latitude_deg", "longitude_deg", "elevation_ft",
                                          "iso_country", "municipality", "gps_code", "local_code", "icao_code", "iata_code"],
                         dtype=str, low_memory=False)
        ap = ap[ap.type.isin(["small_airport", "medium_airport", "large_airport"])]
        ap.to_parquet(cache, index=False)
    rw = pd.read_csv(rw_csv, usecols=["airport_ident", "le_ident", "he_ident", "le_heading_degT",
                                      "he_heading_degT", "length_ft", "closed"], dtype=str, low_memory=False)
    rw = rw[rw.closed != "1"]
    # code -> ident. US airports win, bigger airports win, and ICAO/IATA beat local codes,
    # so "SCE" is State College (KUNV), "UNV" too, "JFK" is KJFK.
    size = {"large_airport": 0, "medium_airport": 1, "small_airport": 2}
    order = ap.assign(_us=(ap.iso_country != "US").astype(int), _sz=ap.type.map(size)).sort_values(["_us", "_sz"])
    alias = {}
    for col in ("icao_code", "ident", "gps_code", "iata_code", "local_code"):
        for ident, code in zip(order.ident, order[col]):
            if isinstance(code, str) and code:
                alias.setdefault(code.upper(), ident)
    return ap.set_index("ident"), rw.groupby("airport_ident"), alias


def lookup(code: str) -> Airport | None:
    code = (code or "").strip().upper()
    if not code:
        return None
    t = _tables()
    if t is None:
        key = code if code in BUILTIN else "K" + code
        if key not in BUILTIN:
            return None
        n, la, lo, el, rws = BUILTIN[key]
        return Airport(key, n, la, lo, el, [{"ident": i, "hdg_true": float(h)} for i, h in rws])
    ap, rw, alias = t
    ident = alias.get(code) or (alias.get("K" + code) if len(code) == 3 else None)
    if ident is None or ident not in ap.index:
        return None
    r = ap.loc[ident]
    runways = []
    if ident in rw.groups:
        for x in rw.get_group(ident).itertuples():
            for ide, h in ((x.le_ident, x.le_heading_degT), (x.he_ident, x.he_heading_degT)):
                h = pd.to_numeric(h, errors="coerce")
                if pd.notna(h):
                    runways.append({"ident": ide, "hdg_true": float(h),
                                    "len_ft": pd.to_numeric(x.length_ft, errors="coerce")})
    icao = _code(r, ident)
    a = Airport(icao, r["name"], float(r.latitude_deg), float(r.longitude_deg),
                float(pd.to_numeric(r.elevation_ft, errors="coerce") or 0.0), runways)
    a.iata = r.iata_code if isinstance(r.iata_code, str) else ""
    return a


def _code(r, ident):
    for c in (r.icao_code, r.gps_code):
        if isinstance(c, str) and c:
            return c
    return ident


def search(q: str, limit=10):
    """Autocomplete: ICAO, 3-letter FAA/IATA code, city or name. Exact code matches first, then big airports."""
    q = (q or "").strip().upper()
    t = _tables()
    if t is None or len(q) < 2:
        return [{"icao": k, "name": v[0], "iata": ""} for k, v in BUILTIN.items() if k.startswith(q) or q in v[0].upper()][:limit]
    ap = t[0]
    us = ap[ap.iso_country == "US"]
    codes = us[["icao_code", "gps_code", "iata_code", "local_code"]].fillna("")
    exact = codes.eq(q).any(axis=1) | (codes.gps_code == "K" + q)
    prefix = codes.apply(lambda c: c.str.startswith(q)).any(axis=1)
    text = us.name.str.upper().str.contains(q, regex=False) | us.municipality.fillna("").str.upper().str.contains(q, regex=False)
    m = us[exact | prefix | text]
    m = m.assign(_x=(~exact[m.index]).astype(int), _sz=m.type.map({"large_airport": 0, "medium_airport": 1, "small_airport": 2}))
    out = []
    for ident, r in m.sort_values(["_x", "_sz"]).head(limit).iterrows():
        out.append({"icao": _code(r, ident), "name": r["name"], "iata": r.iata_code if isinstance(r.iata_code, str) else "",
                    "city": r.municipality if isinstance(r.municipality, str) else ""})
    return out


@lru_cache(maxsize=1)
def navaids():
    """US VORs (VOR, VOR-DME, VORTAC) for VOR-to-VOR routing."""
    f = OURAIRPORTS / "navaids.csv"
    if not f.exists():
        ensure_data()
    if not f.exists():
        return []
    nv = pd.read_csv(f, usecols=["ident", "name", "type", "frequency_khz", "latitude_deg", "longitude_deg", "iso_country",
                                 "elevation_ft", "magnetic_variation_deg"],
                     dtype={"ident": str, "name": str, "type": str})
    nv = nv[(nv.iso_country == "US") & nv.type.isin(["VOR", "VOR-DME", "VORTAC"])].dropna(subset=["latitude_deg"])
    return [{"id": r.ident, "name": r.name, "type": r.type, "freq": round(r.frequency_khz / 1000, 2),
             "lat": float(r.latitude_deg), "lon": float(r.longitude_deg),
             "elev": float(r.elevation_ft) if pd.notna(r.elevation_ft) else 0.0,
             "var": float(r.magnetic_variation_deg) if pd.notna(r.magnetic_variation_deg) else 0.0} for r in nv.itertuples()]


def mag_var(lat, lon):
    """Magnetic variation (east +) from the nearest VOR; good to about a degree."""
    from .geo import dist_nm
    vs = navaids()
    if not vs:
        return 0.0
    return min(vs, key=lambda v: dist_nm(lat, lon, v["lat"], v["lon"]))["var"]


def fix(code: str):
    """A waypoint typed by the pilot: an airport, a VOR identifier, or a map point 'lat/lon'."""
    code = (code or "").strip().upper()
    if "/" in code:
        try:
            la, lo = (float(x) for x in code.split("/"))
            if -90 <= la <= 90 and -180 <= lo <= 180:
                return {"id": f"{la:.3f}/{lo:.3f}", "name": "Map point", "kind": "user", "lat": la, "lon": lo}
        except ValueError:
            return None
    # Flight-plan convention: a 2-3 letter ident is a VOR if one exists (HAR = Harrisburg VOR);
    # airports are typed with their K-code (KCXY). Otherwise fall back to the airport.
    if len(code) <= 3:
        for v in navaids():
            if v["id"] == code:
                return {"id": v["id"], "name": f"{v['name']} {v['type']} {v['freq']}", "kind": "vor", "lat": v["lat"], "lon": v["lon"]}
    a = lookup(code)
    if a:
        return {"id": a.icao, "name": a.name, "kind": "apt", "lat": a.lat, "lon": a.lon}
    for v in navaids():
        if v["id"] == code:
            return {"id": v["id"], "name": f"{v['name']} {v['type']} {v['freq']}", "kind": "vor", "lat": v["lat"], "lon": v["lon"]}
    return None
