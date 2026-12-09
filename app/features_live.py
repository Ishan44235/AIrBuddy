"""The 28 model inputs for one place and time, built from live/sample weather.

Uses the SAME helper functions as pipeline/features.py (training), so a live
row and a training row are computed identically.
"""
import sys

import numpy as np

from .config import ROOT

for _d in ("scripts", "pipeline"):          # wherever features.py lives
    if (ROOT / _d / "features.py").exists():
        sys.path.insert(0, str(ROOT / _d)); break
from features import best_runway, density_altitude, flight_cat, sun_info  # noqa: E402

NAN = float("nan")


def _f(v):
    return NAN if v is None else float(v)


def build(station, slice_wx, lat, lon, eta, pilot, runway_headings=None, field_elev=None, phase_arr=0):
    """station: wx station dict; slice_wx: taf.worst(...) result at this ETA."""
    now = station["metars"][-1]
    old = next((m for m in station["metars"] if (now["time"] - m["time"]).total_seconds() >= 150 * 60),
               station["metars"][0])
    c_now = slice_wx["ceil_ft"] if slice_wx["ceil_ft"] is not None else 12000.0
    c_old = old["ceil_ft"] if old["ceil_ft"] is not None else 12000.0
    c_met = now["ceil_ft"] if now["ceil_ft"] is not None else 12000.0
    vis = _f(slice_wx["vis_sm"])
    wspd, wgst = slice_wx["wspd"] or 0.0, slice_wx["wgst"]
    gust = wgst if wgst else wspd
    if runway_headings:
        xw, tw = best_runway(runway_headings, _f(slice_wx["wdir"]), gust)
    else:
        xw, tw = NAN, NAN
    elev = field_elev if field_elev is not None else station["elev_ft"]
    night, to_ss = sun_info(lat, lon, eta)
    wx = (slice_wx["wx"] or "").upper()
    temp, dew = _f(now["temp_c"]), _f(now["dew_c"])
    return {
        "ceiling_ft": slice_wx["ceil_ft"], "vis_sm": vis,
        "flight_cat": flight_cat(_f(slice_wx["ceil_ft"]), vis),
        "ceil_trend_3h": c_met - c_old,
        "vis_trend_3h": (_f(now["vis_sm"]) - _f(old["vis_sm"])) if now["vis_sm"] is not None and old["vis_sm"] is not None else 0.0,
        "spread_c": temp - dew,
        "wind_kt": wspd, "gust_kt": gust, "gust_spread": (wgst - wspd) if wgst else 0.0,
        "xwind_kt": xw, "tailwind_kt": max(tw, 0.0) if not np.isnan(tw) else NAN,
        "ts": float(slice_wx["ts"]), "fg": float("FG" in wx), "br": float("BR" in wx),
        "sn": float("SN" in wx), "fzra": float("FZ" in wx),
        "icing_band": float(-10 <= temp <= 2 and (temp - dew) <= 3) if not np.isnan(temp) else 0.0,
        "density_alt": density_altitude(_f(elev), temp, _f(now["altim_inhg"])), "field_elev": _f(elev),
        "night": night, "min_to_sunset": to_ss, "month": eta.month,
        "pilot_total_h": _f(pilot.get("total_h")), "pilot_90d_h": _f(pilot.get("h90")),
        "pilot_make_h": _f(pilot.get("make_h")), "instr_rated": float(bool(pilot.get("instrument"))),
        "cert_level": _f(pilot.get("cert_level", 0)), "phase_arr": float(phase_arr),
    }
