"""Risk scoring with whatever trained models exist in model/artifacts/.

Preference order:
  1. ensemble_v1.joblib   (XGBoost + RiskNet blend from model/ensemble.py)
  2. RiskNet alone        (risknet_v1.pth + risknet_v1_isotonic.joblib)
  3. none                 -> the app still gives the rules verdict, no risk band

score_many(rows) scores a batch of feature dicts and returns, for each row,
band / percentile / relative / top 3 reasons (occlusion against a typical
control row, so reasons mean "this input pushed the score up most").
"""
import joblib
import numpy as np
import pandas as pd

from .config import ARTIFACTS

EPS = 1e-6


def _logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


class Scorer:
    def __init__(self):
        self.kind, self.err = None, None
        try:
            import torch
            from torch_config import INPUTS, FEATURES, PILOT_WORDS
            from prepare_tensors import add_missing_flags, transform_raw, apply_norms
            from risknet import RiskNet
            self.torch, self.FEATURES, self.WORDS = torch, FEATURES, PILOT_WORDS
            self._prep = (add_missing_flags, transform_raw, apply_norms)
            ck = torch.load(ARTIFACTS / "risknet_v1.pth", map_location="cpu")
            self.net = RiskNet(len(INPUTS), ck["mono_idx"], dropout=ck["dropout"]).eval()
            self.net.load_state_dict(ck["model_state_dict"])
            n = np.load(ARTIFACTS / "norms.npz")
            self.norms = (n["med"], n["mean"], n["std"])
            self.xgb, self.w = None, 0.0
            ens = ARTIFACTS / "ensemble_v1.joblib"
            if ens.exists() and (ARTIFACTS / "xgb_v1.json").exists():
                import xgboost as xgb
                e = joblib.load(ens)
                self.w, self.iso, self.ctrl_pcts, self.baseline = e["w"], e["iso"], e["ctrl_pcts"], e["baseline"]
                self.xgb = xgb.XGBClassifier(); self.xgb.load_model(ARTIFACTS / "xgb_v1.json")
                self.xgb.set_params(device="cpu")
                self.kind = f"blend (XGBoost weight {self.w:.2f})"
            else:
                c = joblib.load(ARTIFACTS / "risknet_v1_isotonic.joblib")
                self.iso, self.ctrl_pcts = c["iso"], c["ctrl_pcts"]
                self.baseline = None
                self.kind = "RiskNet"
        except Exception as ex:          # no trained model yet: rules-only mode
            self.err = f"{type(ex).__name__}: {ex}"

    @property
    def ready(self):
        return self.kind is not None

    def _p_raw(self, df):
        add_flags, transform, apply = self._prep
        d = add_flags(df)
        with self.torch.no_grad():
            p_net = self.torch.sigmoid(self.net(self.torch.tensor(apply(transform(d), *self.norms)))).numpy()
        if self.xgb is None:
            return p_net
        p_x = self.xgb.predict_proba(d[self.FEATURES].astype(np.float32))[:, 1]
        z = self.w * _logit(p_x) + (1 - self.w) * _logit(p_net)
        return 1 / (1 + np.exp(-z))

    def _baseline_row(self, rows_df):
        if self.baseline is not None:
            return pd.Series(self.baseline)
        return rows_df[self.FEATURES].median()          # fallback

    def score_many(self, rows):
        if not self.ready or not rows:
            return [None] * len(rows)
        df = pd.DataFrame(rows)[self.FEATURES].astype(float)
        raw = self._p_raw(df)
        p = self.iso.predict(raw)
        base = self._baseline_row(df)
        med_ctrl = float(self.ctrl_pcts[50])
        odds = lambda q: q / max(1 - q, EPS)
        out = []
        for i in range(len(df)):
            row = df.iloc[[i]]
            occ = pd.concat([row] * len(self.FEATURES), ignore_index=True)
            for j, f in enumerate(self.FEATURES):
                occ.at[j, f] = base[f]
            drop = _logit(np.array([raw[i]])) - _logit(self._p_raw(occ))     # raw score: calibration is a step fn
            drop[row.iloc[0].isna().to_numpy()] = -np.inf                    # a missing input can't be a reason
            order = np.argsort(-drop)
            reasons = [self.WORDS[self.FEATURES[k]] for k in order
                       if drop[k] > 0.05 and self.FEATURES[k] in self.WORDS][:3]
            pct = int(min(100, np.searchsorted(self.ctrl_pcts, p[i])))
            out.append({"p": float(p[i]), "percentile": pct,
                        "band": "LOW" if pct < 50 else "ELEVATED" if pct <= 90 else "HIGH",
                        "relative": round(odds(p[i]) / max(odds(med_ctrl), EPS), 1), "reasons": reasons})
        return out


SCORER = None


def get():
    global SCORER
    if SCORER is None:
        SCORER = Scorer()
    return SCORER
