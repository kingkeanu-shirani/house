"""Task C's liquid rule (standard library): physics round 4 pours from a carton whose pose MuJoCo measures, but MuJoCo
has no liquid, so the outflow and the jet are a rule over the measured rigid-body poses (labelled RULE).

Outflow is Torricelli's, Q = Cd A sqrt(2 g h): h is the liquid's head above the opening, from the carton's tilt and the
volume left in HOUSE's inner box; A is HOUSE's neck (neck_mm); Q is capped by HOUSE's commanded rate and opening rate.
The jet leaves the opening at sqrt(2 g h) along the spout axis plus the carton's own velocity and flies ballistically
(no drag, no break-up); a parcel whose path crosses the jug's mouth disc is delivered, any other is spilt.
"""
import math

G = 9.81
CD = 0.6                # discharge coefficient of a sharp-edged opening: an assumption (sensitivity arms 0.5 and 0.7)


def column(x, s, tilt, height):
    """Height of liquid at box coordinate x (across the tilt) under a surface at s, the box turned tilt rad."""
    return max(0.0, min(height, (s + x * math.sin(tilt)) / math.cos(tilt) + height / 2.0))


def volume_below(s, tilt, length, height, depth, n=400):
    """Volume (m3) of a length x height x depth box turned tilt rad (0 <= tilt < pi/2) below world height s, the
    heights measured from the box's centre."""
    dx = length / n
    return depth * dx * sum(column(-length / 2.0 + (k + 0.5) * dx, s, tilt, height) for k in range(n))


def head_m(volume_m3, tilt_deg, length, height, depth, n=400, steps=60):
    """Head (m) of the liquid above the opening at the box's top edge on the side that goes down: negative when the
    liquid is below it. tilt_deg from upright, 0-89."""
    tilt = math.radians(min(max(tilt_deg, 0.0), 89.0))
    lo, hi = -(length + height), length + height
    for _ in range(steps):                  # bisection on the surface height
        mid = (lo + hi) / 2.0
        if volume_below(mid, tilt, length, height, depth, n) < volume_m3:
            lo = mid
        else:
            hi = mid
    spout = (height / 2.0) * math.cos(tilt) - (length / 2.0) * math.sin(tilt)
    return lo - spout


def head_for(lps, neck_mm, cd=CD):
    """The head (m) at which Torricelli's outflow through the neck is lps."""
    area = math.pi * (neck_mm / 2000.0) ** 2
    return (lps / 1000.0 / (cd * area)) ** 2 / (2.0 * G)


def tilt_for(head, volume_m3, length, height, depth, n=100):
    """The smallest tilt (deg, 0-89) at which the liquid stands `head` above the opening (89 when it never does)."""
    lo, hi = 0.0, 89.0
    if head_m(volume_m3, hi, length, height, depth, n, 40) < head:
        return hi
    for _ in range(20):
        mid = (lo + hi) / 2.0
        if head_m(volume_m3, mid, length, height, depth, n, 40) < head:
            lo = mid
        else:
            hi = mid
    return hi


def outflow_lps(head, neck_mm, cap_lps, cd=CD):
    """Torricelli's outflow (L/s) through a round neck of neck_mm, capped at cap_lps; 0 below the opening."""
    if head <= 0.0:
        return 0.0
    area = math.pi * (neck_mm / 2000.0) ** 2
    return min(cap_lps, 1000.0 * cd * area * math.sqrt(2.0 * G * head))


def jet_landing(p0, v0, z):
    """Where a ballistic parcel from p0 (x, y, z m) at v0 (m/s) crosses height z going down: (x, y), or None when it
    never comes down to z."""
    a, b, c = -G / 2.0, v0[2], p0[2] - z
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    t = (-b - math.sqrt(disc)) / (2.0 * a)
    if t < 0.0:
        return None
    return p0[0] + v0[0] * t, p0[1] + v0[1] * t


def delivered(landing, mouth_xy, mouth_r):
    """True when a landing point is inside the jug's mouth disc."""
    return landing is not None and math.dist(landing, mouth_xy) <= mouth_r
