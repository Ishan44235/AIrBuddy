"""Step 5: build train_v1.parquet (replaces the fake data).

Run from the project root:   python pipeline/features.py
Reads:  data/processed/cohort_labeled.parquet, wx_window.parquet,
        data/raw/ourairports/airports.csv + runways.csv
Writes: data/processed/train_v1.parquet   -> then run model/prepare_tensors.py

The weather functions here are the SAME ones the live app must call, so
training and live features can't drift (copy them into engine/ later, don't rewrite).
"""
import math
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from astral import Observer
from astral.sun import sun, elevation

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
OA = ROOT / "data" / "raw" / "ourairports"


# ------------------------------------------------------------------ shared physics
def wind_components(wdir, wkt, rwy_true_hdg):
    a = math.radians(wdir - rwy_true_hdg)
    return abs(wkt * math.sin(a)), -wkt * math.cos(a)            # crosswind, tailwind (+ = tail)


def best_runway(headings, wdir, wkt):
    """Least crosswind among runway ends with no tailwind if possible."""
    if wkt is None or np.isnan(wkt) or wkt == 0:
        return 0.0, 0.0
    if not headings:                                               # no runway data: leave missing
        return np.nan, np.nan
    if wdir is None or np.isnan(wdir):                             # VRB: assume worst
        return float(wkt), 0.0
    comps = [wind_components(wdir, wkt, h) for h in headings]
    return min(comps, key=lambda c: (c[1] > 0, c[0]))


def density_altitude(elev_ft, oat_c, altim):
    if any(v is None or np.isnan(v) for v in (elev_ft, oat_c, altim)):
        return np.nan
    pa = elev_ft + (29.92 - altim) * 1000
    return pa + 118.8 * (oat_c - (15 - 2 * pa / 1000))


def flight_cat(ceil, vis):
    c = 99999 if ceil is None or np.isnan(ceil) else ceil
    v = 99 if vis is None or np.isnan(vis) else vis
    if c < 500 or v < 1: return 0            # LIFR
    if c < 1000 or v < 3: return 1           # IFR
    if c <= 3000 or v <= 5: return 2         # MVFR
    return 3                                 # VFR


def sun_info(lat, lon, t_utc):
    """Night = sun more than 0.833 deg below the horizon (sunset/sunrise
    definition), from the sun's actual elevation, so no UTC-date mix-ups.
    Minutes to sunset use the LOCAL solar date, so western-US evenings
    (sunset after 00Z) are handled."""
    obs = Observer(latitude=lat, longitude=lon)
    night = int(elevation(obs, t_utc) < -0.833)
    local_day = (t_utc + timedelta(hours=lon / 15.0)).date()
    try:
        ss = sun(obs, date=local_day, tzinfo="UTC")["sunset"]
        sr = sun(obs, date=local_day, tzinfo="UTC")["sunrise"]
        if ss < sr:                           # sunset fell on the next UTC day
            ss += timedelta(days=1)
        return night, (ss - t_utc).total_seconds() / 60
    except (ValueError, KeyError):           # polar day/night
        return night, np.nan


# ------------------------------------------------------------------ airports
def runway_table():
    ap = pd.read_csv(OA / "airports.csv", usecols=["ident", "gps_code", "local_code", "iata_code", "elevation_ft"],
                     dtype=str, low_memory=False)
    rw = pd.read_csv(OA / "runways.csv", usecols=["airport_ident", "le_heading_degT", "he_heading_degT", "closed"],
                     dtype=str, low_memory=False)
    rw = rw[rw.closed != "1"]
    hd = {}
    for r in rw.itertuples():
        for h in (r.le_heading_degT, r.he_heading_degT):
            h = pd.to_numeric(h, errors="coerce")
            if not np.isnan(h):
                hd.setdefault(r.airport_ident, []).append(float(h))
    elev, alias = {}, {}
    for r in ap.itertuples():
        e = pd.to_numeric(r.elevation_ft, errors="coerce")
        for code in {r.ident, r.gps_code, r.local_code, r.iata_code}:
            if isinstance(code, str) and code:
                alias.setdefault(code.upper(), r.ident)
        elev[r.ident] = e
    return hd, elev, alias


def resolve(code, alias):
    if code is None or pd.isna(code):
        return None
    c = str(code).strip().upper()
    return alias.get(c) or alias.get("K" + c)


# ------------------------------------------------------------------ main
def main():
    ev = pd.read_parquet(PROC / "cohort_labeled.parquet")
    ev["event_utc"] = pd.to_datetime(ev.event_utc, utc=True)
    wx = pd.read_parquet(PROC / "wx_window.parquet")
    hd, elev, alias = runway_table()
    print(f"{len(ev):,} events, {len(wx):,} obs, {len(hd):,} airports with runways")

    groups = {k: g.sort_values("valid_utc") for k, g in wx.groupby(["ev_id", "aircraft_key"])}
    rows, miss_rwy = [], 0
    for e in ev.itertuples():
        g = groups.get((e.ev_id, e.aircraft_key))
        if g is None or g.empty or g.minutes_before.min() > 60:
            continue                                            # QC: no METAR within 60 min
        now = g.iloc[-1]
        old = g[g.minutes_before >= 150]
        old = old.iloc[-1] if len(old) else g.iloc[0]

        apt = resolve(e.ev_nr_apt_id, alias) or resolve(e.dprt_apt_id, alias)
        heads = hd.get(apt, [])
        miss_rwy += not heads
        gust = now.gust_kt if not np.isnan(now.gust_kt) else now.wind_kt
        xw, tw = best_runway(heads, now.wind_dir, gust)
        field = elev.get(apt, np.nan)
        if np.isnan(field) and not pd.isna(e.apt_elev):
            field = pd.to_numeric(e.apt_elev, errors="coerce")
        night, to_ss = sun_info(e.lat, e.lon, e.event_utc)
        codes = str(now.wx_codes).upper()
        c_now = now.ceiling_ft if not np.isnan(now.ceiling_ft) else 12000.0
        c_old = old.ceiling_ft if not np.isnan(old.ceiling_ft) else 12000.0
        phase = "" if pd.isna(e.defining_event) else str(e.defining_event)

        rows.append({
            "ev_id": e.ev_id, "aircraft_key": e.aircraft_key, "event_utc": e.event_utc, "label": e.label,
            "station": now.station, "minutes_before": now.minutes_before, "metar_raw": now.raw,
            "ceiling_ft": now.ceiling_ft, "vis_sm": min(now.vis_sm, 10) if not np.isnan(now.vis_sm) else np.nan,
            "flight_cat": flight_cat(now.ceiling_ft, now.vis_sm),
            "ceil_trend_3h": c_now - c_old,
            "vis_trend_3h": (now.vis_sm - old.vis_sm) if not (np.isnan(now.vis_sm) or np.isnan(old.vis_sm)) else 0.0,
            "spread_c": now.temp_c - now.dew_c,
            "wind_kt": now.wind_kt, "gust_kt": now.gust_kt if not np.isnan(now.gust_kt) else now.wind_kt,
            "gust_spread": (now.gust_kt - now.wind_kt) if not np.isnan(now.gust_kt) else 0.0,
            "xwind_kt": xw, "tailwind_kt": max(tw, 0.0) if not np.isnan(tw) else np.nan,
            "ts": float("TS" in codes), "fg": float("FG" in codes), "br": float("BR" in codes),
            "sn": float("SN" in codes), "fzra": float("FZ" in codes),
            "icing_band": float(-10 <= now.temp_c <= 2 and (now.temp_c - now.dew_c) <= 3)
                          if not np.isnan(now.temp_c) else 0.0,
            "density_alt": density_altitude(field, now.temp_c, now.altim_inhg), "field_elev": field,
            "night": night, "min_to_sunset": to_ss, "month": e.event_utc.month,
            "pilot_total_h": e.pilot_total_h, "pilot_90d_h": e.pilot_90d_h, "pilot_make_h": e.pilot_make_h,
            "instr_rated": e.instr_rated, "cert_level": e.cert_level,
            "phase_arr": float(any(k in phase.lower() for k in ("landing", "approach"))),
            "wx_cond_basic": e.wx_cond_basic,                   # cross-check only, NOT a feature
            "light_cond": e.light_cond,                         # cross-check only, NOT a feature
        })

    df = pd.DataFrame(rows)
    df.to_parquet(PROC / "train_v1.parquet", index=False)
    print(f"Saved train_v1.parquet: {len(df):,} rows ({(df.label == 'case').sum():,} case / "
          f"{(df.label == 'control').sum():,} control)")
    print(f"   no runway data (crosswind left missing): {miss_rwy:,}")
    lc = df.light_cond.astype("string").str.upper()
    k = lc.isin(["DAYL", "NITE", "NDRK", "NBRT"])
    agree_n = ((df.night == 1) == lc.isin(["NITE", "NDRK", "NBRT"]))[k].mean()
    print(f"   night flag agrees with NTSB light condition on {agree_n:.0%} of rows (expect > 90%)")

    # QC: METAR-derived IMC vs NTSB's own call
    imc = (df.flight_cat <= 1)
    known = df.wx_cond_basic.isin(["IMC", "VMC"])
    agree = ((imc == (df.wx_cond_basic == "IMC")) & known).sum() / max(known.sum(), 1)
    print(f"   METAR IMC agrees with NTSB IMC/VMC on {agree:.0%} of rows (investigate if < 85%)")
    print("   mean by label:\n" + df.groupby("label")[["ceiling_ft", "vis_sm", "gust_kt", "xwind_kt", "night"]]
          .mean().round(1).to_string())


if __name__ == "__main__":
    main()