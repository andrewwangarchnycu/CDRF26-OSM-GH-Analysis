"""
GH Component: Development Intensity Modifier
=============================================
Rescales existing building Breps to a target development intensity
(FAR / BCR / height limit), with optional TOD density gradient.

Theory:
  Moudon (1997) "Urban Morphology as an Emerging Interdisciplinary Field"
    → FAR / BCR as morphological descriptors
  Taiwan Building Act (建築法) & Urban Planning Act (都市計畫法)
    → regulatory FAR limits by zone type (see TAIWAN_FAR_LIMITS)
  Calthorpe (1993) "The Next American Metropolis"
    → TOD ped-shed radius: core 0–200 m, general 200–400 m, secondary 400–800 m
  Jacobs (1961) "The Death and Life of Great American Cities"
    → high concentration of people as precondition for diversity

GH INPUTS:
  in_breps    list[Brep]   building Breps (flat list, from filter or osm-gh)
  in_meta     list[str]    JSON metadata per building (same order as in_breps)
  target_FAR  float        target Floor Area Ratio  (e.g. 2.4)
  max_height  float        absolute height cap [m]  (0 = no cap)
  min_height  float        minimum height [m]       (default 3.2)
  mode        int          0 = uniform FAR scale
                           1 = TOD gradient (needs transit_pt + tod_radius)
                           2 = zone-capped (Taiwan building regulations)
  transit_pt  Point3d      transit node location (mode 1 only)
  tod_radius  float        TOD ped-shed radius [m]  (default 400)
  floor_h     float        metres per floor          (default 3.2)
  zone_type   str          Taiwan zone code for mode 2
                           (住一~住四, 商一~商四, 工業, 混合) — see TAIWAN_FAR_LIMITS

GH OUTPUTS:
  out_breps       list[Brep]   height-modified building Breps
  out_colors      list[Color]  height-gradient colour (blue=low → red=high)
  intensity_report str         FAR/BCR statistics before & after
"""

import json
import math
import System.Drawing as drawing
import Rhino.Geometry as rg

# ── GH input stubs ────────────────────────────────────────────────
if "in_breps"   not in dir(): in_breps   = []    # noqa: E701
if "in_meta"    not in dir(): in_meta    = []    # noqa: E701
if "target_FAR" not in dir(): target_FAR = 2.4  # noqa: E701
if "max_height" not in dir(): max_height = 0.0  # noqa: E701  0 = no cap
if "min_height" not in dir(): min_height = 3.2  # noqa: E701
if "mode"       not in dir(): mode       = 0    # noqa: E701
if "transit_pt" not in dir(): transit_pt = None # noqa: E701
if "tod_radius" not in dir(): tod_radius = 400.0# noqa: E701
if "floor_h"    not in dir(): floor_h    = 3.2  # noqa: E701
if "zone_type"  not in dir(): zone_type  = ""   # noqa: E701

# ── Taiwan Building Act FAR limits (都市計畫法施行細則 §30) ────────
# Key: zone code  Value: (FAR_limit, BCR_limit)
TAIWAN_FAR_LIMITS = {
    "住一":  (0.6,  0.30),   # 第一種住宅區
    "住二":  (1.2,  0.35),
    "住三":  (1.5,  0.45),
    "住四":  (2.25, 0.55),
    "住五":  (3.0,  0.60),
    "商一":  (3.0,  0.55),   # 第一種商業區
    "商二":  (5.0,  0.65),
    "商三":  (6.0,  0.70),
    "商四":  (8.0,  0.75),
    "工業":  (2.0,  0.55),
    "混合":  (3.0,  0.60),   # 混合使用區
}

# ── TOD zone parameters (Calthorpe 1993) ─────────────────────────
# Three ped-shed zones with density multipliers
TOD_ZONES = [
    (200,  1.00),   # core: 0–200 m   → 100 % of target
    (400,  0.65),   # general: 200–400 m → 65 %
    (800,  0.35),   # secondary: 400–800 m → 35 %
    (9999, 0.15),   # beyond 800 m → 15 % (background)
]

# ── Height → colour (HSV: blue=low, red=high) ─────────────────────

def height_to_color(h, h_min, h_max):
    """Map height to a blue→red colour gradient."""
    t   = max(0.0, min(1.0, (h - h_min) / max(h_max - h_min, 0.001)))
    hue = (1.0 - t) * 240.0  # 240° blue → 0° red
    # HSV → RGB (S=0.85, V=0.92)
    s, v = 0.85, 0.92
    h6   = hue / 60.0
    i    = int(h6)
    f    = h6 - i
    p, q, tv = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    rgb  = [(v, tv, p), (q, v, p), (p, v, tv),
            (p, q, v),  (tv, p, v), (v, p, q)][i % 6]
    return drawing.Color.FromArgb(255,
                                  int(rgb[0] * 255),
                                  int(rgb[1] * 255),
                                  int(rgb[2] * 255))

# ── Scale a Brep along Z from its own base (Z=0) ─────────────────

def scale_brep_z(brep, old_h, new_h):
    """
    Scale `brep` so its height changes from old_h to new_h.
    Scaling pivot = building centroid at Z = 0 (base stays fixed).
    """
    if brep is None or old_h < 0.001:
        return brep
    bb  = brep.GetBoundingBox(True)
    cx  = (bb.Min.X + bb.Max.X) * 0.5
    cy  = (bb.Min.Y + bb.Max.Y) * 0.5
    pivot_plane = rg.Plane(rg.Point3d(cx, cy, 0),
                           rg.Vector3d.XAxis, rg.Vector3d.YAxis)
    xf  = rg.Transform.Scale(pivot_plane, 1.0, 1.0, new_h / old_h)
    dup = brep.DuplicateBrep()
    dup.Transform(xf)
    return dup

# ── TOD multiplier for a given distance ───────────────────────────

def tod_multiplier(dist_m):
    for (radius, mult) in TOD_ZONES:
        if dist_m <= radius:
            return mult
    return TOD_ZONES[-1][1]

# ── Outputs ───────────────────────────────────────────────────────
out_breps        = []
out_colors       = []
intensity_report = "Connect in_breps, in_meta, target_FAR and (optionally) mode."

if in_breps and in_meta:
    try:
        fh       = float(floor_h)   if floor_h   else 3.2
        max_h    = float(max_height) if max_height else 0.0
        min_h    = float(min_height) if min_height else fh
        tgt_far  = float(target_FAR) if target_FAR else 2.4
        tod_r    = float(tod_radius)  if tod_radius else 400.0
        _mode    = int(mode) if mode is not None else 0

        # Apply zone-type FAR cap (mode 2 or always as upper bound)
        zone_far_limit = None
        if zone_type and str(zone_type) in TAIWAN_FAR_LIMITS:
            zone_far_limit, zone_bcr_limit = TAIWAN_FAR_LIMITS[str(zone_type)]
            tgt_far = min(tgt_far, zone_far_limit)

        # Parse existing heights and footprints from metadata
        old_heights  = []
        footprints   = []
        centroids    = []

        for _i, _ms in enumerate(in_meta):
            try:
                _d = json.loads(_ms)
            except Exception:
                _d = {}
            _h  = float(_d.get("height_m",      fh * 2))
            _fp = float(_d.get("footprint_m2",  50.0))
            old_heights.append(_h)
            footprints.append(_fp)
            # Centroid from Brep bounding box
            if _i < len(in_breps) and in_breps[_i] is not None:
                _bb = in_breps[_i].GetBoundingBox(True)
                centroids.append(rg.Point3d(
                    (_bb.Min.X + _bb.Max.X) * 0.5,
                    (_bb.Min.Y + _bb.Max.Y) * 0.5, 0))
            else:
                centroids.append(rg.Point3d.Origin)

        total_site_m2    = sum(footprints) / max(0.001,
            sum(h / fh for h in old_heights) / max(len(old_heights), 1))
        current_far      = sum(f * h for f, h in zip(footprints, old_heights)) / max(sum(footprints), 1)

        # ── Compute target heights ────────────────────────────────
        new_heights = []

        for _i, (_h, _fp, _c) in enumerate(zip(old_heights, footprints, centroids)):

            if _mode == 0:
                # Uniform FAR scale: proportional to current height
                _new_h = _h * (tgt_far / max(current_far, 0.001))

            elif _mode == 1:
                # TOD gradient (Calthorpe 1993)
                if transit_pt is not None:
                    _dist  = _c.DistanceTo(transit_pt)
                    _mult  = tod_multiplier(_dist)
                else:
                    _mult  = 1.0
                _new_h = (tgt_far / max(0.001, sum(footprints) / max(sum(footprints), 1))) \
                         * fh * _mult
                # Scale so that mean new_h produces tgt_far
                _new_h = _h * (tgt_far / max(current_far, 0.001)) * _mult

            elif _mode == 2:
                # Zone-capped: uniform scale but never exceed zone FAR
                _scale = tgt_far / max(current_far, 0.001)
                _new_h = _h * _scale

            else:
                _new_h = _h

            # Apply min/max constraints
            _new_h = max(min_h, _new_h)
            if max_h > 0:
                _new_h = min(max_h, _new_h)
            new_heights.append(_new_h)

        # ── Rebuild Breps ─────────────────────────────────────────
        for _i, (_brep, _old_h, _new_h) in enumerate(zip(in_breps, old_heights, new_heights)):
            _scaled = scale_brep_z(_brep, _old_h, _new_h)
            out_breps.append(_scaled if _scaled else _brep)

        # ── Colour by height ──────────────────────────────────────
        _h_min = min(new_heights)
        _h_max = max(new_heights)
        for _h in new_heights:
            out_colors.append(height_to_color(_h, _h_min, _h_max))

        # ── Statistics ────────────────────────────────────────────
        new_far = sum(f * h for f, h in zip(footprints, new_heights)) / max(sum(footprints), 1)
        avg_old = sum(old_heights) / len(old_heights)
        avg_new = sum(new_heights) / len(new_heights)

        mode_names = {0: "Uniform FAR scale", 1: "TOD gradient (Calthorpe 1993)",
                      2: "Zone-capped (Taiwan Building Act)"}

        lines = [
            "╔══════════════════════════════════════════════════╗",
            "║      DEVELOPMENT INTENSITY MODIFIER REPORT      ║",
            "╚══════════════════════════════════════════════════╝",
            "Theory: Moudon (1997) Urban Morphology",
            "        Calthorpe (1993) TOD (mode 1)",
            "        Taiwan Building Act 都市計畫法施行細則 §30 (mode 2)",
            "",
            "Mode        : {}".format(mode_names.get(_mode, str(_mode))),
            "Target FAR  : {:.2f}".format(tgt_far),
            "Max height  : {} m".format("{:.1f}".format(max_h) if max_h > 0 else "none"),
        ]
        if zone_type and zone_far_limit:
            lines.append("Zone ({})  : FAR ≤ {:.1f}  [Taiwan regulation]".format(
                zone_type, zone_far_limit))
        lines += [
            "",
            "── BEFORE ──",
            "  FAR (mean)   : {:.3f}".format(current_far),
            "  Avg height   : {:.1f} m".format(avg_old),
            "  Min / Max    : {:.1f} / {:.1f} m".format(min(old_heights), max(old_heights)),
            "",
            "── AFTER ──",
            "  FAR (mean)   : {:.3f}".format(new_far),
            "  Avg height   : {:.1f} m".format(avg_new),
            "  Min / Max    : {:.1f} / {:.1f} m".format(min(new_heights), max(new_heights)),
        ]
        if _mode == 1 and transit_pt:
            lines += [
                "",
                "── TOD Zones (Calthorpe 1993) ──",
                "  Core     0–200 m  : 100 % density",
                "  General  200–400 m:  65 % density",
                "  Secondary 400–800m:  35 % density",
                "  Beyond   > 800 m  :  15 % density",
            ]
        lines += [
            "",
            "── JACOBS (1961) DIVERSITY CHECK ──",
            "  Building count: {}".format(len(out_breps)),
            "  Height variety (σ): {:.1f} m".format(
                math.sqrt(sum((h - avg_new)**2 for h in new_heights) / max(len(new_heights)-1, 1))),
            "  Note: Jacobs requires mix of building ages & heights for vitality.",
            "        Uniform height scaling may reduce morphological diversity.",
        ]
        intensity_report = "\n".join(lines)
        print(intensity_report)

    except Exception as _exc:
        import traceback
        intensity_report = "ERROR: {}\n{}".format(_exc, traceback.format_exc())
        print(intensity_report)
