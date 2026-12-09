"""Step B: sanity checks BEFORE training (your check_geometry equivalent).

What to read:
  1. Split sizes and case rate per split. A split with < 50 cases gives
     noisy metrics; widen its years.
  2. NaN rate per input. Anything > 30% outside pilot hours -> fix Step 4/5.
  3. Case rate by ceiling and visibility bin. It MUST rise as ceiling and
     visibility fall. If it does not, a sign or a unit is wrong -- not the model.
  4. Leakage: any feature that ends in a time stamp after the event fails.

Run:  python check_data.py
"""
import numpy as np
import pandas as pd

from torch_config import INPUTS, SPLITS, MONO
from prepare_tensors import load_frame


def main():
    df = load_frame()
    print("=== splits ===")
    for k, (lo, hi) in SPLITS.items():
        p = df[df.year.between(lo, hi)]
        flag = "   <-- TOO FEW CASES" if p.y.sum() < 50 else ""
        print(f"  {k:>5} {lo}-{hi}: {len(p):6d} rows, case rate {p.y.mean():.3f}{flag}")

    print("\n=== NaN rate per input ===")
    for c in INPUTS:
        r = df[c].isna().mean()
        if r > 0:
            flag = "   <-- CHECK" if r > 0.30 and not c.startswith("pilot_") else ""
            print(f"  {c:<18} {r:6.1%}{flag}")

    print("\n=== case rate by bin (must rise toward the risky end) ===")
    bins = {"ceiling_ft": [0, 500, 1000, 3000, 5000, 1e9],
            "vis_sm": [0, 1, 3, 5, 10, 1e9],
            "xwind_kt": [0, 5, 10, 15, 20, 1e9]}
    for c, b in bins.items():
        g = df.groupby(pd.cut(df[c], b, right=False), observed=True).y.agg(["mean", "size"])
        rates = g["mean"].to_numpy()
        ok = np.all(np.diff(rates) <= 0.02) if MONO[c] < 0 else np.all(np.diff(rates) >= -0.02)
        print(f"  {c}: " + "  ".join(f"{i}: {m:.2f} (n={n})" for i, (m, n) in g.iterrows())
              + ("" if ok else "   <-- NOT MONOTONE: check units/sign"))

    if "minutes_before" in df:
        bad = (df["minutes_before"] < 0).sum()
        print(f"\n=== leakage === rows with weather after the event: {bad}"
              + ("   <-- FIX Step 4" if bad else ""))


if __name__ == "__main__":
    main()
