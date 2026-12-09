"""Step E: CPU inference for the API (Render has no GPU).

Train on CUDA, serve on CPU: the checkpoint loads with map_location="cpu"
and a forward pass of this size takes well under a millisecond.

Usage in api/main.py:
    from model.infer import RiskScorer
    SCORER = RiskScorer()                       # once at startup
    risk = SCORER.score(build_features(...))    # per briefing
"""
import joblib
import numpy as np
import pandas as pd
import torch

from torch_config import SAVE_PATH, ISO_PATH, NORMS_PATH, INPUTS, PILOT_WORDS
from prepare_tensors import add_missing_flags, transform_raw, apply_norms
from risknet import RiskNet


class RiskScorer:
    def __init__(self, device="cpu"):
        self.device = torch.device(device)
        ck = torch.load(SAVE_PATH, map_location=self.device)
        assert ck["inputs"] == INPUTS, "checkpoint inputs differ from torch_config.INPUTS"
        self.model = RiskNet(len(INPUTS), ck["mono_idx"], dropout=ck["dropout"]).to(self.device)
        self.model.load_state_dict(ck["model_state_dict"]); self.model.eval()

        n = np.load(NORMS_PATH)
        self.med, self.mean, self.std = n["med"], n["mean"], n["std"]
        cal = joblib.load(ISO_PATH)
        self.iso, self.ctrl_pcts = cal["iso"], cal["ctrl_pcts"]
        self.baseline = torch.tensor(cal["baseline"], device=self.device)
        self.ctrl_median = float(self.ctrl_pcts[50])

    def score(self, feats: dict) -> dict:
        df = add_missing_flags(pd.DataFrame([feats]))
        x = torch.tensor(apply_norms(transform_raw(df), self.med, self.mean, self.std),
                         device=self.device)
        with torch.no_grad():
            logit = self.model(x)
        p_raw = torch.sigmoid(logit).item()
        p = float(self.iso.predict([p_raw])[0])

        pct = int(np.searchsorted(self.ctrl_pcts, p))      # 0..101
        band = "LOW" if pct < 50 else "ELEVATED" if pct <= 90 else "HIGH"
        odds = lambda q: q / max(1 - q, 1e-6)
        rel = odds(p) / max(odds(self.ctrl_median), 1e-6)

        # Occlusion: reset each feature to the typical control value and see how
        # much the logit drops. Exact for this model (gradients go flat where
        # tanh saturates), and only len(INPUTS) tiny forward passes on CPU.
        with torch.no_grad():
            occ = x.repeat(len(INPUTS), 1)
            idx = torch.arange(len(INPUTS), device=self.device)
            occ[idx, idx] = self.baseline
            attr = (logit - self.model(occ)).cpu().numpy()
        order = np.argsort(-attr)
        drivers = [PILOT_WORDS[INPUTS[i]] for i in order
                   if attr[i] > 0.05 and INPUTS[i] in PILOT_WORDS][:3]

        return {"band": band, "percentile": min(pct, 100), "relative": round(rel, 1),
                "top_drivers": drivers}
