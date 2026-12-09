"""Spherical-earth helpers in nautical miles and degrees true."""
import math

R_NM = 3440.065


def dist_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def destination(lat, lon, brg_deg, d_nm):
    d = d_nm / R_NM
    b, p1, l1 = math.radians(brg_deg), math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), (math.degrees(l2) + 540) % 360 - 180


def interpolate(lat1, lon1, lat2, lon2, f):
    """Point a fraction f along the great circle."""
    d = dist_nm(lat1, lon1, lat2, lon2)
    return destination(lat1, lon1, bearing(lat1, lon1, lat2, lon2), d * f) if d > 0 else (lat1, lon1)


def cross_track_nm(lat, lon, lat1, lon1, lat2, lon2):
    """Distance from a point to the segment 1->2 (clamped to the ends)."""
    d13 = dist_nm(lat1, lon1, lat, lon) / R_NM
    t13, t12 = math.radians(bearing(lat1, lon1, lat, lon)), math.radians(bearing(lat1, lon1, lat2, lon2))
    xt = math.asin(max(-1, min(1, math.sin(d13) * math.sin(t13 - t12))))
    at = math.acos(max(-1, min(1, math.cos(d13) / max(math.cos(xt), 1e-12))))
    d12 = dist_nm(lat1, lon1, lat2, lon2) / R_NM
    if math.cos(t13 - t12) < 0:
        return dist_nm(lat, lon, lat1, lon1)
    if at > d12:
        return dist_nm(lat, lon, lat2, lon2)
    return abs(xt) * R_NM


def angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)
