"""Step 0: prove the GPU works before touching the data.

Run:  python scripts/check_cuda.py
"""
import time
import torch

print("torch", torch.__version__, "| built for CUDA", torch.version.cuda)
print("CUDA available:", torch.cuda.is_available())
if not torch.cuda.is_available():
    raise SystemExit("No GPU visible. Check `nvidia-smi`, then reinstall torch from the "
                     "CUDA index URL that matches your driver (see README).")

d = torch.device("cuda")
p = torch.cuda.get_device_properties(0)
print(f"GPU: {p.name} | {p.total_memory / 1e9:.1f} GB | compute {p.major}.{p.minor}")
print("bf16 supported:", torch.cuda.is_bf16_supported())

a = torch.randn(4096, 4096, device=d); b = torch.randn(4096, 4096, device=d)
torch.cuda.synchronize(); t = time.perf_counter()
for _ in range(20):
    a @ b
torch.cuda.synchronize()
dt = (time.perf_counter() - t) / 20
print(f"4096x4096 matmul: {dt * 1e3:.1f} ms  (~{2 * 4096 ** 3 / dt / 1e12:.1f} TFLOP/s)")

try:
    import xgboost as xgb, numpy as np
    xgb.XGBClassifier(device="cuda", n_estimators=5).fit(np.random.rand(1000, 5), np.random.randint(0, 2, 1000))
    print("XGBoost CUDA: OK", xgb.__version__)
except Exception as e:
    print("XGBoost CUDA: not available ->", e)
