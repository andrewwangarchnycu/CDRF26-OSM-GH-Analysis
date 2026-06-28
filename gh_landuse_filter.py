"""
GH Component: Land Use Filter / Splitter
=========================================
Splits the building DataTree from osm-gh into per-category flat lists
so each land-use type can be wired to its own downstream pipeline.

Theory:
  Lynch (1960) "Image of the City" — districts as coherent land-use zones
  APA Land-Based Classification Standards (LBCS, 2001) — standard categories

GH INPUTS:
  building_tree       DataTree  from osm-gh building_tree output
  building_color_tree DataTree  from osm-gh building_color_tree output
  building_meta_tree  DataTree  from osm-gh building_meta_tree output
  lu_keys             list[str] from osm-gh lu_keys output
  filter_use          str       comma-separated land-use keys to extract
                                (empty = return ALL branches as separate lists)

GH OUTPUTS:
  out_breps   list  building Breps for requested land-use(s)
  out_colors  list  matching colors
  out_meta    list  matching JSON metadata strings
  out_labels  list  land-use label per item (for GH legend / panel)
  summary     str   count summary per category
"""

import json

try:
    from Grasshopper import DataTree          # noqa: F401
    from Grasshopper.Kernel.Data import GH_Path  # noqa: F401
except ImportError:
    pass

# ── GH input stubs ────────────────────────────────────────────────
if "building_tree"       not in dir(): building_tree       = None   # noqa: E701
if "building_color_tree" not in dir(): building_color_tree = None   # noqa: E701
if "building_meta_tree"  not in dir(): building_meta_tree  = None   # noqa: E701
if "lu_keys"             not in dir(): lu_keys             = []     # noqa: E701
if "filter_use"          not in dir(): filter_use          = ""     # noqa: E701

# ── Canonical branch order (must match osm-gh LAND_USE_ORDER) ─────
LAND_USE_ORDER = [
    "residential", "commercial", "retail", "industrial",
    "institutional", "education", "healthcare", "religious",
    "transport", "leisure", "park", "mixed_use", "unknown",
]

# ── Initialise outputs ────────────────────────────────────────────
out_breps  = []
out_colors = []
out_meta   = []
out_labels = []
summary    = "Connect building_tree, building_color_tree, building_meta_tree, lu_keys from osm-gh."

# ── Parse requested categories ────────────────────────────────────
if filter_use:
    requested = [s.strip().lower() for s in str(filter_use).split(",") if s.strip()]
else:
    requested = list(LAND_USE_ORDER)

# ── Extract from DataTree ─────────────────────────────────────────
if building_tree is not None and lu_keys:
    _key_list = list(lu_keys) if lu_keys else LAND_USE_ORDER
    _counts   = {}

    for _lu in requested:
        if _lu not in _key_list:
            continue
        _branch_idx = _key_list.index(_lu)
        _path       = GH_Path(_branch_idx)

        _breps  = list(building_tree.Branch(_path))
        _colors = list(building_color_tree.Branch(_path)) if building_color_tree else []
        _metas  = list(building_meta_tree.Branch(_path)) if building_meta_tree else []

        for _i, _b in enumerate(_breps):
            out_breps.append(_b)
            out_colors.append(_colors[_i] if _i < len(_colors) else None)
            out_meta.append(_metas[_i]    if _i < len(_metas)  else "{}")
            out_labels.append(_lu)

        _counts[_lu] = len(_breps)

    # ── Summary ───────────────────────────────────────────────────
    lines = [
        "=== LAND USE FILTER SUMMARY ===",
        "Theory: Lynch (1960) Image of the City — district classification",
        "",
        "Requested: {}".format(", ".join(requested)),
        "Total extracted: {} buildings".format(len(out_breps)),
        "",
    ]
    for _lu in requested:
        cnt = _counts.get(_lu, 0)
        bar = "#" * min(cnt, 40)
        lines.append("  {:15s}: {:4d}  {}".format(_lu, cnt, bar))

    summary = "\n".join(lines)
    print(summary)
