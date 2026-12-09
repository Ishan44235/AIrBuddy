"""Paths and defaults. Everything else imports from here."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "model"
ARTIFACTS = MODEL_DIR / "artifacts"
OURAIRPORTS = ROOT / "data" / "raw" / "ourairports"
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
STATIC = Path(__file__).resolve().parent / "static"

if str(MODEL_DIR) not in sys.path:          # reuse prepare_tensors / risknet / torch_config
    sys.path.insert(0, str(MODEL_DIR))

AWC = "https://aviationweather.gov/api/data"
EPQS = "https://epqs.nationalmap.gov/v1/json"
USER_AGENT = "PreFlightCopilot/0.2 (Penn State Nittany AI student project)"

ROUTE_STEP_NM = 5.0          # route sample spacing (grows on long routes)
MAX_POINTS = 60              # cap on route points, keeps terrain + scoring fast
MAX_ETE_MIN = 180            # longest en route time supported (3 h)
STATION_RADIUS_NM = 25.0     # weather stations considered "along the route"
CORRIDOR_NM = 3.0            # terrain checked this far either side of the course
WX_CACHE_S = 300             # live weather cache (5 min)
SLICE_H = 1.0                # TAF window: ETA +/- 1 h

DEFAULT_MINS = {             # student profile (CFI should confirm)
    "day":   {"ceiling_ft": 2000, "vis_sm": 5, "xwind_kt": 12, "gust_spread_kt": 10, "terrain_gap_ft": 1000},
    "night": {"ceiling_ft": 3000, "vis_sm": 6, "xwind_kt": 10, "gust_spread_kt": 8,  "terrain_gap_ft": 2000},
    "margin": {"ceiling_ft": 500, "vis_sm": 1, "wind_kt": 3, "terrain_ft": 250},
}
