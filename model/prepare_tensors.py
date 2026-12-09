"""Step A: train_v1.parquet -> normalised tensors per split + norms.npz.

Same idea as your LidarFileParse.py -> x_data*.npy / norms.npz: all
normalisation lives in ONE file and is saved, so training and the live API
can never drift apart.

Run:  python prepare_tensors.py
"""
import numpy as np
import pandas as pd
import torch

from torch_config import (DATA, NORMS_PATH, ART, TIME_COL, LABEL_COL, INPUTS, PILOT_COLS,
                          LOG_COLS, MONO, SPLITS)


def load_frame(path=DATA) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["year"] = pd.to_datetime(df[TIME_COL], utc=True).dt.year
    df["y"] = (df[LABEL_COL] == "case").astype(np.float32)
    return add_missing_flags(df)


NO_CEILING_FT = 12000.0      # METAR with no BKN/OVC/VV layer = no ceiling, NOT unknown


def add_missing_flags(df: pd.DataFrame) -> pd.DataFrame:
    """Called by load_frame (training, XGBoost) AND by infer.py (live), so the
    meaning of a missing value is identical everywhere."""
    df = df.copy()
    if "ceiling_ft" in df:
        df["ceiling_ft"] = pd.to_numeric(df["ceiling_ft"], errors="coerce").fillna(NO_CEILING_FT)
    for c in PILOT_COLS:
        if c not in df:
            df[c] = np.nan
        df[c + "_missing"] = df[c].isna().astype(np.float32)
    return df


def transform_raw(df: pd.DataFrame) -> np.ndarray:
    """Log-scale heavy tails, then flip signs so every MONO feature is
    'bigger = riskier'. NaNs stay NaN here; apply_norms fills them."""
    X = df[INPUTS].astype(np.float64).to_numpy(copy=True)
    for c in LOG_COLS:
        j = INPUTS.index(c)
        X[:, j] = np.log1p(np.clip(X[:, j], 0, None))
    for c, s in MONO.items():
        X[:, INPUTS.index(c)] *= s
    return X


def fit_norms(X_train: np.ndarray):
    med = np.nanmedian(X_train, axis=0)
    med = np.where(np.isnan(med), 0.0, med)          # all-NaN column -> 0
    Xf = np.where(np.isnan(X_train), med, X_train)
    mean, std = Xf.mean(0), Xf.std(0)
    std = np.where(std < 1e-6, 1.0, std)
    return med, mean, std


def apply_norms(X, med, mean, std) -> np.ndarray:
    X = np.where(np.isnan(X), med, X)
    return ((X - mean) / std).astype(np.float32)


def raw_aux(df: pd.DataFrame) -> np.ndarray:
    """Unnormalised ceiling and visibility, used by the IMC loss term."""
    ceil = df["ceiling_ft"].fillna(12000.0).to_numpy(np.float32)
    vis = df["vis_sm"].fillna(10.0).to_numpy(np.float32)
    return np.stack([ceil, vis], axis=1)


def main():
    df = load_frame()
    parts = {k: df[df.year.between(lo, hi)] for k, (lo, hi) in SPLITS.items()}

    X_train = transform_raw(parts["train"])
    med, mean, std = fit_norms(X_train)                # TRAIN ONLY: no leakage

    np.savez(NORMS_PATH, inputs=np.array(INPUTS), med=med, mean=mean, std=std,
             mono_idx=np.array([INPUTS.index(c) for c in MONO]),
             mono_sign=np.array(list(MONO.values())))
    print(f"Saved {NORMS_PATH}")

    for name, part in parts.items():
        x = apply_norms(transform_raw(part), med, mean, std)
        out = {"x": torch.from_numpy(x),
               "y": torch.from_numpy(part["y"].to_numpy(np.float32).copy()),
               "aux": torch.from_numpy(raw_aux(part))}
        torch.save(out, ART / f"{name}.pt")
        pos = int(part["y"].sum())
        print(f"{name:>5}: {len(part):6d} rows | cases {pos:5d} | controls {len(part) - pos:5d}"
              f" | years {SPLITS[name][0]}-{SPLITS[name][1]}")


if __name__ == "__main__":
    main()