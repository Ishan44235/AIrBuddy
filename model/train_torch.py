"""Step C: train RiskNet on CUDA.

Mirrors your ControlNet script: device print, DataLoaders with pin_memory,
grad clipping, physics-style loss with warmup, best-checkpoint dict, then a
final honest test. Differences that matter for THIS data:

  * TIME split, not random_split (accidents from 2023 must not train a model
    tested on 2023 -- era effects leak).
  * BCE with pos_weight for class imbalance.
  * Mixed precision (bf16 on Ampere+, fp16 + GradScaler on older cards).
  * Checkpoint chosen by val PR-AUC, early stop after PATIENCE epochs.
  * Isotonic calibration fitted on the CALIB split after training.

Run:  python prepare_tensors.py && python check_data.py && python train_torch.py
"""
import random
import subprocess

import joblib
import numpy as np
import torch
import torch.nn as nn
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import roc_auc_score, average_precision_score, brier_score_loss
from torch.utils.data import TensorDataset, DataLoader

from torch_config import (ART, NORMS_PATH, SAVE_PATH, ISO_PATH, INPUTS, MAX_EPOCHS, BATCH_SIZE,
                          LEARNING_RATE, WEIGHT_DECAY, GRAD_CLIP, DROPOUT, PATIENCE,
                          RANDOM_SEED, PHYS_WARMUP_EPOCHS)
from risknet import RiskNet, monotonicity_violations
from constraints import RiskConstraints

# ---------------------------------------------------------------- device
torch.manual_seed(RANDOM_SEED); np.random.seed(RANDOM_SEED); random.seed(RANDOM_SEED)
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
print("Using device:", device)
if device.type == "cuda":
    print("GPU:", torch.cuda.get_device_name(0))
    torch.backends.cudnn.benchmark = True
    torch.backends.cuda.matmul.allow_tf32 = True

use_amp = device.type == "cuda"
amp_dtype = torch.bfloat16 if (use_amp and torch.cuda.is_bf16_supported()) else torch.float16
scaler = torch.amp.GradScaler("cuda", enabled=use_amp and amp_dtype == torch.float16)
print(f"AMP: {use_amp} ({amp_dtype if use_amp else 'fp32'})")

# ---------------------------------------------------------------- data
def load_split(name):
    d = torch.load(ART / f"{name}.pt")
    return TensorDataset(d["x"], d["y"], d["aux"])

train_ds, val_ds, calib_ds, test_ds = (load_split(s) for s in ("train", "val", "calib", "test"))
pin = device.type == "cuda"
train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True, pin_memory=pin, drop_last=True)
eval_loader = lambda ds: DataLoader(ds, batch_size=4096, shuffle=False, pin_memory=pin)

n_pos = train_ds.tensors[1].sum().item(); n_neg = len(train_ds) - n_pos
print(f"Train: {len(train_ds)} | Val: {len(val_ds)} | Calib: {len(calib_ds)} | Test: {len(test_ds)}")
print(f"pos_weight = {n_neg / n_pos:.2f}")

norms = np.load(NORMS_PATH, allow_pickle=False)
assert list(norms["inputs"]) == INPUTS, "norms.npz is stale: re-run prepare_tensors.py"
mono_idx = norms["mono_idx"].tolist()

# ---------------------------------------------------------------- model
model = RiskNet(len(INPUTS), mono_idx, dropout=DROPOUT).to(device)
constraints = RiskConstraints().to(device)
bce = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(n_neg / n_pos, device=device))
optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY)
sched = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="max", factor=0.5, patience=8)
print(f"Parameters: {sum(p.numel() for p in model.parameters()):,}")


@torch.no_grad()
def predict(ds):
    model.eval()
    out = []
    for xb, _, _ in eval_loader(ds):
        xb = xb.to(device, non_blocking=True)
        with torch.autocast(device.type, dtype=amp_dtype, enabled=use_amp):
            out.append(torch.sigmoid(model(xb).float()).cpu())
    return torch.cat(out).numpy()


def metrics(p, y):
    return {"auc": roc_auc_score(y, p), "prauc": average_precision_score(y, p),
            "brier": brier_score_loss(y, p)}


# ---------------------------------------------------------------- train
best_prauc, bad_epochs = -1.0, 0
y_val = val_ds.tensors[1].numpy()

for epoch in range(MAX_EPOCHS):
    phys_scale = min(1.0, (epoch + 1) / max(PHYS_WARMUP_EPOCHS, 1))
    model.train()
    loss_sum, n_b, phys_sum = 0.0, 0, {}

    for xb, yb, ab in train_loader:
        xb = xb.to(device, non_blocking=True)
        yb = yb.to(device, non_blocking=True)
        ab = ab.to(device, non_blocking=True)

        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device.type, dtype=amp_dtype, enabled=use_amp):
            logits = model(xb)
        logits = logits.float()                      # losses in fp32
        data_loss = bce(logits, yb)
        phys_loss, parts = constraints(logits, yb, ab, scale=phys_scale)
        loss = data_loss + phys_loss

        scaler.scale(loss).backward()
        scaler.unscale_(optimizer)
        torch.nn.utils.clip_grad_norm_(model.parameters(), GRAD_CLIP)
        scaler.step(optimizer); scaler.update()

        loss_sum += data_loss.item(); n_b += 1
        for k, v in parts.items():
            phys_sum[k] = phys_sum.get(k, 0.0) + v.item()

    m = metrics(predict(val_ds), y_val)
    sched.step(m["prauc"])
    phys_str = " ".join(f"{k}:{v / n_b:.4f}" for k, v in sorted(phys_sum.items()))
    print(f"Epoch [{epoch + 1}/{MAX_EPOCHS}] train BCE {loss_sum / n_b:.4f} | "
          f"val AUC {m['auc']:.4f} PR-AUC {m['prauc']:.4f} Brier {m['brier']:.4f} | "
          f"lam:{phys_scale:.2f} {phys_str} | lr {optimizer.param_groups[0]['lr']:.1e}")

    if m["prauc"] > best_prauc:
        best_prauc, bad_epochs = m["prauc"], 0
        torch.save({"model_state_dict": model.state_dict(), "inputs": INPUTS,
                    "mono_idx": mono_idx, "dropout": DROPOUT, "epoch": epoch + 1,
                    "val": m}, SAVE_PATH)
        print(f"  --> Saved best model (val PR-AUC {best_prauc:.4f})")
    else:
        bad_epochs += 1
        if bad_epochs >= PATIENCE:
            print(f"Early stop: no val PR-AUC gain in {PATIENCE} epochs")
            break

# ---------------------------------------------------------------- calibrate + test
ck = torch.load(SAVE_PATH, map_location=device)
model.load_state_dict(ck["model_state_dict"])

worst = monotonicity_violations(model, test_ds.tensors[0][:2000].to(device))
print(f"\nMonotonicity worst drop: {worst:.2e}   (must be ~0: structural)")

p_cal, y_cal = predict(calib_ds), calib_ds.tensors[1].numpy()
iso = IsotonicRegression(out_of_bounds="clip", y_min=1e-4, y_max=1 - 1e-4).fit(p_cal, y_cal)

# Percentiles of CONTROL scores -> LOW / ELEVATED / HIGH bands in the app
ctrl_scores = iso.predict(p_cal[y_cal < 0.5])
ctrl_pcts = np.percentile(ctrl_scores, np.arange(101))

# Baseline for attributions: median control row, normalised
x_cal = calib_ds.tensors[0].numpy()
baseline = np.median(x_cal[y_cal < 0.5], axis=0).astype(np.float32)

try:
    git = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
except FileNotFoundError:
    git = "n/a"
joblib.dump({"iso": iso, "ctrl_pcts": ctrl_pcts, "baseline": baseline, "git": git}, ISO_PATH)

p_test, y_test = iso.predict(predict(test_ds)), test_ds.tensors[1].numpy()
t = metrics(p_test, y_test)
print(f"\n{'=' * 55}")
print(f"  Best val PR-AUC : {best_prauc:.4f} (epoch {ck['epoch']})")
print(f"  Test AUC        : {t['auc']:.4f}")
print(f"  Test PR-AUC     : {t['prauc']:.4f}   <-- honest estimate (base rate {y_test.mean():.3f})")
print(f"  Test Brier      : {t['brier']:.4f}   (calibrated)")
print(f"  Saved: {SAVE_PATH.name}, {ISO_PATH.name}")
print(f"{'=' * 55}")
