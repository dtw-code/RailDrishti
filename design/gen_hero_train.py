"""The hero wireframe: a 3/4 view of a high-speed train on a receding track.

Drawn, not photographed. The Stitch screen ships this as an 886 KB JPEG,
which is more than four times the whole site's byte budget, so the same
image is built here as geometry and emitted as ~20 KB of SVG paths.

The reference reads as *sleek*, and the thing that makes it read that way is
longitudinal lines, not cross-sections: long unbroken streamlines down a body
that is far longer than it is tall, with rings only often enough to give the
surface its curve. An earlier version had that backwards -- many rings, few
streamlines -- and looked like a caterpillar. Hence `RINGS` is sparse and
`STREAMLINES` is dense.

Camera: a pinhole at the origin looking down +z. The train's centreline sits
at x = XC, to the LEFT of the eye axis, so the body recedes left-to-right
towards the vanishing point at (CX, CY). The eye is above the roof, so the
nose sits low-left and the roofline climbs away -- the reference's geometry.

No colour is written here. Stroke and glow live in design/src.css, keyed on
the class names below, so the drawing follows the theme.

Run:  .venv\\Scripts\\python.exe design\\gen_hero_train.py
"""
from __future__ import annotations

import math
from pathlib import Path

# ---- camera ---------------------------------------------------------------
# The first attempt put the eye about one body-length from the nose. At that
# range the near sections tower over the far ones -- a 8:1 foreshortening --
# and the train collapses into a cone. A long lens far away is what the
# reference actually shows: the tail is roughly half the apparent size of the
# nose, not an eighth, so TAIL_Z / NOSE_Z is kept near 2.5 and the focal
# length is raised to fill the frame.
F = 1965.0           # focal length, px
CX, CY = 1068.0, 100.0  # the vanishing point: off-frame to the right
VB_W, VB_H = 900, 440

# Seen about 25 degrees off its own axis, which is what gives the long
# left-to-right sweep. XC is large because the eye stands well to the side,
# not because the train is far from the track.
XC = -21.5           # the train's centreline, left of the eye axis
EYE_Y = 7.50         # eye height above the rail: above the roof, so we
                     # look slightly down onto it

# ---- the body -------------------------------------------------------------
NOSE_Z = 46.0        # the tip of the nose
NOSE_END = 55.0      # where the taper finishes and the section is full
TAIL_Z = 118.0       # where the last coach leaves the frame

Y_FLOOR = 1.02       # underframe, above rail level
Y_ROOF = 4.46        # roof
HW = 1.62            # half-width of a full section

RINGS = 13           # cross-sections -- sparse on purpose
STREAMLINES = 22     # longitudinal lines -- what makes it look fast
SECT_PTS = 40        # points per cross-section


def project(x: float, y: float, z: float) -> tuple[float, float]:
    z = max(z, 0.4)
    return (CX + F * x / z, CY - F * (y - EYE_Y) / z)


def fmt(pts) -> str:
    return "M" + "L".join(f"{x:.0f},{y:.0f}" for x, y in pts)


# ---------------------------------------------------------------------------
# the cross-section
# ---------------------------------------------------------------------------

def taper(z: float) -> tuple[float, float, float]:
    """Half-width, roof height and floor height at `z`.

    The nose narrows and drops at once, and it loses height faster than
    width -- that is what makes a nose look drawn out rather than chopped.
    """
    if z >= NOSE_END:
        return HW, Y_ROOF, Y_FLOOR
    s = (z - NOSE_Z) / (NOSE_END - NOSE_Z)
    s = max(0.0, min(1.0, s))
    w = math.sin(s * math.pi / 2) ** 0.62
    h = math.sin(s * math.pi / 2) ** 1.45
    hw = HW * (0.10 + 0.90 * w)
    roof = Y_FLOOR + 0.52 + (Y_ROOF - Y_FLOOR - 0.52) * h
    floor = Y_FLOOR - 0.62 * (1.0 - s) ** 1.45
    return hw, roof, floor


def section_point(t: float, z: float) -> tuple[float, float, float]:
    """A point at angle `t` (0..2pi) on the section at `z`.

    A superellipse: flat-ish sides and roof, rounded corners -- a railway
    carriage, not a tube.
    """
    hw, roof, floor = taper(z)
    ymid = (roof + floor) / 2.0
    hh = (roof - floor) / 2.0
    c, s = math.cos(t), math.sin(t)
    n = 2.0 / 3.6
    x = XC + hw * math.copysign(abs(c) ** n, c)
    y = ymid + hh * math.copysign(abs(s) ** n, s)
    return x, y, z


def on_skin(t: float, z: float) -> tuple[float, float]:
    return project(*section_point(t, z))


def near_side(t: float) -> bool:
    """Is this angle on the half of the body the camera can see?

    The camera sits to the right of the centreline, so +x faces us. Far-side
    lines are kept but drawn faint, which is what gives the wireframe depth.
    """
    return math.cos(t) > -0.15


out: list[str] = []


def path(cls: str, pts, opacity: float | None = None, extra: str = "") -> None:
    o = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    out.append(f'<path class="{cls}" d="{fmt(pts)}"{o}{extra}/>')


# ---------------------------------------------------------------------------
# the track
# ---------------------------------------------------------------------------
out.append('<g class="tw-track">')
GAUGE = 0.82
for side in (-1, 1):
    rail = [project(XC + side * GAUGE, 0.0, z)
            for z in [NOSE_Z - 3.0 + i * 2.2 for i in range(36)]]
    out.append(f'<path d="{fmt(rail)}" opacity="0.55"/>')

z = NOSE_Z - 7.0
while z < TAIL_Z:
    a = project(XC - GAUGE * 1.26, 0.0, z)
    b = project(XC + GAUGE * 1.26, 0.0, z)
    # Sleepers thin out with distance, as they appear to in the reference.
    o = max(0.07, 0.40 * (1.0 - (z - NOSE_Z) / (TAIL_Z - NOSE_Z)) ** 0.85)
    out.append(f'<path d="{fmt([a, b])}" opacity="{o:.2f}"/>')
    z += 2.1 + 0.075 * (z - NOSE_Z)
out.append("</g>")

# ---------------------------------------------------------------------------
# the body: streamlines first, so the rings sit on top of them
# ---------------------------------------------------------------------------
out.append('<g class="tw-body">')

zs = [NOSE_Z + (TAIL_Z - NOSE_Z) * (i / 43.0) ** 1.15 for i in range(44)]

for k in range(STREAMLINES):
    t = 2 * math.pi * k / STREAMLINES
    base = 0.92 if near_side(t) else 0.26
    # Split each streamline so the far half can be drawn fainter: one
    # constant-opacity line from nose to tail flattens the whole drawing.
    cut = len(zs) // 2
    for seg, mul in ((zs[:cut + 1], 1.0), (zs[cut:], 0.55)):
        path("tw-body", [on_skin(t, z) for z in seg], base * mul)

# Rings: tight through the nose, where the shape changes, and spaced out
# along the body, where it does not.
ring_zs = [NOSE_Z + (NOSE_END - NOSE_Z) * (i / 6.0) ** 0.85 for i in range(7)]
ring_zs += [NOSE_END + (TAIL_Z - NOSE_END) * (i / RINGS) ** 1.3
            for i in range(1, RINGS + 1)]
for z in ring_zs:
    near = [on_skin(2 * math.pi * i / SECT_PTS, z)
            for i in range(SECT_PTS + 1)
            if near_side(2 * math.pi * i / SECT_PTS)]
    far = [on_skin(2 * math.pi * i / SECT_PTS, z)
           for i in range(SECT_PTS + 1)
           if not near_side(2 * math.pi * i / SECT_PTS)]
    fade = max(0.10, (1.0 - (z - NOSE_Z) / (TAIL_Z - NOSE_Z)) ** 1.25)
    if len(near) > 1:
        path("tw-body", near, 0.74 * fade + 0.13)
    if len(far) > 1:
        path("tw-body", far, 0.20 * fade + 0.05)
out.append("</g>")

# ---------------------------------------------------------------------------
# glass: the windscreen, and the passenger band
# ---------------------------------------------------------------------------
out.append('<g class="tw-glass">')

# The windscreen wraps the nose: a band across the upper face, lying on the
# skin rather than floating beside it.
for frac in (0.34, 0.52):
    t_lo, t_hi = math.pi * 0.16, math.pi * 0.84
    pts = [on_skin(t_lo + (t_hi - t_lo) * i / 26.0,
                   NOSE_Z + (NOSE_END - NOSE_Z) * frac)
           for i in range(27)]
    path("tw-glass", pts, 0.95)
for t in (math.pi * 0.22, math.pi * 0.5, math.pi * 0.78):
    pts = [on_skin(t, NOSE_Z + (NOSE_END - NOSE_Z) * f)
           for f in [0.30 + 0.26 * i / 8.0 for i in range(9)]]
    path("tw-glass", pts, 0.8)

# The side window band, on the near side only: two rails and a division
# between each window.
T_HI, T_LO = math.pi * 0.165, math.pi * 0.025
WIN_Z0, WIN_Z1 = NOSE_END + 1.6, TAIL_Z - 2.0
for t in (T_HI, T_LO):
    pts = [on_skin(t, WIN_Z0 + (WIN_Z1 - WIN_Z0) * (i / 90.0) ** 1.25)
           for i in range(91)]
    path("tw-glass", pts, 0.9)

z = WIN_Z0
i = 0
while z < WIN_Z1:
    seg = [on_skin(T_LO + (T_HI - T_LO) * j / 6.0, z) for j in range(7)]
    fade = max(0.16, 1.0 - (z - NOSE_Z) / (TAIL_Z - NOSE_Z))
    path("tw-glass", seg, 0.30 + 0.5 * fade)
    i += 1
    z += 2.4 + 0.055 * (z - WIN_Z0)
out.append("</g>")

# ---------------------------------------------------------------------------
# doors, and the joins between coaches
# ---------------------------------------------------------------------------
out.append('<g class="tw-face">')
for dz in (NOSE_END + 4.4, NOSE_END + 20.0, NOSE_END + 40.0):
    for off in (0.0, 1.5):
        pts = [on_skin(T_LO - 0.055 + (T_HI + 0.10 - T_LO) * j / 8.0, dz + off)
               for j in range(9)]
        path("tw-face", pts, 0.55)
for jz in (NOSE_END + 26.0, NOSE_END + 48.0, NOSE_END + 66.0):
    pts = [on_skin(2 * math.pi * i / SECT_PTS, jz)
           for i in range(SECT_PTS + 1)
           if near_side(2 * math.pi * i / SECT_PTS)]
    path("tw-face", pts, 0.45)
out.append("</g>")

# ---------------------------------------------------------------------------
# running gear
# ---------------------------------------------------------------------------
out.append('<g class="tw-gear">')
for bz in (NOSE_END + 1.0, NOSE_END + 11.0, NOSE_END + 29.0,
           NOSE_END + 39.0, NOSE_END + 57.0):
    for wz in (bz - 1.05, bz + 1.05):
        ring = []
        for i in range(21):
            a = 2 * math.pi * i / 20.0
            ring.append(project(XC + HW * 0.72,
                                0.72 + 0.62 * math.sin(a),
                                wz + 0.62 * math.cos(a)))
        fade = max(0.2, 1.0 - (bz - NOSE_Z) / (TAIL_Z - NOSE_Z))
        path("tw-gear", ring, 0.35 + 0.45 * fade)
    path("tw-gear",
         [project(XC + HW * 0.72, 1.42, bz - 1.9),
          project(XC + HW * 0.72, 1.42, bz + 1.9)], 0.5)
out.append("</g>")

# ---------------------------------------------------------------------------
# the pantograph
# ---------------------------------------------------------------------------
out.append('<g class="tw-panto">')
PZ = NOSE_END + 33.0
base_a = project(XC - 0.52, Y_ROOF, PZ - 1.5)
base_b = project(XC + 0.52, Y_ROOF, PZ - 1.5)
knee = project(XC, Y_ROOF + 0.86, PZ + 0.5)
pan_a = project(XC - 0.72, Y_ROOF + 1.24, PZ + 1.7)
pan_b = project(XC + 0.72, Y_ROOF + 1.24, PZ + 1.7)
path("tw-panto", [base_a, knee, pan_a], 0.85)
path("tw-panto", [base_b, knee, pan_b], 0.85)
path("tw-panto", [pan_a, pan_b], 0.95)
path("tw-panto", [base_a, base_b], 0.6)
out.append("</g>")

# ---------------------------------------------------------------------------
# the headlamps: the one place with a fill, and the one bright thing
# ---------------------------------------------------------------------------
LZ = NOSE_Z + (NOSE_END - NOSE_Z) * 0.26
for t in (math.pi * 1.80, math.pi * 1.17):
    lx, ly = on_skin(t, LZ)
    out.append(f'<circle class="tw-lamp" cx="{lx:.0f}" cy="{ly:.0f}" r="4.6"/>')
    out.append(f'<circle class="tw-lamp-halo" cx="{lx:.0f}" cy="{ly:.0f}" '
               f'r="11"/>')

frag = "\n".join(out)
Path(__file__).with_name("hero_train.svgfrag").write_text(frag, encoding="utf-8")
print(f"viewBox 0 0 {VB_W} {VB_H}")
print(f"{len(frag):,} bytes, {frag.count('<path') + frag.count('<circle')} shapes")
