"""Step 4: historical METARs for every labeled accident, from the IEM ASOS archive.

Run from the project root:   python pipeline/join_weather.py
Reads:  data/processed/cohort_labeled.parquet
Writes: data/cache/iem/<STATION>_<YYYYMMDD>.csv     (one per station-day, never fetched twice)
        data/processed/wx_window.parquet             (every obs in the 3 h before each event)
        data/processed/station_map.parquet           (which station each event used)

Resumable: stop it any time (Ctrl+C) and run again; cached days are skipped.
Paced at one request every 2-30 s (adapts to the server) -> expect 2-4 hours the
first time. Leave it running; reruns only fetch what is missing.
"""
import io
import math
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
CACHE = ROOT / "data" / "cache" / "iem"
NETCACHE = ROOT / "data" / "cache" / "iem_networks"
for p in (CACHE, NETCACHE):
    p.mkdir(parents=True, exist_ok=True)

IEM_ASOS = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
IEM_NET = "https://mesonet.agron.iastate.edu/geojson/network/{net}.geojson"
HEADERS = {"User-Agent": "PreFlightCopilot/0.1 (Penn State student research)"}
WINDOW_H = 3
MAX_STATION_NM = 30
SLEEP_S = 3.0          # starting gap between requests; grows on 429, shrinks slowly on success
SLEEP_MIN, SLEEP_MAX = 2.0, 30.0

STATES = ["AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
          "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM",
          "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA",
          "WV", "WI", "WY", "PR"]

session = requests.Session()
session.headers.update(HEADERS)


def get(url, params=None, tries=12):
    """Polite GET: obeys Retry-After, backs off exponentially, and slows the
    whole run down after every 429 so the server stops refusing."""
    global SLEEP_S
    wait = 30
    for k in range(tries):
        try:
            r = session.get(url, params=params, timeout=120)
            if r.status_code == 200:
                SLEEP_S = max(SLEEP_MIN, SLEEP_S * 0.95)          # ease back toward the minimum
                return r
            if r.status_code == 429:
                SLEEP_S = min(SLEEP_MAX, SLEEP_S * 1.5)
                ra = r.headers.get("Retry-After")
                wait = int(ra) if ra and ra.isdigit() else wait
                print(f"   429 rate-limited: waiting {wait}s, gap now {SLEEP_S:.1f}s (try {k + 1})")
            else:
                print(f"   HTTP {r.status_code}: waiting {wait}s (try {k + 1})")
        except requests.RequestException as e:
            print(f"   {type(e).__name__}: waiting {wait}s (try {k + 1})")
        time.sleep(wait)
        wait = min(wait * 2, 600)
    raise RuntimeError(f"gave up after {tries} tries: {params.get('station') if params else url}")


# ------------------------------------------------------------------ stations
def station_list() -> pd.DataFrame:
    out = NETCACHE / "all_asos.parquet"
    if out.exists():
        return pd.read_parquet(out)
    rows = []
    for st in STATES:
        net = f"{st}_ASOS"
        r = get(IEM_NET.format(net=net))
        for f in r.json().get("features", []):
            p = f.get("properties", {}); lon, lat = f["geometry"]["coordinates"][:2]
            rows.append({"sid": p.get("sid") or p.get("id"), "name": p.get("sname"),
                         "lat": lat, "lon": lon, "elev_m": p.get("elevation"), "network": net})
        print(f"   {net}: {len(rows):,} stations so far"); time.sleep(0.3)
    df = pd.DataFrame(rows).dropna(subset=["sid", "lat", "lon"])
    df.to_parquet(out, index=False)
    return df


def nm(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi, dl = p2 - p1, np.radians(lon2 - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * 3440.065 * np.arcsin(np.sqrt(a))


def pick_station(ev, st: pd.DataFrame, by_id: dict):
    """Prefer the station the investigator used, then the nearest airport,
    then the closest ASOS -- each only if within MAX_STATION_NM."""
    for col in ["wx_obs_fac_id", "ev_nr_apt_id", "dprt_apt_id"]:
        v = getattr(ev, col, None)
        raw = "" if v is None or pd.isna(v) else str(v).strip().upper()
        for cand in (raw, raw[1:] if len(raw) == 4 and raw.startswith("K") else None):
            if cand and cand in by_id:
                s = by_id[cand]
                d = nm(ev.lat, ev.lon, s["lat"], s["lon"])
                if d <= MAX_STATION_NM:
                    return cand, float(d), col
    d = nm(ev.lat, ev.lon, st.lat.to_numpy(), st.lon.to_numpy())
    i = int(np.argmin(d))
    return (st.sid.iloc[i], float(d[i]), "nearest") if d[i] <= MAX_STATION_NM else (None, float(d[i]), "none")


# ------------------------------------------------------------------ fetch
def fetch_day(sid: str, day: pd.Timestamp) -> pd.DataFrame:
    path = CACHE / f"{sid}_{day:%Y%m%d}.csv"
    if not path.exists():
        nxt = day + timedelta(days=1)
        params = {"station": sid, "data": "all", "tz": "Etc/UTC", "format": "onlycomma",
                  "latlon": "no", "elev": "no", "missing": "empty", "trace": "empty",
                  "direct": "no", "report_type": ["3", "4"],
                  "year1": day.year, "month1": day.month, "day1": day.day,
                  "year2": nxt.year, "month2": nxt.month, "day2": nxt.day}
        r = get(IEM_ASOS, params)
        path.write_text(r.text, encoding="utf-8")
        time.sleep(SLEEP_S)
    try:
        return pd.read_csv(path, low_memory=False)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def num(df, c):
    return pd.to_numeric(df[c], errors="coerce") if c in df else pd.Series(np.nan, index=df.index)


def parse(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "valid" not in df:
        return pd.DataFrame()
    out = pd.DataFrame({"valid_utc": pd.to_datetime(df["valid"], utc=True, errors="coerce")})
    ceil = pd.Series(np.nan, index=df.index)
    for i in range(1, 5):
        cov = df.get(f"skyc{i}", pd.Series("", index=df.index)).astype(str).str.strip().str.upper()
        hgt = num(df, f"skyl{i}")
        layer = hgt.where(cov.isin(["BKN", "OVC", "VV"]))
        ceil = np.fmin(ceil, layer)                              # fmin ignores NaN
    out["ceiling_ft"] = ceil                                     # NaN = no ceiling
    out["vis_sm"] = num(df, "vsby")
    out["wind_dir"] = num(df, "drct")
    out["wind_kt"] = num(df, "sknt")
    out["gust_kt"] = num(df, "gust")
    out["temp_c"] = (num(df, "tmpf") - 32) / 1.8
    out["dew_c"] = (num(df, "dwpf") - 32) / 1.8
    out["altim_inhg"] = num(df, "alti")
    out["wx_codes"] = df.get("wxcodes", pd.Series("", index=df.index)).fillna("").astype(str)
    out["raw"] = df.get("metar", pd.Series("", index=df.index)).fillna("").astype(str)
    return out.dropna(subset=["valid_utc"])


# ------------------------------------------------------------------ main
def main():
    ev = pd.read_parquet(PROC / "cohort_labeled.parquet")
    ev["event_utc"] = pd.to_datetime(ev["event_utc"], utc=True)
    print(f"{len(ev):,} events")

    print("1) Station list")
    st = station_list()
    by_id = {r.sid: {"lat": r.lat, "lon": r.lon} for r in st.itertuples()}
    print(f"   {len(st):,} ASOS stations")

    print("2) Station per event")
    picks = [pick_station(r, st, by_id) for r in ev.itertuples()]
    ev["station"], ev["station_nm"], ev["station_src"] = zip(*picks)
    print("   " + " | ".join(f"{k}: {v:,}" for k, v in ev.station_src.value_counts().items()))
    ev[["ev_id", "aircraft_key", "station", "station_nm", "station_src"]].to_parquet(PROC / "station_map.parquet")
    ev = ev[ev.station.notna()]

    print("3) Fetch (cached days are skipped)")
    rows, t0, skipped = [], time.time(), 0
    for n, r in enumerate(ev.itertuples(), 1):
        start = r.event_utc - timedelta(hours=WINDOW_H)
        days = pd.date_range(start.normalize(), r.event_utc.normalize(), freq="D")
        try:
            obs = pd.concat([parse(fetch_day(r.station, d.tz_localize(None))) for d in days], ignore_index=True)
        except RuntimeError as e:
            print(f"   skipped {r.ev_id}: {e} (rerun later to fill it in)")
            skipped += 1
            continue
        if not obs.empty:
            w = obs[(obs.valid_utc <= r.event_utc) & (obs.valid_utc >= start)].copy()
            w["ev_id"], w["aircraft_key"], w["station"] = r.ev_id, r.aircraft_key, r.station
            w["minutes_before"] = (r.event_utc - w.valid_utc).dt.total_seconds() / 60
            rows.append(w)
        if n % 50 == 0:
            rate = n / (time.time() - t0)
            print(f"   {n:,}/{len(ev):,} events  ({rate:.1f}/s, ~{(len(ev) - n) / rate / 60:.0f} min left)")

    if skipped:
        print(f"   {skipped:,} events skipped after repeated errors: run the script again to fetch them")
    wx = pd.concat(rows, ignore_index=True)
    wx.to_parquet(PROC / "wx_window.parquet", index=False)

    got = wx.groupby(["ev_id", "aircraft_key"]).minutes_before.min()
    within = (got <= 60).sum()
    print(f"\nSaved wx_window.parquet: {len(wx):,} obs for {len(got):,} events")
    print(f"   events with a METAR within 60 min before: {within:,} / {len(ev):,} ({within / len(ev):.0%})")
    assert (wx.minutes_before >= 0).all(), "leakage: obs after event"


if __name__ == "__main__":
    main()