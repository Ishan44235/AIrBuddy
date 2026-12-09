"""Step 3: pick the cohort, label case/control, attach pilot hours, convert to UTC.

Run from the project root:   python pipeline/label.py
Needs labels.yaml in the SAME folder as this file.
Reads:  data/processed/ntsb/*.parquet
Writes: data/processed/cohort_labeled.parquet   (input to Step 4)
        data/processed/hand_check.csv           (50 rows to read by hand)
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
NTSB = ROOT / "data" / "processed" / "ntsb"
OUT = ROOT / "data" / "processed"
CFG = yaml.safe_load((Path(__file__).parent / "labels.yaml").read_text())

# Main zone per state. Split-zone states (FL panhandle, west TX, KY/TN, ...)
# get their majority zone: a 1-hour error on a few % of rows.
STATE_TZ = {
    "AL": "America/Chicago", "AK": "America/Anchorage", "AZ": "America/Phoenix", "AR": "America/Chicago",
    "CA": "America/Los_Angeles", "CO": "America/Denver", "CT": "America/New_York", "DE": "America/New_York",
    "DC": "America/New_York", "FL": "America/New_York", "GA": "America/New_York", "HI": "Pacific/Honolulu",
    "ID": "America/Boise", "IL": "America/Chicago", "IN": "America/Indiana/Indianapolis", "IA": "America/Chicago",
    "KS": "America/Chicago", "KY": "America/New_York", "LA": "America/Chicago", "ME": "America/New_York",
    "MD": "America/New_York", "MA": "America/New_York", "MI": "America/Detroit", "MN": "America/Chicago",
    "MS": "America/Chicago", "MO": "America/Chicago", "MT": "America/Denver", "NE": "America/Chicago",
    "NV": "America/Los_Angeles", "NH": "America/New_York", "NJ": "America/New_York", "NM": "America/Denver",
    "NY": "America/New_York", "NC": "America/New_York", "ND": "America/Chicago", "OH": "America/New_York",
    "OK": "America/Chicago", "OR": "America/Los_Angeles", "PA": "America/New_York", "RI": "America/New_York",
    "SC": "America/New_York", "SD": "America/Chicago", "TN": "America/Chicago", "TX": "America/Chicago",
    "UT": "America/Denver", "VT": "America/New_York", "VA": "America/New_York", "WA": "America/Los_Angeles",
    "WV": "America/New_York", "WI": "America/Chicago", "WY": "America/Denver", "PR": "America/Puerto_Rico",
    "GU": "Pacific/Guam", "VI": "America/St_Thomas",
}
CERT_RANK = {"STU": 0, "SPRT": 1, "REC": 1, "PRI": 2, "COMM": 3, "ATP": 4}


def load(name):
    return pd.read_parquet(NTSB / f"{name}.parquet")


def s(df, col):
    if col in df:
        return df[col].astype("string").str.strip()
    return pd.Series(pd.NA, index=df.index, dtype="string")


def keep(df, col, allowed, name):
    if col not in df:
        print(f"   ! {name}: column '{col}' not found, filter SKIPPED")
        return df
    out = df[s(df, col).str.upper().isin([a.upper() for a in allowed])]
    print(f"   {name:<14} {len(df):>7,} -> {len(out):>7,}")
    return out


def rx(patterns):
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I) if patterns else None


def hits(series: pd.Series, pattern) -> pd.Series:
    if pattern is None:
        return pd.Series(False, index=series.index)
    return series.fillna("").map(lambda t: bool(pattern.search(t)))


# ------------------------------------------------------------------ 1. cohort
def cohort():
    print("1) Cohort")
    ev, ac, en = load("events"), load("aircraft"), load("engines")
    c = CFG["cohort"]
    ev["year"] = pd.to_numeric(s(ev, "ev_year"), errors="coerce")
    n0 = len(ev); ev = ev[ev.year.between(*c["years"])]
    print(f"   {'years':<14} {n0:>7,} -> {len(ev):>7,}")
    ev = keep(ev, "ev_type", c["ev_type"], "accidents")
    ev = keep(ev, "ev_country", c["ev_country"], "USA")

    ac = ac.drop(columns=[x for x in ["ntsb_no", "lchg_date", "lchg_userid"] if x in ac])
    df = ev.merge(ac, on="ev_id", how="inner")
    for col in ["far_part", "acft_category", "type_fly"]:
        df = keep(df, col, c[col], col)

    pist = en[s(en, "eng_type").str.upper().isin(c["eng_type"])][["ev_id", "aircraft_key"]].drop_duplicates()
    n0 = len(df); df = df.merge(pist, on=["ev_id", "aircraft_key"])
    print(f"   {'piston':<14} {n0:>7,} -> {len(df):>7,}")
    return df


# ------------------------------------------------------------------ 2. labels
def label(df):
    print("2) Labels")
    fi, seq = load("findings"), load("events_sequence")
    case, ctrl = CFG["case"], CFG["control"]
    key = ["ev_id", "aircraft_key"]

    fi["desc"] = s(fi, "finding_description")
    # Newer records leave cause_factor blank and append " - C" / " - F" to the text instead.
    cf_col = s(fi, "cause_factor").str.upper().replace("", pd.NA)
    cf_txt = fi["desc"].str.extract(r"-\s*([CF])\s*$", expand=False).str.upper()
    fi["cf"] = cf_col.fillna(cf_txt)
    fi["desc"] = fi["desc"].str.replace(r"\s*-\s*[CF]\s*$", "", regex=True)
    yr = pd.to_numeric(fi["ev_id"].str[:4], errors="coerce")
    tab = (fi.assign(year=yr, has_cf=fi.cf.isin(["C", "F"]), from_text=cf_col.isna() & cf_txt.notna())
             .groupby("year")[["has_cf", "from_text"]].mean())
    print("   share of findings with a cause/factor flag, by year (from_text = read from the description):")
    print("   " + tab.loc[2008:2025].round(2).T.to_string().replace("\n", "\n   "))
    # Event-level: does this accident have ANY cause/factor flags? If not (some
    # newer records), a finding counts on its own; otherwise the flag is required.
    key2 = ["ev_id", "aircraft_key"]
    fi["ev_has_cf"] = fi.groupby(key2)["cf"].transform(lambda x: x.isin(["C", "F"]).any())
    no_cf = ~fi["ev_has_cf"].astype(bool)
    not_case = hits(fi.desc, rx(case["not_case_patterns"]))
    fi["case_hit"] = hits(fi.desc, rx(case["finding_patterns"])) & ~not_case \
        & (fi.cf.isin(case["finding_cause_factors"]).fillna(False) | no_cf)
    fi["ctrl_hit"] = hits(fi.desc, rx(ctrl["finding_patterns"])) \
        & (fi.cf.isin(ctrl["finding_cause_factors"]).fillna(False) | no_cf)
    fi["ctrl_excl"] = hits(fi.desc, rx(ctrl["exclude_patterns"])) | \
        (hits(fi.desc, rx(ctrl.get("exclude_pilot_cause"))) & (fi.cf.eq("C").fillna(False) | no_cf))
    print(f"   accidents with no C/F flags at all (finding counts on its own): "
          f"{fi.loc[no_cf, key2].drop_duplicates().shape[0]:,}")

    seq["occ"] = s(seq, "occurrence_description")
    seq["case_hit"] = hits(seq.occ, rx(case["occurrence_patterns"]))

    nar = load("narratives")
    ncol = "narr_cause" if "narr_cause" in nar else "narr_accp"
    nar = nar[key + [ncol]].rename(columns={ncol: "narr"})
    nar["narr"] = s(nar, "narr")
    nar["nar_wx"] = hits(nar.narr, rx(case.get("narrative_patterns")))
    nar["nar_bad"] = hits(nar.narr, rx(ctrl.get("narrative_exclude")))
    nar = nar.groupby(key)[["nar_wx", "nar_bad"]].any()

    f = fi.groupby(key)[["case_hit", "ctrl_hit", "ctrl_excl"]].any()
    q = seq.groupby(key)["case_hit"].any().rename("seq_case")
    d = (seq[s(seq, "defining_ev").isin(["1", "True", "TRUE", "-1", "Y"])]
         .groupby(key)["occ"].first().rename("defining_event"))
    df = (df.merge(f, on=key, how="left").merge(q, on=key, how="left")
            .merge(d, on=key, how="left").merge(nar, on=key, how="left"))
    for c in ["case_hit", "ctrl_hit", "ctrl_excl", "seq_case", "nar_wx", "nar_bad"]:
        df[c] = df[c].astype("boolean").fillna(False)

    for c in ["case_hit", "ctrl_hit", "ctrl_excl", "seq_case", "nar_wx", "nar_bad"]:
        df[c] = df[c].astype(bool)
    if case.get("narrative_required"):
        weak = df.case_hit & ~df.nar_wx & ~df.seq_case
        print(f"   findings-based cases dropped (no weather in probable cause): {weak.sum():,}")
        df["case_hit"] = df.case_hit & df.nar_wx
    nb = df.ctrl_hit & df.nar_bad
    print(f"   controls dropped (pilot handling in probable cause): {nb.sum():,}")
    df["ctrl_excl"] = df.ctrl_excl | df.nar_bad
    bad_def = hits(df["defining_event"].astype("string"), rx(ctrl.get("exclude_defining_events")))
    both = df.case_hit & df.ctrl_hit & ~df.seq_case if CFG.get("drop_if_both") else pd.Series(False, index=df.index)
    is_case = (df.case_hit | df.seq_case) & ~both
    is_ctrl = df.ctrl_hit & ~df.ctrl_excl & ~bad_def & ~(df.case_hit | df.seq_case)
    print(f"   dropped as mixed weather+mechanical: {both.sum():,} | pilot-error controls removed: "
          f"{(df.ctrl_hit & (df.ctrl_excl | bad_def) & ~(df.case_hit | df.seq_case)).sum():,}")
    df["label"] = np.where(is_case, "case", np.where(is_ctrl, "control", None))
    print(f"   case {is_case.sum():,} (from findings {df.case_hit.sum():,}, from sequence {df.seq_case.sum():,})"
          f" | control {is_ctrl.sum():,} | unlabeled {(~is_case & ~is_ctrl).sum():,}")
    return df[df.label.notna()].drop(columns=["case_hit", "ctrl_hit", "ctrl_excl", "seq_case", "nar_wx", "nar_bad"])


# ------------------------------------------------------------------ 3. pilot
def pilot(df):
    print("3) Pilot")
    key = ["ev_id", "aircraft_key"]
    fc = load("flight_crew")
    fc["role"] = s(fc, "crew_category").str.upper()
    roles = CFG["pilot_roles"]
    fc = fc[fc.role.isin(roles)].assign(pri=lambda x: x.role.map({r: i for i, r in enumerate(roles)}))
    who = fc.sort_values("pri").groupby(key).first().reset_index()[key + ["crew_no", "role"]]
    print("   pilot role used: " + " | ".join(f"{k} {v:,}" for k, v in who.role.value_counts().items()))

    ft = load("flight_time").merge(who[key + ["crew_no"]], on=key + ["crew_no"])
    ft["h"] = pd.to_numeric(s(ft, "flight_hours"), errors="coerce")
    ft["ty"], ft["cr"] = s(ft, "flight_type").str.upper(), s(ft, "flight_craft").str.upper()

    def pick(ty, cr, name):
        return ft[(ft.ty == ty) & (ft.cr == cr)].groupby(key).h.max().rename(name)

    hours = pd.concat([pick("TOTL", "ALL", "pilot_total_h"), pick("L90D", "ALL", "pilot_90d_h"),
                       pick("TOTL", "MAKE", "pilot_make_h"), pick("TOTL", "NGHT", "pilot_night_h")], axis=1)

    d = load("dt_flight_crew").merge(who[key + ["crew_no"]], on=key + ["crew_no"])
    d["col"], d["code"] = s(d, "col_name").str.lower(), s(d, "code").str.upper()
    cert = d[d.col.str.startswith("crew_cert_code", na=False)]
    cert_level = cert.assign(r=cert.code.map(CERT_RANK)).groupby(key).r.max().rename("cert_level")
    is_cfi = cert[cert.code == "CFI"].groupby(key).size().gt(0).astype(float).rename("cfi")
    inst = d[d.col.str.startswith("crew_rat_instrum", na=False) & ~d.code.isin(["NONE", ""])]
    instr = inst.groupby(key).size().gt(0).astype(float).rename("instr_rated")

    df = df.merge(who[key + ["role"]].rename(columns={"role": "pilot_role"}), on=key, how="left")
    df = df.merge(pd.concat([hours, cert_level, is_cfi, instr], axis=1).reset_index(), on=key, how="left")
    df["instr_rated"] = df["instr_rated"].fillna(0.0); df["cfi"] = df["cfi"].fillna(0.0)
    for c in ["pilot_total_h", "pilot_90d_h", "pilot_make_h", "cert_level"]:
        print(f"   {c:<14} filled {df[c].notna().mean():6.1%}")
    print(f"   instr_rated    {df.instr_rated.mean():6.1%} of pilots")
    return df


# ------------------------------------------------------------------ 4. time + place
def metar_minutes(m: pd.Series) -> pd.Series:
    t = m.str.extract(r"\b\d{2}(\d{2})(\d{2})Z\b")
    return pd.to_numeric(t[0], errors="coerce") * 60 + pd.to_numeric(t[1], errors="coerce")


def circ(a, b):          # minutes apart on a 24 h clock
    d = (a - b) % 1440
    return np.minimum(d, 1440 - d)


def to_utc(df):
    print("4) UTC time")
    date = pd.to_datetime(s(df, "ev_date"), errors="coerce").dt.normalize()
    hhmm = pd.to_numeric(s(df, "ev_time"), errors="coerce")
    minutes = (hhmm // 100) * 60 + hhmm % 100
    naive = date + pd.to_timedelta(minutes, unit="m")

    # local-time reading: localise per state with DST
    tz = s(df, "ev_state").str.upper().map(STATE_TZ)
    local_utc = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns, UTC]")
    for zone, idx in df.groupby(tz).groups.items():
        local_utc.loc[idx] = (naive.loc[idx].dt.tz_localize(zone, ambiguous="NaT", nonexistent="shift_forward")
                              .dt.tz_convert("UTC"))
    utc_utc = naive.dt.tz_localize("UTC")

    mode = CFG.get("ev_time_is", "auto")
    mm = metar_minutes(s(df, "metar"))
    ok = mm.notna() & minutes.notna() & local_utc.notna()
    m_utc = (circ(utc_utc[ok].dt.hour * 60 + utc_utc[ok].dt.minute, mm[ok]) <= 90).mean()
    m_loc = (circ(local_utc[ok].dt.hour * 60 + local_utc[ok].dt.minute, mm[ok]) <= 90).mean()
    print(f"   check vs events.metar Z time ({ok.sum():,} rows): ev_time as UTC matches {m_utc:.0%},"
          f" as local matches {m_loc:.0%}")
    if mode == "auto":
        mode = "local" if m_loc > m_utc else "utc"
    print(f"   using ev_time as {mode.upper()}")

    df["event_utc"] = local_utc if mode == "local" else utc_utc
    bad = df.event_utc.isna()
    print(f"   dropped {bad.sum():,} rows with no usable date/time/state")
    df = df[~bad].copy()

    df["lat"] = pd.to_numeric(s(df, "dec_latitude"), errors="coerce")
    df["lon"] = pd.to_numeric(s(df, "dec_longitude"), errors="coerce")
    print(f"   decimal lat/lon present: {df.lat.notna().mean():.1%}")
    return df


def main():
    df = to_utc(pilot(label(cohort())))
    cols = ["ev_id", "aircraft_key", "ntsb_no", "label", "event_utc", "year", "ev_state", "lat", "lon",
            "ev_nr_apt_id", "apt_dist", "apt_elev", "dprt_apt_id", "dprt_time", "dest_apt_id",
            "wx_obs_fac_id", "wx_cond_basic", "light_cond", "metar", "defining_event",
            "acft_make", "acft_model", "pilot_role", "pilot_total_h", "pilot_90d_h", "pilot_make_h",
            "pilot_night_h", "cert_level", "cfi", "instr_rated"]
    out = df[[c for c in cols if c in df.columns]]
    out.to_parquet(OUT / "cohort_labeled.parquet", index=False)
    vc = out.label.value_counts()
    by_year = out.assign(y=pd.to_datetime(out.event_utc).dt.year).groupby(["y", "label"]).size().unstack(fill_value=0)
    print("\n   labeled per year:\n   " + by_year.T.to_string().replace("\n", "\n   "))
    print(f"\nSaved cohort_labeled.parquet: {len(out):,} rows "
          f"({vc.get('case', 0):,} case / {vc.get('control', 0):,} control)")
    print("   IMC per NTSB (cross-check only): case "
          f"{(out[out.label == 'case'].wx_cond_basic == 'IMC').mean():.1%}"
          f" vs control {(out[out.label == 'control'].wx_cond_basic == 'IMC').mean():.1%}")

    nar = load("narratives")
    text = "narr_cause" if "narr_cause" in nar else "narr_accp"
    recent = out[pd.to_datetime(out.event_utc).dt.year >= 2021]          # the test years
    smp = pd.concat([recent[recent.label == l].sample(min(25, (recent.label == l).sum()), random_state=3)
                     for l in ["case", "control"]])
    smp = smp.merge(nar[["ev_id", "aircraft_key", text]], on=["ev_id", "aircraft_key"], how="left")
    smp["correct_Y_N"] = ""
    smp[["ev_id", "label", "defining_event", "wx_cond_basic", text, "correct_Y_N"]] \
        .to_csv(OUT / "hand_check.csv", index=False)
    print("Saved hand_check.csv (2021+ only, the test years): send it back for grading")


if __name__ == "__main__":
    main()