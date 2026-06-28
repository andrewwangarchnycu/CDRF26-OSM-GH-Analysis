"""
GH Component: Vacant Parcel Development Simulation
====================================================
Given a vacant parcel boundary curve, subdivides the site and generates
3-D building volumes under five canonical urban design typologies.

Theory:
  Conzen (1960) "Alnwick, Northumberland" — morphological plot subdivision
  Alexander et al. (1977) "A Pattern Language" — Pattern #38 (Row Houses)
  Duany & Plater-Zyberk (1991) New Urbanism — walkable plot grain
  Le Corbusier / CIAM (1933) Athens Charter — tower-in-park model
  Calthorpe (1993) "The Next American Metropolis" — TOD mixed-use staging
  Jacobs (1961) "The Death and Life of Great American Cities"
    — four conditions: mixed uses, short blocks, building-age mix, density

Typology codes  (int → mode):
  0  Perimeter Block  — European courtyard block (Conzen 1960)
  1  Point Tower      — CIAM tower in open landscape
  2  Row House        — New Urbanism terraced plots (Duany & Plater-Zyberk 1991)
  3  Podium + Tower   — Asian high-density mixed-use podium
  4  TOD Mixed Use    — Transit-Oriented three-zone density gradient (Calthorpe 1993)

GH INPUTS:
  parcel        Curve    closed boundary of the vacant parcel (World XY, metres)
  typology      int      0–4 (see above)
  land_use      str      target use: "residential" / "commercial" / "mixed_use"
  target_FAR    float    target Floor Area Ratio
  target_BCR    float    target Building Coverage Ratio (0–1)
  max_floors    int      maximum number of floors (hard cap)
  floor_h       float    metres per floor (default 3.2)
  frontage_w    float    row-house plot frontage width [m]  (mode 2, default 8.0)
  setback_f     float    front setback [m]   (default 3.0)
  setback_r     float    rear setback [m]    (default 2.5)
  setback_s     float    side setback [m]    (default 1.5)
  transit_pt    Point3d  transit node (mode 4 only)
  run           bool     trigger

GH OUTPUTS:
  parcel_divs   list[Curve]  subdivided plot boundaries
  bldg_footprints list[Curve] building footprint curves (at Z=0)
  bldg_breps    list[Brep]   extruded building volumes
  bldg_colors   list[Color]  colour by height (blue=low → red=high)
  open_space    list[Curve]  open / courtyard / public-realm curves
  dev_report    str          development metrics + theory notes
"""

import math
import json
import System.Drawing as drawing
import Rhino.Geometry as rg

# ── GH input stubs ────────────────────────────────────────────────
if "parcel"       not in dir(): parcel       = None   # noqa: E701
if "typology"     not in dir(): typology     = 0      # noqa: E701
if "land_use"     not in dir(): land_use     = "residential"  # noqa: E701
if "target_FAR"   not in dir(): target_FAR   = 2.0    # noqa: E701
if "target_BCR"   not in dir(): target_BCR   = 0.5    # noqa: E701
if "max_floors"   not in dir(): max_floors   = 12     # noqa: E701
if "floor_h"      not in dir(): floor_h      = 3.2    # noqa: E701
if "frontage_w"   not in dir(): frontage_w   = 8.0    # noqa: E701
if "setback_f"    not in dir(): setback_f    = 3.0    # noqa: E701
if "setback_r"    not in dir(): setback_r    = 2.5    # noqa: E701
if "setback_s"    not in dir(): setback_s    = 1.5    # noqa: E701
if "transit_pt"   not in dir(): transit_pt   = None   # noqa: E701
if "run"          not in dir(): run          = False   # noqa: E701

# ── Outputs ───────────────────────────────────────────────────────
parcel_divs      = []
bldg_footprints  = []
bldg_breps       = []
bldg_colors      = []
open_space       = []
dev_report       = "Connect parcel curve and set run=True."

# ── APA LBCS land-use colours (shared with osm-gh) ───────────────
LU_COLORS = {
    "residential": drawing.Color.FromArgb(255, 255, 210,  90),
    "commercial":  drawing.Color.FromArgb(255, 220,  70,  50),
    "mixed_use":   drawing.Color.FromArgb(255, 245, 195,  60),
    "retail":      drawing.Color.FromArgb(255, 240, 120,  70),
    "education":   drawing.Color.FromArgb(255,  90, 180, 220),
    "leisure":     drawing.Color.FromArgb(255, 110, 200, 110),
}

# ─────────────────────────────────────────────────────────────────
# SHARED GEOMETRY UTILITIES
# ─────────────────────────────────────────────────────────────────

def make_curve(pts, close=True):
    """Polyline → NurbsCurve, optionally closed."""
    if len(pts) < 2:
        return None
    p = list(pts)
    if close and p[0].DistanceTo(p[-1]) > 0.001:
        p.append(p[0])
    crv = rg.Polyline(p).ToNurbsCurve()
    return crv


def ensure_ccw(crv):
    """Guarantee CCW winding (normal = +Z) before extrusion."""
    try:
        if crv.ClosedCurveOrientation(rg.Vector3d.ZAxis) == rg.CurveOrientation.Clockwise:
            crv = crv.DuplicateCurve()
            crv.Reverse()
    except Exception:
        pass
    return crv


def extrude(crv, height):
    """Extrude closed curve to capped Brep in +Z."""
    if crv is None or height < 0.001:
        return None
    crv = ensure_ccw(crv)
    try:
        ext = rg.Extrusion.Create(crv, abs(height), True)
        if ext:
            return ext.ToBrep(True)
    except Exception:
        pass
    try:
        srf = rg.Surface.CreateExtrusion(crv, rg.Vector3d(0, 0, abs(height)))
        if srf:
            return srf.ToBrep()
    except Exception:
        pass
    return None


def curve_area(crv):
    """Planar curve area via AreaMassProperties."""
    try:
        mp = rg.AreaMassProperties.Compute(crv)
        return mp.Area if mp else 0.0
    except Exception:
        return 0.0


def curve_centroid(crv):
    try:
        mp = rg.AreaMassProperties.Compute(crv)
        return mp.Centroid if mp else rg.Point3d.Origin
    except Exception:
        return rg.Point3d.Origin


def offset_inward(crv, dist):
    """
    Offset a planar closed curve inward by `dist` metres.
    Returns the first valid result, or None.
    """
    if dist <= 0:
        return crv
    try:
        results = crv.Offset(rg.Plane.WorldXY, -dist, 0.01,
                             rg.CurveOffsetCornerStyle.Sharp)
        if results:
            for r in results:
                if r.IsClosed:
                    return r
            return results[0]
    except Exception:
        pass
    return None


def rect_at_centroid(centroid, area, aspect=1.0):
    """
    Create an axis-aligned rectangle centred at `centroid`
    with given `area` and width/height `aspect` ratio (w/h).
    Returns a closed NurbsCurve.
    """
    h = math.sqrt(area / aspect)
    w = h * aspect
    corners = [
        rg.Point3d(centroid.X - w * 0.5, centroid.Y - h * 0.5, 0),
        rg.Point3d(centroid.X + w * 0.5, centroid.Y - h * 0.5, 0),
        rg.Point3d(centroid.X + w * 0.5, centroid.Y + h * 0.5, 0),
        rg.Point3d(centroid.X - w * 0.5, centroid.Y + h * 0.5, 0),
    ]
    return make_curve(corners, close=True)


def height_color(h, h_min, h_max):
    """Height → blue-to-red gradient colour."""
    t   = max(0.0, min(1.0, (h - h_min) / max(h_max - h_min, 0.001)))
    hue = (1.0 - t) * 240.0
    s, v = 0.85, 0.92
    h6   = hue / 60.0
    i    = int(h6)
    f    = h6 - i
    p    = v * (1 - s)
    q    = v * (1 - s * f)
    tv   = v * (1 - s * (1 - f))
    rgb  = [(v, tv, p), (q, v, p), (p, v, tv),
            (p, q, v),  (tv, p, v), (v, p, q)][i % 6]
    return drawing.Color.FromArgb(255,
                                  int(rgb[0] * 255),
                                  int(rgb[1] * 255),
                                  int(rgb[2] * 255))


# ─────────────────────────────────────────────────────────────────
# TYPOLOGY 0: PERIMETER BLOCK
# Theory: Conzen (1960) — urban block as primary morphological unit.
# Buildings line the perimeter; courtyard creates shared interior.
# Common in European & Taipei traditional blocks.
# ─────────────────────────────────────────────────────────────────

def simulate_perimeter_block(parcel_crv, site_m2, fh, tgt_far, tgt_bcr,
                              max_fl, setback_f, setback_r, setback_s):
    """
    1. Street-line edge  = parcel offset inward by setback_f
    2. Courtyard edge    = parcel offset inward by (setback_f + ring_depth)
       where ring_depth is solved so courtyard_area = site_m2 * (1 - tgt_bcr)
    3. Building = boolean difference of outer_solid − courtyard_solid
    4. Height   = (FAR / BCR) * floor_h, capped at max_floors
    """
    p_divs   = []
    b_fps    = []
    b_breps  = []
    o_space  = []

    # Street-edge (outer building face)
    outer_crv = offset_inward(parcel_crv, setback_f)
    if outer_crv is None:
        outer_crv = parcel_crv

    outer_area  = curve_area(outer_crv)
    court_area  = outer_area * max(0, 1.0 - tgt_bcr)

    # Solve ring_depth: court perimeter ≈ outer perimeter − 4*ring_depth
    # Approximate: for a square parcel, ring_depth = (outer_side − court_side)/2
    court_side  = math.sqrt(max(court_area, 1.0))
    outer_side  = math.sqrt(max(outer_area, 1.0))
    ring_depth  = max(4.0, (outer_side - court_side) * 0.5)
    total_offset = setback_f + ring_depth

    court_crv   = offset_inward(parcel_crv, total_offset)
    if court_crv is None:
        # Fallback: use a rectangle
        c = curve_centroid(parcel_crv)
        court_crv = rect_at_centroid(c, court_area * 0.85)

    n_floors  = min(max_fl, max(1, int(round(tgt_far / max(tgt_bcr, 0.01)))))
    height    = n_floors * fh

    # Boolean difference to create annular ring solid
    outer_solid = extrude(outer_crv, height)
    court_solid = extrude(court_crv, height)
    ring_brep   = None
    if outer_solid and court_solid:
        try:
            results = rg.Brep.CreateBooleanDifference(
                [outer_solid], [court_solid], 0.01)
            if results:
                ring_brep = results[0]
        except Exception:
            ring_brep = outer_solid  # fallback to full solid

    p_divs.append(outer_crv)
    if ring_brep:
        b_fps.append(outer_crv)
        b_breps.append(ring_brep)
    elif outer_solid:
        b_fps.append(outer_crv)
        b_breps.append(outer_solid)
    o_space.append(court_crv)

    return p_divs, b_fps, b_breps, o_space, [height]


# ─────────────────────────────────────────────────────────────────
# TYPOLOGY 1: POINT TOWER
# Theory: Le Corbusier / CIAM Athens Charter (1933)
# Single tower with small footprint; open ground maximises amenity.
# BCR low (0.10–0.25), FAR high via vertical concentration.
# ─────────────────────────────────────────────────────────────────

def simulate_point_tower(parcel_crv, site_m2, fh, tgt_far, tgt_bcr,
                          max_fl, setback_f):
    p_divs, b_fps, b_breps, o_space = [], [], [], []

    footprint_m2 = site_m2 * tgt_bcr
    n_floors     = min(max_fl, max(1, int(math.ceil(tgt_far / max(tgt_bcr, 0.01)))))
    height       = n_floors * fh

    centroid     = curve_centroid(parcel_crv)
    tower_crv    = rect_at_centroid(centroid, footprint_m2, aspect=0.75)
    tower_solid  = extrude(tower_crv, height)

    p_divs.append(parcel_crv)
    if tower_crv:
        b_fps.append(tower_crv)
    if tower_solid:
        b_breps.append(tower_solid)

    # Open space = parcel minus tower footprint
    o_space.append(parcel_crv)

    return p_divs, b_fps, b_breps, o_space, [height]


# ─────────────────────────────────────────────────────────────────
# TYPOLOGY 2: ROW HOUSE / TERRACE
# Theory: Duany & Plater-Zyberk (1991) New Urbanism
#         Alexander (1977) Pattern #38 — Row Houses
# Subdivide parcel into individual plots along street frontage.
# Each plot gets front/rear setback → building footprint.
# ─────────────────────────────────────────────────────────────────

def simulate_row_house(parcel_crv, site_m2, fh, tgt_far, tgt_bcr,
                        max_fl, frontage_w, setback_f, setback_r, setback_s):
    p_divs, b_fps, b_breps, o_space = [], [], [], []
    heights = []

    bb    = parcel_crv.GetBoundingBox(True)
    dx    = bb.Max.X - bb.Min.X
    dy    = bb.Max.Y - bb.Min.Y

    # Determine subdivision axis: divide perpendicular to longer dimension
    # so plots have street frontage along the longer edge.
    # Pattern Language #38: narrow frontage, deep lots → community interaction
    if dx >= dy:
        # Longer in X → divide along X, plots face Y-axis streets
        n_plots   = max(1, int(math.floor(dx / frontage_w)))
        plot_w    = dx / n_plots
        for _i in range(n_plots):
            x0 = bb.Min.X + _i * plot_w
            x1 = x0 + plot_w
            # Plot boundary
            plot_corners = [
                rg.Point3d(x0, bb.Min.Y, 0), rg.Point3d(x1, bb.Min.Y, 0),
                rg.Point3d(x1, bb.Max.Y, 0), rg.Point3d(x0, bb.Max.Y, 0),
            ]
            plot_crv = make_curve(plot_corners, close=True)
            if plot_crv is None:
                continue
            p_divs.append(plot_crv)

            # Building footprint after setbacks
            bx0 = x0 + setback_s
            bx1 = x1 - setback_s
            by0 = bb.Min.Y + setback_f
            by1 = bb.Max.Y - setback_r
            if bx1 <= bx0 or by1 <= by0:
                continue
            bldg_corners = [
                rg.Point3d(bx0, by0, 0), rg.Point3d(bx1, by0, 0),
                rg.Point3d(bx1, by1, 0), rg.Point3d(bx0, by1, 0),
            ]
            bldg_crv = make_curve(bldg_corners, close=True)
            if bldg_crv is None:
                continue

            # Per-plot FAR: floors derived from target
            plot_fp   = (bx1 - bx0) * (by1 - by0)
            plot_site = plot_w * dy
            n_fl      = min(max_fl, max(1, int(round(tgt_far * plot_site / max(plot_fp, 1)))))
            h         = n_fl * fh

            b_fps.append(bldg_crv)
            b_breps.append(extrude(bldg_crv, h))
            heights.append(h)

            # Front garden / open space
            og_corners = [
                rg.Point3d(x0, bb.Min.Y, 0), rg.Point3d(x1, bb.Min.Y, 0),
                rg.Point3d(x1, by0, 0),       rg.Point3d(x0, by0, 0),
            ]
            og_crv = make_curve(og_corners, close=True)
            if og_crv:
                o_space.append(og_crv)
    else:
        # Longer in Y → plots face X-axis streets
        n_plots  = max(1, int(math.floor(dy / frontage_w)))
        plot_h   = dy / n_plots
        for _i in range(n_plots):
            y0 = bb.Min.Y + _i * plot_h
            y1 = y0 + plot_h
            plot_corners = [
                rg.Point3d(bb.Min.X, y0, 0), rg.Point3d(bb.Max.X, y0, 0),
                rg.Point3d(bb.Max.X, y1, 0), rg.Point3d(bb.Min.X, y1, 0),
            ]
            plot_crv = make_curve(plot_corners, close=True)
            if plot_crv is None:
                continue
            p_divs.append(plot_crv)

            bx0 = bb.Min.X + setback_f
            bx1 = bb.Max.X - setback_r
            by0 = y0 + setback_s
            by1 = y1 - setback_s
            if bx1 <= bx0 or by1 <= by0:
                continue
            bldg_corners = [
                rg.Point3d(bx0, by0, 0), rg.Point3d(bx1, by0, 0),
                rg.Point3d(bx1, by1, 0), rg.Point3d(bx0, by1, 0),
            ]
            bldg_crv = make_curve(bldg_corners, close=True)
            if bldg_crv is None:
                continue
            plot_fp   = (bx1 - bx0) * (by1 - by0)
            plot_site = dx * plot_h
            n_fl      = min(max_fl, max(1, int(round(tgt_far * plot_site / max(plot_fp, 1)))))
            h         = n_fl * fh
            b_fps.append(bldg_crv)
            b_breps.append(extrude(bldg_crv, h))
            heights.append(h)
            og_corners = [
                rg.Point3d(bb.Min.X, y0, 0), rg.Point3d(bx0, y0, 0),
                rg.Point3d(bx0, y1, 0),       rg.Point3d(bb.Min.X, y1, 0),
            ]
            og_crv = make_curve(og_corners, close=True)
            if og_crv:
                o_space.append(og_crv)

    return p_divs, b_fps, b_breps, o_space, heights


# ─────────────────────────────────────────────────────────────────
# TYPOLOGY 3: PODIUM + TOWER (Mixed-Use Asian Urbanism)
# Theory: common in Singapore, Hong Kong, Taipei high-density zones
# Podium (商業/零售) fills most BCR; tower (住宅/辦公) rises above.
# ─────────────────────────────────────────────────────────────────

def simulate_podium_tower(parcel_crv, site_m2, fh, tgt_far, tgt_bcr,
                           max_fl, setback_f):
    p_divs, b_fps, b_breps, o_space = [], [], [], []
    heights = []

    # Podium: BCR_podium = tgt_bcr, podium floors ≈ 2–4
    podium_bcr    = min(tgt_bcr, 0.70)
    podium_floors = min(4, max(2, int(tgt_far * 0.25 / max(podium_bcr, 0.01))))
    podium_h      = podium_floors * fh

    # Tower above podium: remaining FAR divided over smaller footprint
    tower_bcr     = max(0.10, podium_bcr * 0.25)
    remaining_far = max(0, tgt_far - podium_bcr * podium_floors)
    tower_floors  = min(max_fl - podium_floors,
                        max(1, int(math.ceil(remaining_far / max(tower_bcr, 0.01)))))
    tower_h_total = podium_h + tower_floors * fh

    centroid      = curve_centroid(parcel_crv)

    # Podium footprint
    podium_crv    = offset_inward(parcel_crv, setback_f)
    if podium_crv is None:
        podium_crv = rect_at_centroid(centroid, site_m2 * podium_bcr)
    podium_solid  = extrude(podium_crv, podium_h)

    # Tower footprint (centred on podium centroid, at Z = podium_h)
    tower_fp_m2   = site_m2 * tower_bcr
    tower_crv_base = rect_at_centroid(centroid, tower_fp_m2, aspect=0.6)
    # Translate to top of podium
    tower_crv_top  = None
    if tower_crv_base:
        tower_crv_top = tower_crv_base.DuplicateCurve()
        tower_crv_top.Translate(rg.Vector3d(0, 0, podium_h))
    tower_solid = extrude(tower_crv_top, tower_floors * fh) if tower_crv_top else None

    p_divs.append(parcel_crv)
    if podium_crv:
        b_fps.append(podium_crv)
    if podium_solid:
        b_breps.append(podium_solid)
        heights.append(podium_h)
    if tower_crv_top:
        b_fps.append(tower_crv_top)
    if tower_solid:
        b_breps.append(tower_solid)
        heights.append(tower_h_total)

    # Open plaza at ground level (outside podium)
    outer_plaza = offset_inward(parcel_crv, 0)  # whole parcel at grade
    if outer_plaza:
        o_space.append(outer_plaza)

    return p_divs, b_fps, b_breps, o_space, heights


# ─────────────────────────────────────────────────────────────────
# TYPOLOGY 4: TOD MIXED USE
# Theory: Calthorpe (1993) "The Next American Metropolis"
# Three concentric density zones around transit node.
# Uses simple rectangular building masses per zone.
# ─────────────────────────────────────────────────────────────────

def simulate_tod(parcel_crv, site_m2, fh, tgt_far, tgt_bcr,
                 max_fl, setback_f, transit_pt):
    p_divs, b_fps, b_breps, o_space = [], [], [], []
    heights = []

    centroid = curve_centroid(parcel_crv)
    dist_to_transit = centroid.DistanceTo(transit_pt) if transit_pt else 0.0

    # Zone multipliers: core 0–200m, general 200–400m, secondary 400–800m
    if dist_to_transit <= 200:
        far_mult, zone_label = 1.00, "Core (0–200 m)"
    elif dist_to_transit <= 400:
        far_mult, zone_label = 0.65, "General (200–400 m)"
    elif dist_to_transit <= 800:
        far_mult, zone_label = 0.35, "Secondary (400–800 m)"
    else:
        far_mult, zone_label = 0.15, "Beyond 800 m"

    local_far  = tgt_far * far_mult
    n_floors   = min(max_fl, max(1, int(round(local_far / max(tgt_bcr, 0.01)))))
    height     = n_floors * fh

    # Mixed use: ground floor commercial (1 floor) + residential above
    ground_floor_use = "commercial" if far_mult >= 0.65 else "residential"

    pod_crv = offset_inward(parcel_crv, setback_f)
    if pod_crv is None:
        pod_crv = rect_at_centroid(centroid, site_m2 * tgt_bcr)
    pod_solid = extrude(pod_crv, height)

    p_divs.append(parcel_crv)
    if pod_crv:
        b_fps.append(pod_crv)
    if pod_solid:
        b_breps.append(pod_solid)
        heights.append(height)

    o_space.append(parcel_crv)

    # Store zone metadata in returned heights list as sentinel
    # (reported in dev_report)
    return p_divs, b_fps, b_breps, o_space, heights, zone_label, local_far


# ─────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────

if run and parcel is not None:
    try:
        fh      = float(floor_h)    if floor_h    else 3.2
        far     = float(target_FAR) if target_FAR else 2.0
        bcr     = float(target_BCR) if target_BCR else 0.5
        max_fl  = int(max_floors)   if max_floors else 12
        fw      = float(frontage_w) if frontage_w else 8.0
        sf      = float(setback_f)  if setback_f  else 3.0
        sr      = float(setback_r)  if setback_r  else 2.5
        ss      = float(setback_s)  if setback_s  else 1.5
        typ     = int(typology)     if typology is not None else 0
        lu      = str(land_use)     if land_use   else "residential"

        # Site area
        site_m2 = curve_area(parcel)
        if site_m2 < 1.0:
            raise ValueError("Parcel area too small ({:.2f} m²)".format(site_m2))

        # Dispatch to typology function
        zone_label = ""
        local_far  = far

        if typ == 0:
            parcel_divs, bldg_footprints, bldg_breps, open_space, _hs = \
                simulate_perimeter_block(parcel, site_m2, fh, far, bcr, max_fl, sf, sr, ss)
        elif typ == 1:
            parcel_divs, bldg_footprints, bldg_breps, open_space, _hs = \
                simulate_point_tower(parcel, site_m2, fh, far, bcr, max_fl, sf)
        elif typ == 2:
            parcel_divs, bldg_footprints, bldg_breps, open_space, _hs = \
                simulate_row_house(parcel, site_m2, fh, far, bcr, max_fl, fw, sf, sr, ss)
        elif typ == 3:
            parcel_divs, bldg_footprints, bldg_breps, open_space, _hs = \
                simulate_podium_tower(parcel, site_m2, fh, far, bcr, max_fl, sf)
        elif typ == 4:
            parcel_divs, bldg_footprints, bldg_breps, open_space, _hs, zone_label, local_far = \
                simulate_tod(parcel, site_m2, fh, far, bcr, max_fl, sf, transit_pt)
        else:
            raise ValueError("typology must be 0–4, got {}".format(typ))

        # Filter None breps
        _valid = [(fp, br, h) for fp, br, h in zip(bldg_footprints, bldg_breps, _hs)
                  if br is not None]
        bldg_footprints = [v[0] for v in _valid]
        bldg_breps      = [v[1] for v in _valid]
        _hs             = [v[2] for v in _valid]

        # Colours by height
        _h_min = min(_hs) if _hs else 0
        _h_max = max(_hs) if _hs else 1
        bldg_colors = [height_color(h, _h_min, _h_max) for h in _hs]

        # Compute achieved FAR & BCR
        total_fp    = sum(curve_area(fp) for fp in bldg_footprints)
        total_fa    = sum(curve_area(fp) * h for fp, h in zip(bldg_footprints, _hs))
        achieved_bcr = total_fp / max(site_m2, 1)
        achieved_far = total_fa / max(site_m2, 1) / fh  # in floor units

        typology_names = {
            0: "Perimeter Block  [Conzen 1960]",
            1: "Point Tower      [Le Corbusier / CIAM 1933]",
            2: "Row House        [Duany & Plater-Zyberk 1991 / Alexander 1977 Pattern #38]",
            3: "Podium + Tower   [Asian High-Density Mixed-Use]",
            4: "TOD Mixed Use    [Calthorpe 1993]",
        }

        lines = [
            "╔══════════════════════════════════════════════════════╗",
            "║       VACANT PARCEL DEVELOPMENT SIMULATION          ║",
            "╚══════════════════════════════════════════════════════╝",
            "",
            "Typology    : {}".format(typology_names.get(typ, str(typ))),
            "Land Use    : {}".format(lu),
            "",
            "── SITE ──",
            "  Parcel area   : {:>10,.1f} m²  ({:.3f} ha)".format(site_m2, site_m2/10000),
            "  Plot count    : {:>10d}".format(len(parcel_divs)),
            "  Building count: {:>10d}".format(len(bldg_breps)),
            "",
            "── INPUT TARGETS ──",
            "  FAR            : {:.2f}".format(far),
            "  BCR            : {:.1%}".format(bcr),
            "  Max floors     : {}".format(max_fl),
            "  Floor height   : {:.1f} m".format(fh),
        ]
        if typ == 2:
            lines.append("  Frontage width : {:.1f} m  [Alexander (1977) Pattern #38]".format(fw))
            lines.append("  Setbacks F/R/S : {:.1f} / {:.1f} / {:.1f} m".format(sf, sr, ss))
        if typ == 4 and zone_label:
            lines += [
                "",
                "── TOD ZONE (Calthorpe 1993) ──",
                "  Zone         : {}".format(zone_label),
                "  Effective FAR: {:.2f}  (= target × zone multiplier)".format(local_far),
            ]
        lines += [
            "",
            "── ACHIEVED METRICS ──",
            "  BCR (footprint): {:.1%}  [target: {:.1%}]".format(achieved_bcr, bcr),
            "  FAR (floors)   : {:.2f}  [target: {:.2f}]".format(achieved_far, far),
            "  Total floor area: {:,.0f} m²".format(total_fa),
            "  Heights        : {:.1f}–{:.1f} m".format(_h_min, _h_max),
            "",
            "── JACOBS (1961) DIVERSITY NOTES ──",
            "  Condition 1 — Mixed primary uses:",
            "    → Typology {} {}".format(typ,
                "supports ground-floor retail (commercial podium)" if typ in (3, 4) else
                "single use; consider adding ground-floor commercial"),
            "  Condition 2 — Short blocks:",
            "    → Parcel perimeter = {:.0f} m  (Jacobs ideal: ≤ 180 m / block face)".format(
                parcel.GetLength() if parcel else 0),
            "  Condition 3 — Mix of building ages:",
            "    → Simulation produces uniform new buildings;",
            "       retain existing stock where possible",
            "  Condition 4 — Density concentration:",
            "    → FAR {:.2f} {}".format(achieved_far,
                "✓ adequate for urban vitality" if achieved_far >= 1.5 else
                "⚠ may be too low for street-level activity"),
        ]
        dev_report = "\n".join(lines)
        print(dev_report)

    except Exception as _exc:
        import traceback
        dev_report = "ERROR: {}\n{}".format(_exc, traceback.format_exc())
        print(dev_report)
