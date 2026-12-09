"""Rules engine: pure functions, no network. Code decides the verdict.

Every check: {"id","label","value","limit","status","src","say"}
status in OK | CAUTION | EXCEEDED | INFO
"""
import math

ORDER = {"EXCEEDED": 0, "CAUTION": 1, "INFO": 2, "OK": 3}


def _fmt(v, unit=""):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    if isinstance(v, (int, float)):
        return f"{v:,.0f}{unit}" if abs(v) >= 10 or float(v).is_integer() else f"{v:g}{unit}"
    return str(v)


def threshold(cid, label, value, limit, margin, higher_safe, src, unit="", say=None):
    if value is None:
        return {"id": cid, "label": label, "value": "none", "limit": _fmt(limit, unit), "status": "OK",
                "src": src, "say": None}
    bad = value < limit if higher_safe else value > limit
    near = (value < limit + margin) if higher_safe else (value > limit - margin)
    st = "EXCEEDED" if bad else "CAUTION" if near else "OK"
    return {"id": cid, "label": label, "value": _fmt(value, unit), "limit": ("≥ " if higher_safe else "≤ ") + _fmt(limit, unit),
            "status": st, "src": src, "say": say if st != "OK" else None}


def airport_checks(tag, apt, wx, night, mins, xw):
    m = mins["night" if night else "day"]
    mg = mins["margin"]
    col = "night" if night else "day"
    ceil = wx["ceil_ft"]
    out = [
        threshold(f"{tag}_ceiling", f"{apt.icao} ceiling ({col})", ceil, m["ceiling_ft"], mg["ceiling_ft"], True,
                  wx["src"], " ft", say=f"{apt.icao} ceiling {_fmt(ceil)} ft is below your {col} minimum of {m['ceiling_ft']:,} ft"),
        threshold(f"{tag}_vis", f"{apt.icao} visibility ({col})", wx["vis_sm"], m["vis_sm"], mg["vis_sm"], True,
                  wx["src"], " SM", say=f"{apt.icao} visibility {_fmt(wx['vis_sm'])} SM is below your {col} minimum of {m['vis_sm']} SM"),
    ]
    if xw is None:
        out.append({"id": f"{tag}_xwind", "label": f"{apt.icao} crosswind", "value": "—", "limit": "—",
                    "status": "INFO", "src": "No runway data for this airport", "say": None})
    else:
        rwy, x = xw
        out.append(threshold(f"{tag}_xwind", f"{apt.icao} crosswind RWY {rwy}", round(x), m["xwind_kt"], mg["wind_kt"],
                             False, wx["src"], " kt", say=f"{round(x)} kt crosswind on RWY {rwy} at {apt.icao}"))
    gs = (wx["wgst"] - wx["wspd"]) if wx["wgst"] else 0.0
    out.append(threshold(f"{tag}_gust", f"{apt.icao} gust spread", gs, m["gust_spread_kt"], mg["wind_kt"], False,
                         wx["src"], " kt", say=f"Gusts {round(gs)} kt above the steady wind at {apt.icao}"))
    if wx["ts"]:
        out.append({"id": f"{tag}_ts", "label": f"{apt.icao} thunderstorms", "value": "TS", "limit": "none",
                    "status": "EXCEEDED", "src": wx["src"], "say": f"Thunderstorms forecast at {apt.icao}"})
    return out


def trend_check(tag, st):
    ms = st["metars"]
    if len(ms) < 2:
        return None
    a, b = ms[0], ms[-1]
    hrs = max((b["time"] - a["time"]).total_seconds() / 3600, 0.5)
    ca = a["ceil_ft"] if a["ceil_ft"] is not None else 12000
    cb = b["ceil_ft"] if b["ceil_ft"] is not None else 12000
    slope = (cb - ca) / hrs
    worse = slope <= -500
    return {"id": f"{tag}_trend", "label": f"{st['id']} ceiling trend", "value": f"{slope:+,.0f} ft/h",
            "limit": "> −500 ft/h", "status": "CAUTION" if worse else "OK",
            "src": f"{a['raw']}  →  {b['raw']}",
            "say": f"{st['id']} is {b['cat']} now but the ceiling dropped {abs(cb - ca):,.0f} ft in {hrs:.0f} h" if worse else None}


def verdict(checks):
    sts = {c["status"] for c in checks}
    return "NO-GO" if "EXCEEDED" in sts else "CAUTION" if "CAUTION" in sts else "GO"


def reasons(checks, n=3):
    bad = sorted([c for c in checks if c["status"] in ("EXCEEDED", "CAUTION") and c.get("say")],
                 key=lambda c: ORDER[c["status"]])
    return [c["say"] for c in bad[:n]]
