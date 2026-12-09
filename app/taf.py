"""Worst-case conditions at a station inside a time window.

TAF rules: the base forecast and FM groups replace each other in time; BECMG,
TEMPO and PROB groups are worst-case overlays and are kept. If the window is
not covered by the TAF (or there is none), the latest METAR is used and the
result is labeled source='METAR'.
"""
from datetime import timedelta


def latest_metar(st):
    return st["metars"][-1]


def worst(st, t0, t1):
    taf = st.get("taf")
    act = [p for p in (taf or {}).get("periods", []) if p["start"] < t1 and p["end"] > t0] if taf else []
    if not act:
        m = latest_metar(st)
        return {"ceil_ft": m["ceil_ft"], "vis_sm": m["vis_sm"], "wdir": m["wdir"], "wspd": m["wspd"],
                "wgst": m["wgst"], "wx": m["wx"], "ts": "TS" in (m["wx"] or "") or "TS" in m["raw"],
                "source": "METAR", "src": m["raw"]}
    ceils = [p["ceil_ft"] for p in act if p["ceil_ft"] is not None]
    viss = [p["vis_sm"] for p in act if p["vis_sm"] is not None]
    windy = max(act, key=lambda p: (p["wgst"] or p["wspd"] or 0))
    drive = [p for p in act if (ceils and p["ceil_ft"] == min(ceils)) or (viss and p["vis_sm"] == min(viss))
             or p is windy]
    return {"ceil_ft": min(ceils) if ceils else None, "vis_sm": min(viss) if viss else latest_metar(st)["vis_sm"],
            "wdir": windy["wdir"], "wspd": windy["wspd"] or 0.0, "wgst": windy["wgst"],
            "wx": " ".join(sorted({p["wx"] for p in act if p["wx"]})),
            "ts": any("TS" in (p["wx"] or "") for p in act), "source": "TAF",
            "src": f"TAF {st['id']} " + " | ".join(p["text"] for p in drive)}


def at(st, t, half_h=1.0):
    return worst(st, t - timedelta(hours=half_h), t + timedelta(hours=half_h))
