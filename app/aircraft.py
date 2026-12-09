"""Built-in aircraft with typical POH numbers. Pilots should check their own POH.

tas_kt         cruise true airspeed (about 65-75 % power, mid altitudes)
climb_kias     climb speed (Vy or the POH cruise-climb speed)
climb_fpm      climb rate at sea level, max gross; it falls off with altitude
ceiling_ft     service ceiling
descent_fpm    planned descent rate
descent_kt     true airspeed in the descent
max_xwind_kt   maximum demonstrated crosswind (POH section 4/5)
"""

AIRCRAFT = {
    "C150":  {"name": "Cessna 150",                 "tas_kt": 95,  "climb_kias": 70,  "climb_fpm": 670,  "ceiling_ft": 12650, "descent_fpm": 500, "descent_kt": 100, "max_xwind_kt": 13},
    "C152":  {"name": "Cessna 152",                 "tas_kt": 100, "climb_kias": 67,  "climb_fpm": 715,  "ceiling_ft": 14700, "descent_fpm": 500, "descent_kt": 105, "max_xwind_kt": 12},
    "C172N": {"name": "Cessna 172N Skyhawk",        "tas_kt": 112, "climb_kias": 73,  "climb_fpm": 770,  "ceiling_ft": 14200, "descent_fpm": 500, "descent_kt": 115, "max_xwind_kt": 15},
    "C172P": {"name": "Cessna 172P Skyhawk",        "tas_kt": 112, "climb_kias": 76,  "climb_fpm": 700,  "ceiling_ft": 13000, "descent_fpm": 500, "descent_kt": 115, "max_xwind_kt": 15},
    "C172S": {"name": "Cessna 172S Skyhawk SP",     "tas_kt": 120, "climb_kias": 74,  "climb_fpm": 730,  "ceiling_ft": 14000, "descent_fpm": 500, "descent_kt": 120, "max_xwind_kt": 15},
    "C182T": {"name": "Cessna 182T Skylane",        "tas_kt": 140, "climb_kias": 80,  "climb_fpm": 924,  "ceiling_ft": 18100, "descent_fpm": 500, "descent_kt": 145, "max_xwind_kt": 15},
    "P28A":  {"name": "Piper PA-28-161 Warrior",    "tas_kt": 115, "climb_kias": 79,  "climb_fpm": 644,  "ceiling_ft": 11000, "descent_fpm": 500, "descent_kt": 115, "max_xwind_kt": 17},
    "P28A1": {"name": "Piper PA-28-181 Archer",     "tas_kt": 122, "climb_kias": 76,  "climb_fpm": 667,  "ceiling_ft": 13240, "descent_fpm": 500, "descent_kt": 125, "max_xwind_kt": 17},
    "P28R":  {"name": "Piper PA-28R-201 Arrow",     "tas_kt": 137, "climb_kias": 90,  "climb_fpm": 831,  "ceiling_ft": 16200, "descent_fpm": 500, "descent_kt": 140, "max_xwind_kt": 17},
    "DV20":  {"name": "Diamond DA20-C1 Eclipse",    "tas_kt": 120, "climb_kias": 70,  "climb_fpm": 1000, "ceiling_ft": 13120, "descent_fpm": 500, "descent_kt": 120, "max_xwind_kt": 20},
    "DA40":  {"name": "Diamond DA40",               "tas_kt": 135, "climb_kias": 73,  "climb_fpm": 1070, "ceiling_ft": 16400, "descent_fpm": 500, "descent_kt": 135, "max_xwind_kt": 20},
    "SR20":  {"name": "Cirrus SR20",                "tas_kt": 150, "climb_kias": 100, "climb_fpm": 900,  "ceiling_ft": 17500, "descent_fpm": 500, "descent_kt": 155, "max_xwind_kt": 20},
    "SR22":  {"name": "Cirrus SR22",                "tas_kt": 175, "climb_kias": 105, "climb_fpm": 1270, "ceiling_ft": 17500, "descent_fpm": 500, "descent_kt": 180, "max_xwind_kt": 21},
    "M20J":  {"name": "Mooney M20J 201",            "tas_kt": 155, "climb_kias": 95,  "climb_fpm": 1030, "ceiling_ft": 17200, "descent_fpm": 500, "descent_kt": 160, "max_xwind_kt": 15},
    "BE36":  {"name": "Beechcraft A36 Bonanza",     "tas_kt": 168, "climb_kias": 105, "climb_fpm": 1030, "ceiling_ft": 18500, "descent_fpm": 500, "descent_kt": 170, "max_xwind_kt": 17},
}
DEFAULT = "C172S"
FIELDS = ["tas_kt", "climb_kias", "climb_fpm", "ceiling_ft", "descent_fpm", "descent_kt", "max_xwind_kt"]


def resolve(sent: dict | None, tas_fallback=None) -> dict:
    """Plan's aircraft (model + any edited numbers) -> complete spec."""
    sent = sent or {}
    model = sent.get("model") if sent.get("model") in AIRCRAFT else DEFAULT
    ac = {"model": model, **AIRCRAFT[model]}
    for k in FIELDS:
        v = sent.get(k)
        if isinstance(v, (int, float)) and v > 0:
            ac[k] = float(v)
    if not sent and tas_fallback:
        ac["tas_kt"] = float(tas_fallback)
    return ac
