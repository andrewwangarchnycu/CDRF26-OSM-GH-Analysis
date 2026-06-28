"""
OSM Urban Geospatial Analysis for Grasshopper / Rhino
======================================================
Theoretical Framework:
  Land Use Classification : Lynch (1960) Image of the City
                            + APA Land-Based Classification Standards (LBCS)
  Urban Morphology        : Moudon (1997), Conzen (1960)
                            BCR (Building Coverage Ratio) / FAR (Floor Area Ratio)
  Space Syntax            : Hillier & Hanson (1984) The Social Logic of Space
                            Node-degree connectivity as integration proxy
  Stakeholder Analysis    : Freeman (1984) Strategic Management: A Stakeholder Approach
  POI Accessibility       : Hansen (1959) gravity-based proximity scoring

GH COMPONENT INPUTS  (set via ZUI right-click → Inputs):
  boundary   : Curve   closed curve in Rhino World XY [meters]
  origin_lat : float   latitude of Rhino World origin point
  origin_lon : float   longitude of Rhino World origin point
  floor_h    : float   meters per floor (default 3.2, Taiwan building code)
  run        : bool    True = fetch & analyse

GH COMPONENT OUTPUTS:
  building_breps      list[Brep/Curve]  extruded building solids
  building_colors     list[Color]       colour per building (by land use)
  building_meta       list[str]         JSON metadata per building
  road_curves         list[Curve]       road polylines
  road_colors         list[Color]       colour by road class
  road_meta           list[str]         JSON with Space Syntax score
  poi_pts             list[Point3d]     POI locations
  poi_colors          list[Color]       colour by functional category
  poi_meta            list[str]         JSON metadata per POI
  landuse_curves      list[Curve]       landuse/leisure/natural area outlines
  landuse_colors      list[Color]       colour by land use category
  landuse_meta        list[str]         JSON metadata per area
  analysis_report     str               morphology + network summary
  stakeholder_report  str               Freeman stakeholder analysis
"""

import json
import math
import System.Drawing as drawing  # noqa: F401 — .NET assembly, resolved by IronPython at GH runtime

try:
    import urllib.request as urllib2
except ImportError:
    import urllib2  # noqa: F401 — IronPython 2 fallback

import Rhino.Geometry as rg

try:
    from Grasshopper import DataTree
    from Grasshopper.Kernel.Data import GH_Path
    _GH_DATATREE = True
except ImportError:
    _GH_DATATREE = False  # running outside GH (unit tests etc.)

# ── GH INPUT STUBS ────────────────────────────────────────────────
if "boundary"   not in dir(): boundary   = None  # noqa: E701
if "origin_lat" not in dir(): origin_lat = None  # noqa: E701
if "origin_lon" not in dir(): origin_lon = None  # noqa: E701
if "floor_h"    not in dir(): floor_h    = None  # noqa: E701
if "run"        not in dir(): run        = False  # noqa: E701
# ── additional outputs (DataTree streams) ─────────────────────────
if "building_tree"       not in dir(): building_tree       = None  # noqa: E701
if "building_color_tree" not in dir(): building_color_tree = None  # noqa: E701
if "building_meta_tree"  not in dir(): building_meta_tree  = None  # noqa: E701
if "lu_keys"             not in dir(): lu_keys             = []    # noqa: E701

# ══════════════════════════════════════════════════════════════════
# CLASSIFICATION TABLES
# ══════════════════════════════════════════════════════════════════

# Colour palette follows APA LBCS standard chromatic conventions
# (residential=yellow, commercial=red, industrial=purple, open=green)
LAND_USE_COLORS = {
    'residential':   drawing.Color.FromArgb(255, 255, 210,  90),
    'commercial':    drawing.Color.FromArgb(255, 220,  70,  50),
    'retail':        drawing.Color.FromArgb(255, 240, 120,  70),
    'industrial':    drawing.Color.FromArgb(255, 150, 120, 175),
    'institutional': drawing.Color.FromArgb(255,  70, 130, 200),
    'education':     drawing.Color.FromArgb(255,  90, 180, 220),
    'healthcare':    drawing.Color.FromArgb(255, 210,  70, 110),
    'leisure':       drawing.Color.FromArgb(255, 110, 200, 110),
    'park':          drawing.Color.FromArgb(255,  60, 170,  70),
    'religious':     drawing.Color.FromArgb(255, 195, 150, 200),
    'transport':     drawing.Color.FromArgb(255, 170, 170, 170),
    'mixed_use':     drawing.Color.FromArgb(255, 245, 195,  60),
    'unknown':       drawing.Color.FromArgb(255, 210, 210, 210),
}

# Canonical DataTree branch order (branch index = position here).
# Downstream components (gh_landuse_filter, gh_dev_intensity) share this order.
LAND_USE_ORDER = [
    "residential", "commercial", "retail", "industrial",
    "institutional", "education", "healthcare", "religious",
    "transport", "leisure", "park", "mixed_use", "unknown",
]
LU_BRANCH = {lu: i for i, lu in enumerate(LAND_USE_ORDER)}

# Road colour by hierarchy — mirrors standard cartographic convention
# (motorway=red → local=grey), per OSM carto style + HCM classifications
HIGHWAY_COLORS = {
    'motorway':       drawing.Color.FromArgb(255, 230,  70,  30),
    'motorway_link':  drawing.Color.FromArgb(255, 230,  70,  30),
    'trunk':          drawing.Color.FromArgb(255, 245, 130,  35),
    'trunk_link':     drawing.Color.FromArgb(255, 245, 130,  35),
    'primary':        drawing.Color.FromArgb(255, 250, 200,  50),
    'primary_link':   drawing.Color.FromArgb(255, 250, 200,  50),
    'secondary':      drawing.Color.FromArgb(255, 200, 220,  70),
    'secondary_link': drawing.Color.FromArgb(255, 200, 220,  70),
    'tertiary':       drawing.Color.FromArgb(255, 155, 195, 155),
    'tertiary_link':  drawing.Color.FromArgb(255, 155, 195, 155),
    'residential':    drawing.Color.FromArgb(255, 225, 225, 225),
    'living_street':  drawing.Color.FromArgb(255, 200, 235, 200),
    'service':        drawing.Color.FromArgb(255, 200, 200, 200),
    'unclassified':   drawing.Color.FromArgb(255, 215, 215, 215),
    'pedestrian':     drawing.Color.FromArgb(255, 210, 175, 135),
    'footway':        drawing.Color.FromArgb(255, 180, 135,  95),
    'path':           drawing.Color.FromArgb(255, 160, 120,  80),
    'cycleway':       drawing.Color.FromArgb(255,  70, 155, 220),
    'steps':          drawing.Color.FromArgb(255, 170, 130,  95),
}

# POI functional categories — basis for Hansen accessibility scoring
POI_COLORS = {
    'education':  drawing.Color.FromArgb(255,  70, 155, 220),
    'healthcare': drawing.Color.FromArgb(255, 220,  75,  95),
    'food':       drawing.Color.FromArgb(255, 245, 155,  55),
    'transport':  drawing.Color.FromArgb(255, 115, 115, 180),
    'finance':    drawing.Color.FromArgb(255,  70, 175, 115),
    'public':     drawing.Color.FromArgb(255, 135,  95, 200),
    'religious':  drawing.Color.FromArgb(255, 200, 155, 200),
    'culture':    drawing.Color.FromArgb(255, 200, 115, 175),
    'leisure':    drawing.Color.FromArgb(255,  95, 200,  95),
    'shop':       drawing.Color.FromArgb(255, 240,  95,  75),
    'tourism':    drawing.Color.FromArgb(255, 255, 215,  55),
    'office':     drawing.Color.FromArgb(255, 100, 155, 210),
    'other':      drawing.Color.FromArgb(255, 175, 175, 175),
}

# OSM amenity → functional category mapping
AMENITY_TO_CATEGORY = {
    'school': 'education',      'university': 'education',
    'college': 'education',     'kindergarten': 'education',
    'library': 'education',     'language_school': 'education',
    'hospital': 'healthcare',   'clinic': 'healthcare',
    'pharmacy': 'healthcare',   'dentist': 'healthcare',
    'doctors': 'healthcare',    'nursing_home': 'healthcare',
    'restaurant': 'food',       'cafe': 'food',
    'fast_food': 'food',        'bar': 'food',
    'pub': 'food',              'food_court': 'food',
    'ice_cream': 'food',        'biergarten': 'food',
    'bus_station': 'transport', 'taxi': 'transport',
    'bicycle_parking': 'transport', 'parking': 'transport',
    'fuel': 'transport',        'car_wash': 'transport',
    'bank': 'finance',          'atm': 'finance',
    'bureau_de_change': 'finance',
    'police': 'public',         'post_office': 'public',
    'fire_station': 'public',   'community_centre': 'public',
    'townhall': 'public',       'courthouse': 'public',
    'embassy': 'public',        'social_facility': 'public',
    'place_of_worship': 'religious',
    'theatre': 'culture',       'cinema': 'culture',
    'arts_centre': 'culture',   'museum': 'culture',
    'nightclub': 'culture',
}

# Freeman (1984) stakeholder groups mapped to land use types
STAKEHOLDER_MAP = {
    'residential':   ['Residents / Homeowners', 'Housing developers', 'Local government', 'Social services'],
    'commercial':    ['Business operators', 'Consumers / Visitors', 'Commercial investors', 'Urban planners'],
    'retail':        ['Shopkeepers / Tenants', 'Customers', 'Property landlords', 'Chamber of Commerce'],
    'industrial':    ['Factory / Warehouse operators', 'Workers', 'Environmental agencies', 'Logistics firms'],
    'education':     ['Students', 'Teaching staff', 'Parents / Guardians', 'Ministry of Education'],
    'healthcare':    ['Patients', 'Medical staff', 'Health authorities', 'Insurance providers'],
    'institutional': ['Government agencies', 'Civil servants', 'Citizens', 'Policy makers'],
    'leisure':       ['Residents', 'Recreation facility operators', 'Parks department', 'Community groups'],
    'religious':     ['Congregation members', 'Religious organizations', 'Cultural heritage bodies'],
    'transport':     ['Daily commuters', 'Transport operators', 'Traffic engineers', 'Logistics companies'],
    'mixed_use':     ['Residents & businesses (mixed)', 'Mixed-use developers', 'Urban design authorities'],
    'park':          ['Residents', 'Parks department', 'Environmental NGOs', 'Tourists'],
    'unknown':       ['General public', 'Urban planners'],
}

# ══════════════════════════════════════════════════════════════════
# COORDINATE CONVERSION  (WGS84 ↔ local Cartesian)
# Reference: Snyder (1987) "Map Projections—A Working Manual"
# ══════════════════════════════════════════════════════════════════

_M_PER_DEG_LAT = 111320.0  # metres per degree latitude (equatorial approx)


def latlon_to_pt3d(lat, lon, ref_lat, ref_lon, z=0.0):
    y = (lat - ref_lat) * _M_PER_DEG_LAT
    x = (lon - ref_lon) * _M_PER_DEG_LAT * math.cos(math.radians(ref_lat))
    return rg.Point3d(x, y, z)


def pt3d_to_latlon(pt, ref_lat, ref_lon):
    lat = ref_lat + pt.Y / _M_PER_DEG_LAT
    lon = ref_lon + pt.X / (_M_PER_DEG_LAT * math.cos(math.radians(ref_lat)))
    return lat, lon


def boundary_to_bbox(curve, ref_lat, ref_lon, buffer_m=50.0):
    """Return (min_lat, min_lon, max_lat, max_lon) with optional buffer."""
    bb = curve.GetBoundingBox(True)
    buf_deg = buffer_m / _M_PER_DEG_LAT
    mn_lat, mn_lon = pt3d_to_latlon(bb.Min, ref_lat, ref_lon)
    mx_lat, mx_lon = pt3d_to_latlon(bb.Max, ref_lat, ref_lon)
    return mn_lat - buf_deg, mn_lon - buf_deg, mx_lat + buf_deg, mx_lon + buf_deg


# ══════════════════════════════════════════════════════════════════
# OVERPASS API QUERY
# Comprehensive query: buildings, roads, landuse, leisure, POIs
# ══════════════════════════════════════════════════════════════════

def fetch_osm(mn_lat, mn_lon, mx_lat, mx_lon):
    bbox = "{},{},{},{}".format(mn_lat, mn_lon, mx_lat, mx_lon)
    query = (
        "[out:json][timeout:90];\n"
        "(\n"
        # Roads & paths
        "  way[\"highway\"]({0});\n"
        # Buildings
        "  way[\"building\"]({0});\n"
        # Land use polygons
        "  way[\"landuse\"]({0});\n"
        "  way[\"leisure\"]({0});\n"
        "  way[\"natural\"][\"natural\"~\"wood|forest|water|wetland|grass|scrub|beach\"]({0});\n"
        "  way[\"amenity\"][\"amenity\"~\"park|school|hospital|university|parking\"]({0});\n"
        # POI nodes
        "  node[\"amenity\"]({0});\n"
        "  node[\"shop\"]({0});\n"
        "  node[\"tourism\"]({0});\n"
        "  node[\"leisure\"]({0});\n"
        "  node[\"office\"]({0});\n"
        "  node[\"historic\"]({0});\n"
        "  node[\"public_transport\"]({0});\n"
        ");\n"
        "out body;\n"
        ">;\n"
        "out skel qt;"
    ).format(bbox)

    url = "https://overpass-api.de/api/interpreter"
    payload = query.encode("utf-8")
    req = urllib2.Request(url, data=payload)
    req.add_header("User-Agent", "GrasshopperUrbanAnalysis/2.0 (Rhino Python; academic research)")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")

    try:
        resp = urllib2.urlopen(req, timeout=90)
        raw = resp.read()
        return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except Exception as exc:
        raise RuntimeError("Overpass fetch failed: {}".format(exc))


# ══════════════════════════════════════════════════════════════════
# BUILDING CLASSIFICATION & HEIGHT
# Theory: Lynch (1960) five-element model + APA LBCS
# ══════════════════════════════════════════════════════════════════

def classify_building(tags):
    b   = tags.get("building", "yes")
    am  = tags.get("amenity", "")
    sh  = tags.get("shop", "")
    to  = tags.get("tourism", "")
    of  = tags.get("office", "")

    residential = {"apartments", "residential", "house", "detached",
                   "semidetached_house", "terrace", "dormitory", "bungalow",
                   "cottage", "villa", "townhouse", "static_caravan"}
    commercial  = {"commercial", "hotel", "hostel", "office", "supermarket",
                   "kiosk", "bank"}
    industrial  = {"industrial", "warehouse", "factory", "manufacture",
                   "storage_tank", "hangar", "shed", "digester"}
    education   = {"school", "university", "college", "kindergarten"}
    healthcare  = {"hospital", "clinic", "pharmacy"}
    religious   = {"church", "cathedral", "mosque", "temple",
                   "synagogue", "chapel", "shrine"}
    government  = {"government", "civic", "public"}
    transport   = {"train_station", "bus_station", "ferry_terminal",
                   "transportation"}

    if b in residential: return "residential"
    if b in commercial or of or to in ("hotel", "hostel", "guest_house", "motel"): return "commercial"
    if sh:               return "retail"
    if b in industrial:  return "industrial"
    if b in education or am in ("school", "university", "college", "library"): return "education"
    if b in healthcare or am in ("hospital", "clinic", "doctors"): return "healthcare"
    if b in religious or am == "place_of_worship": return "religious"
    if b in government or am in ("townhall", "police", "fire_station", "courthouse"): return "institutional"
    if b in transport or am in ("bus_station",): return "transport"
    if b == "retail" or am == "marketplace": return "retail"
    # Mixed-use heuristic: unlabelled tall structures
    try:
        if int(tags.get("building:levels", tags.get("levels", 0))) > 5:
            return "mixed_use"
    except (ValueError, TypeError):
        pass
    return "unknown"


def estimate_height(tags, floor_h):
    """
    Height priority: explicit 'height' tag > 'building:levels' > 'levels' > type default.
    Floor height default 3.2 m follows Taiwan Building Act Article 164.
    """
    for key in ("height", "building:height"):
        if key in tags:
            try:
                return float(str(tags[key]).replace("m", "").strip())
            except (ValueError, TypeError):
                pass
    for key in ("building:levels", "levels"):
        if key in tags:
            try:
                return float(tags[key]) * floor_h
            except (ValueError, TypeError):
                pass
    type_defaults = {
        "house": 6.4,       "detached": 6.4,    "bungalow": 3.5,
        "apartments": 15.0, "commercial": 9.6,  "retail": 4.8,
        "industrial": 8.0,  "warehouse": 7.0,   "school": 9.6,
        "hospital": 15.0,   "church": 14.0,     "shed": 3.0,
    }
    return type_defaults.get(tags.get("building", "yes"), floor_h * 2)


# ══════════════════════════════════════════════════════════════════
# POI CLASSIFICATION
# ══════════════════════════════════════════════════════════════════

def classify_poi(tags):
    am  = tags.get("amenity", "")
    sh  = tags.get("shop", "")
    to  = tags.get("tourism", "")
    le  = tags.get("leisure", "")
    of  = tags.get("office", "")
    pt  = tags.get("public_transport", "")

    if am in AMENITY_TO_CATEGORY:
        return AMENITY_TO_CATEGORY[am]
    if sh:  return "shop"
    if to:  return "tourism"
    if le:  return "leisure"
    if of:  return "office"
    if pt:  return "transport"
    return "other"


# ══════════════════════════════════════════════════════════════════
# GEOMETRY UTILITIES
# ══════════════════════════════════════════════════════════════════

def make_closed_curve(pts):
    """Build closed NurbsCurve from a list of Point3d."""
    if len(pts) < 3:
        return None
    p = list(pts)
    if p[0].DistanceTo(p[-1]) > 0.001:
        p.append(p[0])
    return rg.Polyline(p).ToNurbsCurve()


def extrude_to_brep(base_curve, height):
    """
    Extrude a planar base curve vertically to a capped solid Brep.
    Uses rg.Extrusion for performance; falls back to surface method.
    """
    if base_curve is None:
        return None
    height = abs(height)
    if height < 0.001:
        height = 0.001

    # rg.Extrusion.Create 的擠出方向由曲線平面法向量決定。
    # OSM 建物節點可能為順時針 (CW) → 法向量指 -Z → 擠出往下。
    # 偵測方向後強制轉為逆時針 (CCW) 使法向量對齊 +Z。
    crv = base_curve
    try:
        ori = crv.ClosedCurveOrientation(rg.Vector3d.ZAxis)
        if ori == rg.CurveOrientation.Clockwise:
            crv = crv.DuplicateCurve()
            crv.Reverse()
    except Exception:
        pass

    try:
        ext = rg.Extrusion.Create(crv, height, True)
        if ext:
            return ext.ToBrep(True)
    except Exception:
        pass
    try:
        srf = rg.Surface.CreateExtrusion(crv, rg.Vector3d(0, 0, height))
        if srf:
            b = srf.ToBrep()
            b.Faces.SplitKinkyFaces(0.0, True)
            return b
    except Exception:
        pass
    return None


def shoelace_area(pts):
    """2-D polygon area via Shoelace formula (Gauss 1795)."""
    n = len(pts)
    if n < 3:
        return 0.0
    a = 0.0
    for i in range(n):
        j = (i + 1) % n
        a += pts[i].X * pts[j].Y - pts[j].X * pts[i].Y
    return abs(a) * 0.5


def point_inside_boundary(pt, curve):
    """Containment test on World XY plane."""
    flat = rg.Point3d(pt.X, pt.Y, 0.0)
    result = curve.Contains(flat, rg.Plane.WorldXY, 0.1)
    return result == rg.PointContainment.Inside


# ══════════════════════════════════════════════════════════════════
# SPACE SYNTAX  —  Node-degree integration proxy
# Theory: Hillier & Hanson (1984) "The Social Logic of Space"
# Full axial analysis requires dedicated software (DepthmapX);
# node-degree is an accepted proxy for local integration (Hillier 1996).
# ══════════════════════════════════════════════════════════════════

def build_node_degree(road_ways):
    """Count how many road segments share each node (= degree / connectivity)."""
    degree = {}
    for nids in road_ways:
        for nid in nids:
            degree[nid] = degree.get(nid, 0) + 1
    return degree


def segment_integration(nids, degree):
    """
    Mean node-degree along a road segment.
    High value → segment touches many other segments → high local integration.
    Normalised to [0, 1] range during reporting.
    """
    if not nids:
        return 0.0
    return sum(degree.get(n, 1) for n in nids) / len(nids)


# ══════════════════════════════════════════════════════════════════
# URBAN MORPHOLOGY METRICS
# Theory: Moudon (1997), Conzen (1960)
# BCR (Bebaungsgrad / Ground Space Index)
# FAR (Geschossflächenzahl / Floor Space Index)
# ══════════════════════════════════════════════════════════════════

def urban_morphology(boundary_crv, footprints, heights):
    mp = rg.AreaMassProperties.Compute(boundary_crv)
    site_m2 = mp.Area if mp else 1.0

    total_footprint = sum(footprints)
    total_floor_area = sum(f * h for f, h in zip(footprints, heights))
    avg_h = (sum(heights) / len(heights)) if heights else 0.0

    return {
        "site_area_m2":       site_m2,
        "building_count":     len(footprints),
        "total_footprint_m2": total_footprint,
        "BCR":                total_footprint / site_m2 if site_m2 > 0 else 0.0,
        "FAR":                total_floor_area / site_m2 if site_m2 > 0 else 0.0,
        "avg_height_m":       avg_h,
    }


# ══════════════════════════════════════════════════════════════════
# LANDUSE AREA CLASSIFICATION
# ══════════════════════════════════════════════════════════════════

_LANDUSE_TAG_MAP = {
    "residential": "residential",   "commercial": "commercial",
    "retail": "retail",             "industrial": "industrial",
    "education": "education",       "institutional": "institutional",
    "park": "park",                 "garden": "park",
    "recreation_ground": "leisure", "grass": "park",
    "meadow": "park",               "forest": "park",
    "wood": "park",                 "sports_centre": "leisure",
    "pitch": "leisure",             "playground": "leisure",
    "swimming_pool": "leisure",     "parking": "transport",
    "railway": "transport",         "basin": "park",
    "cemetery": "institutional",    "allotments": "leisure",
    "farmland": "unknown",          "water": "park",
    "wetland": "park",              "beach": "leisure",
    "scrub": "park",
}


def classify_area(tags):
    for key in ("landuse", "leisure", "natural", "amenity"):
        val = tags.get(key, "")
        if val in _LANDUSE_TAG_MAP:
            return _LANDUSE_TAG_MAP[val]
    return "unknown"


# ══════════════════════════════════════════════════════════════════
# STAKEHOLDER ANALYSIS
# Theory: Freeman (1984) — identify, map, prioritise stakeholders
# by land-use frequency as a proxy for influence/interest intensity
# ══════════════════════════════════════════════════════════════════

def stakeholder_analysis(lu_counts):
    """
    Aggregate stakeholder groups weighted by land-use count.
    Returns list of (stakeholder_label, weight) sorted by weight.
    """
    weights = {}
    for lu, cnt in lu_counts.items():
        for stakeholder in STAKEHOLDER_MAP.get(lu, ["General public"]):
            weights[stakeholder] = weights.get(stakeholder, 0) + cnt
    return sorted(weights.items(), key=lambda x: -x[1])


# ══════════════════════════════════════════════════════════════════
# HANSEN ACCESSIBILITY SCORING  (simplified)
# Theory: Hansen (1959) "How Accessibility Shapes Land Use"
# Score = Σ opportunities_j / distance_ij²  (gravity model)
# Here we use a binary 200 m threshold as a simplified proxy.
# ══════════════════════════════════════════════════════════════════

def poi_accessibility_scores(poi_points_list, threshold_m=200.0):
    """
    For each POI compute how many other POIs of any category
    fall within `threshold_m` metres (gravity potential proxy).
    Returns list of float scores, one per POI.
    """
    scores = []
    for i, pt_i in enumerate(poi_points_list):
        score = 0.0
        for j, pt_j in enumerate(poi_points_list):
            if i == j:
                continue
            d = pt_i.DistanceTo(pt_j)
            if 0 < d <= threshold_m:
                score += 1.0 / (d * d) * 10000.0
        scores.append(round(score, 3))
    return scores


# ══════════════════════════════════════════════════════════════════
# MAIN PIPELINE
# ══════════════════════════════════════════════════════════════════

# Initialise all GH outputs
building_breps      = []
building_colors     = []
building_meta       = []
road_curves         = []
road_colors         = []
road_meta           = []
poi_pts             = []
poi_colors          = []
poi_meta            = []
landuse_curves      = []
landuse_colors      = []
landuse_meta        = []
analysis_report     = "Waiting: connect boundary, origin_lat, origin_lon and set run=True"
stakeholder_report  = ""

if run and boundary is not None and origin_lat is not None and origin_lon is not None:
    try:
        ref_lat = float(origin_lat)
        ref_lon = float(origin_lon)
        fh      = float(floor_h) if (floor_h is not None) else 3.2

        # ── 1. Derive geographic bounding box ─────────────────────
        mn_lat, mn_lon, mx_lat, mx_lon = boundary_to_bbox(boundary, ref_lat, ref_lon)
        print("Querying OSM bbox: {:.5f},{:.5f} → {:.5f},{:.5f}".format(mn_lat, mn_lon, mx_lat, mx_lon))

        # ── 2. Fetch OSM ──────────────────────────────────────────
        osm = fetch_osm(mn_lat, mn_lon, mx_lat, mx_lon)
        print("OSM elements received: {}".format(len(osm.get("elements", []))))

        # ── 3. Build node lookup ──────────────────────────────────
        nodes = {}
        for el in osm["elements"]:
            if el["type"] == "node":
                nodes[el["id"]] = latlon_to_pt3d(el["lat"], el["lon"], ref_lat, ref_lon)

        # ── 4. POI nodes ──────────────────────────────────────────
        poi_pts_raw = []
        poi_cat_list = []
        for el in osm["elements"]:
            if el["type"] != "node":
                continue
            tags = el.get("tags", {})
            if not any(k in tags for k in ("amenity", "shop", "tourism",
                                            "leisure", "office", "historic",
                                            "public_transport")):
                continue
            pt = nodes.get(el["id"])
            if pt is None:
                pt = latlon_to_pt3d(el["lat"], el["lon"], ref_lat, ref_lon)
            if not point_inside_boundary(pt, boundary):
                continue
            cat = classify_poi(tags)
            poi_pts_raw.append(pt)
            poi_cat_list.append(cat)
            poi_pts.append(pt)
            poi_colors.append(POI_COLORS.get(cat, POI_COLORS["other"]))
            poi_meta.append(json.dumps({
                "category": cat,
                "name":     tags.get("name", ""),
                "amenity":  tags.get("amenity", ""),
                "shop":     tags.get("shop", ""),
                "tourism":  tags.get("tourism", ""),
            }, ensure_ascii=False))

        # ── 5. Collect road topology for Space Syntax ─────────────
        road_node_lists = [
            el.get("nodes", [])
            for el in osm["elements"]
            if el["type"] == "way" and "highway" in el.get("tags", {})
        ]
        node_degree = build_node_degree(road_node_lists)
        max_degree  = max(node_degree.values()) if node_degree else 1

        # ── 6. Process all Ways ───────────────────────────────────
        b_footprints = []
        b_heights    = []
        lu_counts    = {}
        skip_hw      = {"proposed", "construction", "bus_stop", "crossing",
                        "give_way", "stop", "traffic_signals", "turning_circle"}

        for el in osm["elements"]:
            if el["type"] != "way":
                continue
            tags = el.get("tags", {})
            nids = el.get("nodes", [])
            pts  = [nodes[n] for n in nids if n in nodes]

            if len(pts) < 2:
                continue

            # ─ ROADS ─
            if "highway" in tags:
                hw = tags.get("highway", "unclassified")
                if hw in skip_hw:
                    continue
                # Boundary check: sample a few nodes (not just centroid)
                step = max(1, len(pts) // 6)
                if not any(point_inside_boundary(p, boundary) for p in pts[::step]):
                    continue

                integ_raw   = segment_integration(nids, node_degree)
                integ_norm  = round(integ_raw / max_degree, 3) if max_degree > 0 else 0

                crv   = rg.Polyline(pts).ToNurbsCurve()
                color = HIGHWAY_COLORS.get(hw, HIGHWAY_COLORS.get("unclassified"))
                road_curves.append(crv)
                road_colors.append(color)
                road_meta.append(json.dumps({
                    "highway":        hw,
                    "name":           tags.get("name", ""),
                    "maxspeed":       tags.get("maxspeed", ""),
                    "lanes":          tags.get("lanes", ""),
                    "oneway":         tags.get("oneway", "no"),
                    "surface":        tags.get("surface", ""),
                    "integration":    integ_norm,
                    "note": "integration: Space Syntax local connectivity proxy (Hillier 1984)",
                }, ensure_ascii=False))

            # ─ BUILDINGS ─
            elif "building" in tags:
                if len(pts) < 3:
                    continue
                cx = sum(p.X for p in pts) / len(pts)
                cy = sum(p.Y for p in pts) / len(pts)
                centroid = rg.Point3d(cx, cy, 0)
                if not point_inside_boundary(centroid, boundary):
                    continue

                lu       = classify_building(tags)
                height   = estimate_height(tags, fh)
                flat_pts = [rg.Point3d(p.X, p.Y, 0.0) for p in pts]
                footarea = shoelace_area(flat_pts)
                base_crv = make_closed_curve(flat_pts)
                brep     = extrude_to_brep(base_crv, height)

                b_footprints.append(footarea)
                b_heights.append(height)
                lu_counts[lu] = lu_counts.get(lu, 0) + 1

                building_breps.append(brep if brep is not None else base_crv)
                building_colors.append(LAND_USE_COLORS.get(lu, LAND_USE_COLORS["unknown"]))
                building_meta.append(json.dumps({
                    "land_use":     lu,
                    "height_m":     round(height, 1),
                    "footprint_m2": round(footarea, 1),
                    "name":         tags.get("name", ""),
                    "levels":       tags.get("building:levels", tags.get("levels", "")),
                    "addr_street":  tags.get("addr:street", ""),
                    "addr_housen":  tags.get("addr:housenumber", ""),
                    "building_tag": tags.get("building", "yes"),
                }, ensure_ascii=False))

            # ─ LANDUSE / LEISURE / NATURAL AREAS ─
            elif any(k in tags for k in ("landuse", "leisure", "natural", "amenity")):
                if len(pts) < 3:
                    continue
                cx = sum(p.X for p in pts) / len(pts)
                cy = sum(p.Y for p in pts) / len(pts)
                if not point_inside_boundary(rg.Point3d(cx, cy, 0), boundary):
                    continue
                lu   = classify_area(tags)
                flat = [rg.Point3d(p.X, p.Y, 0.0) for p in pts]
                crv  = make_closed_curve(flat)
                if crv is None:
                    continue
                landuse_curves.append(crv)
                landuse_colors.append(LAND_USE_COLORS.get(lu, LAND_USE_COLORS["unknown"]))
                raw_tag = (tags.get("landuse") or tags.get("leisure") or
                           tags.get("natural") or tags.get("amenity", ""))
                landuse_meta.append(json.dumps({
                    "category":  lu,
                    "osm_tag":   raw_tag,
                    "name":      tags.get("name", ""),
                    "area_m2":   round(shoelace_area(flat), 1),
                }, ensure_ascii=False))

        # ── 6b. Build DataTrees grouped by land use ───────────────
        # Branch order = LAND_USE_ORDER; index shared with downstream components.
        # Theory: structured data streams per Lynch (1960) use-type zones.
        if _GH_DATATREE:
            building_tree       = DataTree[object]()
            building_color_tree = DataTree[object]()
            building_meta_tree  = DataTree[object]()
            _lu_groups = {lu: [] for lu in LAND_USE_ORDER}
            for _i, _ms in enumerate(building_meta):
                _lu = json.loads(_ms).get("land_use", "unknown")
                _lu_groups.setdefault(_lu, []).append(_i)
            for _bi, _lu in enumerate(LAND_USE_ORDER):
                _p = GH_Path(_bi)
                for _i in _lu_groups.get(_lu, []):
                    building_tree.Add(building_breps[_i], _p)
                    building_color_tree.Add(building_colors[_i], _p)
                    building_meta_tree.Add(building_meta[_i], _p)
            lu_keys = list(LAND_USE_ORDER)

        # ── 7. Hansen accessibility scores ───────────────────────
        acc_scores = poi_accessibility_scores(poi_pts)
        # Append accessibility score into existing poi_meta entries
        for i, score in enumerate(acc_scores):
            d = json.loads(poi_meta[i])
            d["accessibility_score"] = score
            d["note"] = "Hansen (1959) gravity proximity score"
            poi_meta[i] = json.dumps(d, ensure_ascii=False)

        # ── 8. Urban morphology metrics ───────────────────────────
        morph = urban_morphology(boundary, b_footprints, b_heights)

        # ── 9. Road network summary ───────────────────────────────
        hw_counts = {}
        integ_by_hw = {}
        for rm in road_meta:
            d  = json.loads(rm)
            hw = d["highway"]
            hw_counts[hw] = hw_counts.get(hw, 0) + 1
            integ_by_hw.setdefault(hw, []).append(d["integration"])
        hw_avg_integ = {
            hw: sum(vals) / len(vals)
            for hw, vals in integ_by_hw.items()
        }

        # ── 10. Stakeholder analysis ──────────────────────────────
        stakeholders = stakeholder_analysis(lu_counts)

        # ── 11. POI category summary ──────────────────────────────
        poi_cat_counts = {}
        for pm in poi_meta:
            c = json.loads(pm)["category"]
            poi_cat_counts[c] = poi_cat_counts.get(c, 0) + 1

        # ── 12. Build text reports ────────────────────────────────
        total_buildings = sum(lu_counts.values()) or 1

        report_lines = [
            "╔══════════════════════════════════════════════════╗",
            "║        URBAN GEOSPATIAL ANALYSIS REPORT         ║",
            "╚══════════════════════════════════════════════════╝",
            "",
            "── URBAN MORPHOLOGY  [Moudon 1997 / Conzen 1960] ──",
            "  Site area          : {:>10,.0f} m²  ({:.3f} ha)".format(
                morph["site_area_m2"], morph["site_area_m2"] / 10000),
            "  Building count     : {:>10d}".format(morph["building_count"]),
            "  Total footprint    : {:>10,.0f} m²".format(morph["total_footprint_m2"]),
            "  BCR (coverage)     : {:>10.1%}  [ref: <60% urban residential]".format(morph["BCR"]),
            "  FAR (floor-area R) : {:>10.2f}  [ref: 1.5–4.0 urban mixed]".format(morph["FAR"]),
            "  Avg building height: {:>10.1f} m".format(morph["avg_height_m"]),
            "",
            "── LAND USE MIX  [Lynch 1960 / APA LBCS] ──",
        ]
        for lu, cnt in sorted(lu_counts.items(), key=lambda x: -x[1]):
            pct = cnt / total_buildings * 100
            bar = "#" * int(pct / 2)
            report_lines.append("  {:15s}: {:4d} ({:5.1f}%)  {}".format(lu, cnt, pct, bar))

        report_lines += [
            "",
            "── ROAD NETWORK  [Space Syntax — Hillier & Hanson 1984] ──",
            "  Total road segments: {}".format(len(road_curves)),
            "  (integration = normalised node-degree proxy for local integration)",
        ]
        for hw, cnt in sorted(hw_counts.items(), key=lambda x: -x[1]):
            avg_i = hw_avg_integ.get(hw, 0)
            report_lines.append("  {:15s}: {:4d} segs  avg integration {:.3f}".format(hw, cnt, avg_i))

        report_lines += [
            "",
            "── POINTS OF INTEREST  [Hansen 1959 accessibility] ──",
            "  Total POIs: {}".format(len(poi_pts)),
        ]
        for cat, cnt in sorted(poi_cat_counts.items(), key=lambda x: -x[1]):
            report_lines.append("  {:15s}: {}".format(cat, cnt))

        if acc_scores:
            report_lines.append("  Mean accessibility score: {:.3f}".format(
                sum(acc_scores) / len(acc_scores)))

        report_lines += [
            "",
            "── LANDUSE AREAS ──",
            "  Total areas: {}".format(len(landuse_curves)),
        ]
        lu_area_counts = {}
        for lm in landuse_meta:
            d = json.loads(lm)
            lu_area_counts[d["category"]] = lu_area_counts.get(d["category"], 0) + 1
        for lu, cnt in sorted(lu_area_counts.items(), key=lambda x: -x[1]):
            report_lines.append("  {:15s}: {}".format(lu, cnt))

        analysis_report = "\n".join(report_lines)

        # ── Stakeholder report ────────────────────────────────────
        s_lines = [
            "╔══════════════════════════════════════════════════╗",
            "║           STAKEHOLDER ANALYSIS REPORT           ║",
            "╚══════════════════════════════════════════════════╝",
            "Theory: Freeman (1984) Strategic Management: A Stakeholder Approach",
            "        Applied to urban land use composition",
            "",
            "Stakeholder groups (ranked by land-use frequency weight):",
        ]
        for stakeholder, weight in stakeholders[:18]:
            bar = "█" * min(weight, 30)
            s_lines.append("  [{:3d}] {:40s} {}".format(weight, stakeholder, bar))

        s_lines += [
            "",
            "Land use → primary stakeholders mapping:",
        ]
        for lu, cnt in sorted(lu_counts.items(), key=lambda x: -x[1]):
            primary = ", ".join(STAKEHOLDER_MAP.get(lu, ["General public"])[:2])
            s_lines.append("  {:15s} ({:3d} bldg) → {}".format(lu, cnt, primary))

        s_lines += [
            "",
            "Interpretation notes:",
            "  • High residential weight → prioritise resident participation in planning",
            "  • High commercial weight  → business association engagement critical",
            "  • Mixed-use areas         → multi-stakeholder coordination needed",
            "  • Transport nodes         → commuter & operator interests must align",
        ]
        stakeholder_report = "\n".join(s_lines)

        print("✓ Analysis complete.")
        print("  Buildings: {}  Roads: {}  POIs: {}  Areas: {}".format(
            len(building_breps), len(road_curves), len(poi_pts), len(landuse_curves)))
        print(analysis_report)

    except Exception as exc:
        import traceback
        msg = "ERROR: {}\n{}".format(exc, traceback.format_exc())
        analysis_report = msg
        print(msg)
