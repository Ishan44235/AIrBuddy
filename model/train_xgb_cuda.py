"""Step D (baseline it must beat): gradient-boosted trees on CUDA.

The build guide uses LightGBM, but LightGBM's GPU support needs a custom
build. XGBoost runs on CUDA from a plain pip install and supports the same
monotone constraints, so it is the drop-in GPU tree model.

Uses RAW features (trees need no normalisation and handle NaN natively).

Run:  python train_xgb_cuda.py
"""
import numpy as np
import xgboost as xgb
from sklearn.metrics import roc_auc_score, average_precision_score

from torch_config import FEATURES, MONO, SPLITS, ART
from prepare_tensors import load_frame

df = load_frame()
part = {k: df[df.year.between(lo, hi)] for k, (lo, hi) in SPLITS.items()}
X = {k: v[FEATURES].astype(np.float32) for k, v in part.items()}
y = {k: v["y"].to_numpy() for k, v in part.items()}

mono = tuple(MONO.get(f, 0) for f in FEATURES)       # raw-unit signs: ceiling -1, xwind +1
spw = (len(y["train"]) - y["train"].sum()) / y["train"].sum()

clf = xgb.XGBClassifier(
    device="cuda", tree_method="hist",               # <-- the CUDA switch
    n_estimators=4000, learning_rate=0.03, max_depth=5, min_child_weight=5,
    subsample=0.8, colsample_bytree=0.8, reg_lambda=1.0,
    monotone_constraints=mono, scale_pos_weight=spw,
    eval_metric="aucpr", early_stopping_rounds=150,
)
clf.fit(X["train"], y["train"], eval_set=[(X["val"], y["val"])], verbose=200)

clf.set_params(device="cpu")                 # test data is on CPU; predict there, no warning
p = clf.predict_proba(X["test"])[:, 1]
print(f"XGB test AUC {roc_auc_score(y['test'], p):.4f} | "
      f"PR-AUC {average_precision_score(y['test'], p):.4f} | best iter {clf.best_iteration}")
clf.save_model(ART / "xgb_v1.json")
