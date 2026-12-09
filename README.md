# PreFlight Copilot — CUDA training for the risk model

Train on the GPU, serve on the CPU. These files replace **Step 6** of the build
guide (LightGBM) with a PyTorch network set up the same way as your ControlNet
script, plus an XGBoost-on-CUDA baseline it has to beat.

| Your ControlNet script | Here |
| --- | --- |
| constants + `norms.npz` at top | `model/torch_config.py`, `model/prepare_tensors.py` |
| `ControlNet`: constraints in the architecture (bounded deltas) | `model/risknet.py`: monotonicity in the architecture |
| `PhysicsConstraints` + warmup ramp | `model/constraints.py` (IMC floor term) |
| `check_geometry()` before training | `model/check_data.py` |
| training loop, best checkpoint, final test | `model/train_torch.py` |
| — | `model/train_xgb_cuda.py` (GPU tree baseline) |
| — | `model/infer.py` (CPU scoring for the API) |
| — | `scripts/check_cuda.py` (GPU smoke test) |

---

## Step 0 — Get CUDA working (goal: `check_cuda.py` prints your GPU)

```bash
nvidia-smi                                  # driver OK? note the "CUDA Version" it supports
python3.12 -m venv .venv && source .venv/bin/activate
pip install torch                           # Linux PyPI wheels ship with CUDA
# If torch.cuda.is_available() is False, reinstall from the index URL that the
# selector on pytorch.org gives for your driver, e.g.:
#   pip install torch --index-url https://download.pytorch.org/whl/cu<VERSION>
pip install xgboost scikit-learn pandas pyarrow joblib
python scripts/check_cuda.py
```

**Change if needed:** nothing in code. If you train on Penn State's cluster
(Roar), load their CUDA module and request a GPU node first. Windows: install
the CUDA wheel from pytorch.org, not plain `pip install torch`.

---

## Step A — Build tensors and norms (goal: 4 split files + `norms.npz`)

```bash
cd model
python prepare_tensors.py
```

What it does: log-scales heavy-tailed columns, **flips signs** on the monotone
features so that inside the net "bigger = riskier", fills NaN with the train
median, normalises with train-only mean/std, and splits **by year**:

| Split | Years | Used for |
| --- | --- | --- |
| train | 2008–2015 | fitting |
| val | 2016–2017 | early stopping, best checkpoint |
| calib | 2018–2020 | isotonic calibration, control percentiles |
| test | 2021–2025 | final number, touched once |

**Change in `torch_config.py`:**
- `TIME_COL`, `LABEL_COL` → your column names in `train_v1.parquet`.
- `FEATURES` → must be identical to `pipeline/features.py`.
- `MONO` → add or remove monotone features; the sign is in **raw** units
  (`-1` = higher is safer, e.g. ceiling).
- `SPLITS` → if a split has < 50 cases, widen its years.

---

## Step B — Check the data before training (goal: no flags printed)

```bash
python check_data.py
```

Read it like your `check_geometry` output:
- `TOO FEW CASES` → widen that split.
- NaN `CHECK` on a weather column → fix the Step 4 join, not the model.
- `NOT MONOTONE` on ceiling / vis / crosswind case rates → a unit or sign is
  wrong (e.g. visibility in meters, ceiling in hundreds of feet).
- `leakage` > 0 → weather after the event got into the window.

---

## Step C — Train RiskNet on CUDA (goal: beats XGBoost on test PR-AUC)

```bash
python train_torch.py
```

What is different from your script, and why:
- **Monotone by construction.** `logit = bias(z) + gate(z) · mono(m)`, with
  `mono` built from non-negative weights and increasing activations, and
  `gate ≥ 0`. A lower ceiling or more crosswind can never lower the score.
  The script prints `Monotonicity worst drop` at the end: it must be `0`.
- **IMC floor term** (warmed in over 10 epochs like your `phys_scale`): rows in
  IMC must score at least as high as a typical control row in the batch.
- **BCE with `pos_weight`** for the case/control imbalance.
- **Mixed precision**: bf16 on RTX 30xx/40xx/A100+, fp16 + GradScaler on older cards.
- **Checkpoint by val PR-AUC**, early stop after `PATIENCE` epochs, LR halves on plateau.
- After training: isotonic calibration on `calib`, control-score percentiles
  for the LOW / ELEVATED / HIGH bands, and a typical-control baseline row.

**Tune in `torch_config.py`:** `BATCH_SIZE`, `LEARNING_RATE`, `DROPOUT`,
`W_IMC_FLOOR` (0.1–0.5), `PATIENCE`. Watch `imc_floor` in the log: it should
fall toward 0; if it stays high, raise `W_IMC_FLOOR`.

**Honest note on speed:** NTSB gives tens of thousands of rows, not millions.
A 25k-parameter net trains in seconds even on CPU. The GPU pays off when you
run sweeps (seeds, learning rates, feature sets). For data this small, the
fastest setup is to put the whole split on the GPU once and skip the DataLoader:

```python
X, Y, A = (t.to(device) for t in train_ds.tensors)
for epoch in ...:
    perm = torch.randperm(len(X), device=device)
    for i in range(0, len(X), BATCH_SIZE):
        b = perm[i:i + BATCH_SIZE]; xb, yb, ab = X[b], Y[b], A[b]
        ...
```

---

## Step D — GPU tree baseline (goal: a number RiskNet must beat)

```bash
python train_xgb_cuda.py
```

`device="cuda"` is the only switch. Same monotone constraints, raw features,
NaN handled natively. LightGBM needs a custom build for GPU, which is why this
uses XGBoost. **Keep whichever wins on test PR-AUC** and report the other as
the baseline in the write-up.

---

## Step E — Serve on CPU (goal: `RiskScorer().score(features)` in the API)

```python
# api/main.py
from model.infer import RiskScorer
SCORER = RiskScorer()                         # once at startup, CPU
risk = SCORER.score(feats)                    # {'band','percentile','relative','top_drivers'}
```

Render has no GPU and does not need one: about 4 ms per briefing on CPU. Top
drivers use **occlusion** (reset one feature to the typical control value and
measure the drop). It's exact for this model and needs no SHAP install.

**Change:** `PILOT_WORDS` in `torch_config.py` controls the driver wording on
screen. Features not in that dict are never shown as drivers.

---

## Run order

```bash
python scripts/check_cuda.py
cd model
python prepare_tensors.py
python check_data.py
python train_xgb_cuda.py
python train_torch.py
```

Files written to `model/artifacts/`: `norms.npz`, `{train,val,calib,test}.pt`,
`risknet_v1.pth`, `risknet_v1_isotonic.joblib`, `xgb_v1.json`.
