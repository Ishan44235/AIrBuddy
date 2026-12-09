"""Print what the NTSB tables really contain, so labels.yaml matches reality.

Run from the project root:   python pipeline/inspect_ntsb.py
Writes the same text to data/processed/ntsb_inspect.txt -- paste that back.
"""
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NTSB = ROOT / "data" / "processed" / "ntsb"
OUT = ROOT / "data" / "processed" / "ntsb_inspect.txt"
lines = []


def say(s=""):
    print(s); lines.append(str(s))


def load(name):
    p = NTSB / f"{name}.parquet"
    if not p.exists():
        say(f"!! missing {p.name}"); return None
    return pd.read_parquet(p)


def top(df, col, n=12):
    if df is None or col not in df:
        say(f"   {col}: (column not found)"); return
    vc = df[col].astype("string").str.strip().value_counts(dropna=False).head(n)
    say(f"   {col}: " + " | ".join(f"{k} ({v})" for k, v in vc.items()))


tables = {t: load(t) for t in ["events", "aircraft", "engines", "findings", "events_sequence",
                               "ct_seqevt", "flight_crew", "flight_time", "dt_flight_crew",
                               "narratives"]}

say("=== columns ===")
for t, df in tables.items():
    if df is not None:
        say(f"{t} ({len(df):,}): {', '.join(df.columns)}")

say("\n=== cohort filter values ===")
ev, ac, en = tables["events"], tables["aircraft"], tables["engines"]
for c in ["ev_country", "ev_year", "wx_cond_basic", "light_cond", "ev_tmzn"]:
    top(ev, c)
for c in ["far_part", "acft_category", "type_fly", "report_status", "phase_flt_spec"]:
    top(ac, c)
top(en, "eng_type")

say("\n=== event sequence meanings (weather-looking) ===")
ct = tables["ct_seqevt"]
if ct is not None:
    code_col, mean_col = ct.columns[0], ct.columns[1]
    wx = ct[ct[mean_col].str.contains(r"IMC|weather|wind|turbul|icing|thunder|fog|visib|ceiling|cloud",
                                      case=False, na=False)]
    for _, r in wx.iterrows():
        say(f"   {r[code_col]}: {r[mean_col]}")

say("\n=== finding descriptions: top 40 overall ===")
fi = tables["findings"]
if fi is not None and "finding_description" in fi:
    vc = fi["finding_description"].str.replace(r"\s*-\s*[CF]$", "", regex=True).value_counts().head(40)
    for k, v in vc.items():
        say(f"   ({v:>5}) {k}")
    say("\n=== finding descriptions mentioning weather ===")
    w = fi[fi["finding_description"].str.contains(r"weather|wind|ceiling|visib|cloud|icing|turbul|thunder|IMC",
                                                  case=False, na=False)]
    for k, v in w["finding_description"].value_counts().head(30).items():
        say(f"   ({v:>5}) {k}")
    top(fi, "cause_factor")

say("\n=== pilot tables ===")
fc, ft, dfc = tables["flight_crew"], tables["flight_time"], tables["dt_flight_crew"]
top(fc, "crew_category")
for c in ["flight_type", "flight_craft"]:
    top(ft, c, 20)
if dfc is not None:
    for c in dfc.columns:
        if dfc[c].nunique() < 60:
            top(dfc, c, 25)

OUT.write_text("\n".join(lines), encoding="utf-8")
say(f"\nSaved {OUT}")
