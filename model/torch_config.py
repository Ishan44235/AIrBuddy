"""Single source of truth for the risk-network training.

Every other file imports from here, the same way your ControlNet script keeps
POS_IDX / VEL_IDX / norms in one place. Change a feature here and the prep,
training, checks and inference all follow.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "processed" / "train_v1.parquet"   # output of Step 5
ART = ROOT / "model" / "artifacts"
ART.mkdir(parents=True, exist_ok=True)

NORMS_PATH = ART / "norms.npz"            # like VariableStorage/norms.npz
SAVE_PATH = ART / "risknet_v1.pth"        # like TrainedModels/C++Test.pth
ISO_PATH = ART / "risknet_v1_isotonic.joblib"

# Column names in train_v1.parquet. CHANGE if yours differ.
TIME_COL = "event_utc"
LABEL_COL = "label"            # "case" / "control"

# Same list as pipeline/features.py FEATURES. Keep them identical.
FEATURES = [
    "ceiling_ft", "vis_sm", "flight_cat", "ceil_trend_3h", "vis_trend_3h", "spread_c",
    "wind_kt", "gust_kt", "gust_spread", "xwind_kt", "tailwind_kt",
    "ts", "fg", "br", "sn", "fzra", "icing_band",
    "density_alt", "field_elev", "night", "min_to_sunset", "month",
    "pilot_total_h", "pilot_90d_h", "pilot_make_h", "instr_rated", "cert_level",
    "phase_arr",
]

# Pilot hours are optional in the app -> may be NaN. Each gets a 0/1 flag.
PILOT_COLS = ["pilot_total_h", "pilot_90d_h", "pilot_make_h"]
INPUTS = FEATURES + [c + "_missing" for c in PILOT_COLS]

# Heavy-tailed, non-negative columns: log1p before normalising.
LOG_COLS = ["ceiling_ft", "vis_sm", "pilot_total_h", "pilot_90d_h", "pilot_make_h"]

# Monotone features and their direction in RAW units:
#   -1 = higher value is SAFER (ceiling, visibility)
#   +1 = higher value is RISKIER (crosswind, gusts, hazards)
# prepare_tensors.py multiplies by the sign, so inside the network every one
# of these is "bigger = riskier", and RiskNet enforces that structurally.
MONO = {
    "ceiling_ft": -1, "vis_sm": -1,
    "xwind_kt": +1, "gust_kt": +1, "gust_spread": +1,
    "ts": +1, "fzra": +1, "icing_band": +1,
}

# Time-based splits (inclusive years). NO random shuffle across time.
SPLITS = {
    "train": (2008, 2015),
    "val":   (2016, 2017),   # early stopping / checkpoint choice
    "calib": (2018, 2020),   # isotonic calibration only
    "test":  (2021, 2025),   # touched once, at the end
}

# Training
MAX_EPOCHS = 200
BATCH_SIZE = 512
LEARNING_RATE = 1e-3
WEIGHT_DECAY = 1e-4
GRAD_CLIP = 1.0
DROPOUT = 0.15
PATIENCE = 25                 # epochs without val PR-AUC gain before stopping
RANDOM_SEED = 42

# Domain-knowledge loss (like your PhysicsConstraints)
IMC_CEIL_FT = 1000.0          # IMC: ceiling < 1,000 ft ...
IMC_VIS_SM = 3.0              # ... or visibility < 3 SM
W_IMC_FLOOR = 0.20
IMC_MARGIN = 0.0              # logits; raise to push IMC rows further above
PHYS_WARMUP_EPOCHS = 10

# Pilot-facing names for the top-3 drivers
PILOT_WORDS = {
    "ceiling_ft": "Low ceiling", "vis_sm": "Low visibility",
    "ceil_trend_3h": "Ceiling falling fast", "vis_trend_3h": "Visibility dropping",
    "spread_c": "Temp/dew point close (fog risk)", "gust_kt": "Strong gusts",
    "gust_spread": "Gusty wind", "xwind_kt": "Crosswind", "tailwind_kt": "Tailwind",
    "ts": "Thunderstorms", "fg": "Fog", "br": "Mist", "sn": "Snow",
    "fzra": "Freezing rain", "icing_band": "Icing temperatures",
    "density_alt": "High density altitude", "night": "Night", "min_to_sunset": "Close to sunset",
    "pilot_total_h": "Low total hours", "pilot_90d_h": "Low recent hours",
    "pilot_make_h": "Little time in type", "instr_rated": "No instrument rating",
}
