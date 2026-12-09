"""Step F: blend XGBoost + RiskNet into one score, choose the weight honestly.

Run (after train_xgb_cuda.py and train_torch.py):   python ensemble.py

    z_blend = w * logit(p_xgb) + (1 - w) * logit(p_risknet)

  * w is picked on VAL (2016-17) by PR-AUC, from 0.00 to 1.00.
    w = 1.0 means "XGBoost alone is best" -- the blend falls back to it.
  * Isotonic calibration + control percentiles are fitted on CALIB (2018-20).
  * TEST (2021-25) is only reported: XGB alone vs RiskNet alone vs blend.
  * Both models are monotone and w >= 0, so the blend is monotone too.

Writes: artifacts/ensemble_v1.joblib  (weight, calibrator, control percentiles,
        typical-control baseline row for the "top 3 reasons")
"""
import joblib
import numpy as np
import pandas as pd
import torch
import xgboost as xgb
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import roc_auc_score, average_precision_score, brier_score_loss

from torch_config import ART, FEATURES, INPUTS, SPLITS, SAVE_PATH, NORMS_PATH
from prepare_tensors import load_frame, transform_raw, apply_norms
from risknet import RiskNet

ENS_PATH = ART / "ensemble_v1.joblib"
EPS = 1e-6


def logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


def sigmoid(z):
    return 1 / (1 + np.exp(-z))


def load_models(device="cpu"):
    ck = torch.load(SAVE_PATH, map_location=device)
    net = RiskNet(len(INPUTS), ck["mono_idx"], dropout=ck["dropout"]).to(device).eval()
    net.load_state_dict(ck["model_state_dict"])
    n = np.load(NORMS_PATH)
    booster = xgb.XGBClassifier(); booster.load_model(ART / "xgb_v1.json")
    booster.set_params(device="cpu")
    return net, (n["med"], n["mean"], n["std"]), booster


@torch.no_grad()
def raw_scores(df, net, norms, booster):
    """Uncalibrated probabilities from both models for the rows of df."""
    x = torch.tensor(apply_norms(transform_raw(df), *norms))
    p_net = torch.sigmoid(net(x)).numpy()
    p_xgb = booster.predict_proba(df[FEATURES].astype(np.float32))[:, 1]
    return p_xgb, p_net


def metrics(p, y):
    return roc_auc_score(y, p), average_precision_score(y, p)


def main():
    df = load_frame()
    part = {k: df[df.year.between(lo, hi)] for k, (lo, hi) in SPLITS.items()}
    net, norms, booster = load_models()
    s = {k: raw_scores(v, net, norms, booster) for k, v in part.items()}
    y = {k: v["y"].to_numpy() for k, v in part.items()}

    # 1) weight on VAL
    grid = np.round(np.arange(0, 1.0001, 0.05), 2)
    val = [(w, average_precision_score(y["val"], w * logit(s["val"][0]) + (1 - w) * logit(s["val"][1])))
           for w in grid]
    w_best, pr_best = max(val, key=lambda t: (round(t[1], 4), t[0]))   # ties -> more XGB
    print("val PR-AUC by weight on XGBoost:")
    print("   " + "  ".join(f"{w:.2f}:{p:.3f}" for w, p in val[::2]))
    print(f"   chosen w = {w_best:.2f} (val PR-AUC {pr_best:.4f})")

    blend = lambda k: w_best * logit(s[k][0]) + (1 - w_best) * logit(s[k][1])

    # 2) calibrate on CALIB
    iso = IsotonicRegression(out_of_bounds="clip", y_min=1e-4, y_max=1 - 1e-4)
    iso.fit(sigmoid(blend("calib")), y["calib"])
    p_cal = iso.predict(sigmoid(blend("calib")))
    ctrl_pcts = np.percentile(p_cal[y["calib"] < 0.5], np.arange(101))
    cal_ctrl = part["calib"][y["calib"] < 0.5]
    baseline = {f: float(cal_ctrl[f].median()) for f in FEATURES}

    # 3) report on TEST
    raw_test = sigmoid(blend("test"))                 # ranking metrics on the raw blend (calibration adds ties)
    p_test = iso.predict(raw_test)                   # calibrated: used for Brier and for the app
    rows = [("XGBoost alone", s["test"][0]), ("RiskNet alone", s["test"][1]), (f"Blend (w={w_best:.2f})", raw_test)]
    print(f"\n{'=' * 60}\n  TEST 2021-2025  (base rate {y['test'].mean():.3f})")
    for name, p in rows:
        auc, pr = metrics(p, y["test"])
        print(f"  {name:<18} AUC {auc:.4f}   PR-AUC {pr:.4f}")
    print(f"  Blend Brier (calibrated): {brier_score_loss(y['test'], p_test):.4f}")

    # monotonicity spot check on the blend: worse ceiling never lowers the score
    t = part["test"].head(300).copy(); worse = t.copy(); worse["ceiling_ft"] = worse["ceiling_ft"] * 0.5
    a, b = raw_scores(t, net, norms, booster), raw_scores(worse, net, norms, booster)
    za = w_best * logit(a[0]) + (1 - w_best) * logit(a[1]); zb = w_best * logit(b[0]) + (1 - w_best) * logit(b[1])
    print(f"  Monotonicity (halve ceiling): worst score drop {max(0, (za - zb).max()):.2e}  (must be 0)")
    print("=" * 60)

    joblib.dump({"w": float(w_best), "iso": iso, "ctrl_pcts": ctrl_pcts, "baseline": baseline}, ENS_PATH)
    print(f"Saved {ENS_PATH.name}")


if __name__ == "__main__":
    main()
