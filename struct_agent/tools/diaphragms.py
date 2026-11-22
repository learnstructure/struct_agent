"""
Deterministic ASCE 7-22 §12.3.1.2 and Table 12.3-1 rigid diaphragm eligibility
checker and floor diaphragm generator for 3D building frame models.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from struct_core import AppliedDefault, Diaphragm, StructuralModel, node_elevation

_RIGID_SLAB_TYPES = frozenset({
    "concrete_slab",
    "concrete",
    "cast_in_place_concrete",
    "post_tensioned_concrete",
    "precast_concrete_topped",
    "concrete_filled_metal_deck",
    "composite_deck",
})

_NON_RIGID_SLAB_TYPES = frozenset({
    "untopped_metal_deck",
    "metal_deck",
    "steel_deck",
    "wood",
    "wood_panel",
    "timber",
    "none",
})

_CLAUSE = "ASCE 7-22 §12.3.1.2 / Table 12.3-1"


@dataclass
class RigidDiaphragmEligibility:
    """Result of evaluating ASCE 7-22 §12.3.1.2 rigid diaphragm conditions."""

    conditions: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    max_span_to_depth: Optional[float] = None
    max_opening_ratio: Optional[float] = None
    max_story_area_change: Optional[float] = None
    clause: str = _CLAUSE

    @property
    def failed_conditions(self) -> List[str]:
        return [k for k, v in self.conditions.items() if v.get("status") == "fail"]

    @property
    def undetermined_conditions(self) -> List[str]:
        return [k for k, v in self.conditions.items() if v.get("status") == "undetermined"]

    @property
    def eligible(self) -> bool:
        return bool(self.conditions) and all(v.get("status") == "pass" for v in self.conditions.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "clause": self.clause,
            "eligible": self.eligible,
            "failed_conditions": self.failed_conditions,
            "undetermined_conditions": self.undetermined_conditions,
            "max_span_to_depth": self.max_span_to_depth,
            "max_opening_ratio": self.max_opening_ratio,
            "max_story_area_change": self.max_story_area_change,
            "conditions": self.conditions,
        }


def _normalize_slab_type(slab_type: Optional[str]) -> Optional[str]:
    if slab_type is None:
        return None
    norm = str(slab_type).strip().lower().replace("-", "_").replace(" ", "_")
    return norm or None


def _base_elevation(model: StructuralModel) -> float:
    explicit = getattr(model, "base_elevation", None)
    if explicit is not None:
        return float(explicit)
    nodes = getattr(model, "nodes", None) or []
    by_id = {n.id: n for n in nodes}
    sup_z = [float(node_elevation(model, by_id[s.node_id])) for s in (getattr(model, "supports", None) or []) if s.node_id in by_id]
    if sup_z:
        return min(sup_z)
    if nodes:
        return min(float(node_elevation(model, n)) for n in nodes)
    return 0.0


def _elevated_floors(model: StructuralModel) -> List[Tuple[str, float, List[Any]]]:
    """Return ``[(story_name, z, floor_nodes)]`` ordered bottom-to-top for elevated levels with >= 2 nodes."""
    base_z = _base_elevation(model)
    nodes = getattr(model, "nodes", None) or []
    elevated = [n for n in nodes if float(node_elevation(model, n)) > base_z + 1e-4]
    if not elevated:
        return []

    stories = sorted(getattr(model, "stories", None) or [], key=lambda s: float(s.elevation))
    story_buckets: List[Tuple[str, float, List[Any]]] = [
        (str(st.name), float(st.elevation), [])
        for st in stories
        if float(st.elevation) > base_z + 1e-4
    ]
    extra_clusters: List[Tuple[float, List[Any]]] = []

    for n in elevated:
        z = float(node_elevation(model, n))
        matched = False
        for _, sz, bucket in story_buckets:
            if abs(z - sz) <= 1e-4:
                bucket.append(n)
                matched = True
                break
        if matched:
            continue
        for cz, bucket in extra_clusters:
            if abs(z - cz) <= 1e-4:
                bucket.append(n)
                matched = True
                break
        if not matched:
            extra_clusters.append((z, [n]))

    all_floors: List[Tuple[str, float, List[Any]]] = [
        (name, sz, bucket) for name, sz, bucket in story_buckets if len(bucket) >= 2
    ]
    for idx, (cz, bucket) in enumerate(sorted(extra_clusters, key=lambda item: item[0]), start=1):
        if len(bucket) >= 2:
            all_floors.append((f"Level_{idx}", cz, bucket))
    all_floors.sort(key=lambda item: item[1])
    return all_floors


def _cluster_coords(vals: Sequence[float], tol: float = 1e-4) -> List[float]:
    ordered = sorted(vals)
    unique: List[float] = []
    for v in ordered:
        if not unique or abs(v - unique[-1]) > tol:
            unique.append(v)
    return unique


def _coord_index(val: float, grid: Sequence[float], tol: float = 1e-4) -> int:
    for idx, g in enumerate(grid):
        if abs(val - g) <= tol:
            return idx
    raise ValueError(f"Coordinate {val} did not match any grid coordinate within {tol}.")


def _check_floor_plan_grid(
    floor_nodes: Sequence[Any],
    floor_elems: Sequence[Any],
) -> Dict[str, Any]:
    """Inspect one elevated floor grid for span-to-depth, Type 2 corners, and Type 3 openings/area."""
    xs = _cluster_coords([float(n.x) for n in floor_nodes])
    ys = _cluster_coords([float(n.y) for n in floor_nodes])
    nx, ny = len(xs), len(ys)
    l_x = xs[-1] - xs[0] if nx >= 2 else 0.0
    l_y = ys[-1] - ys[0] if ny >= 2 else 0.0
    if l_x <= 1e-9 or l_y <= 1e-9:
        return {
            "degenerate": True,
            "span_to_depth": None,
            "type2_status": "fail",
            "type2_detail": f"Floor has zero plan width or depth (Lx={l_x:.4g}, Ly={l_y:.4g}).",
            "framed_open_ratio": 0.0,
            "enclosed_area": 0.0,
        }

    occ = [[False] * ny for _ in range(nx)]
    node_idx: Dict[Any, Tuple[int, int]] = {}
    for n in floor_nodes:
        ix = _coord_index(float(n.x), xs)
        iy = _coord_index(float(n.y), ys)
        occ[ix][iy] = True
        node_idx[n.id] = (ix, iy)

    ratio = max(l_x, l_y) / min(l_x, l_y)
    gross_box_area = l_x * l_y

    # Check if nodes actually sit on the orthogonal grid intersections; track missing corner/interior points.
    missing = [(ix, iy) for ix in range(nx) for iy in range(ny) if not occ[ix][iy]]
    corner_covered: set[Tuple[int, int]] = set()
    corner_fail_msgs: List[str] = []

    if missing:
        corners = [
            ("south-west", range(0, nx), range(0, ny)),
            ("south-east", range(nx - 1, -1, -1), range(0, ny)),
            ("north-west", range(0, nx), range(ny - 1, -1, -1)),
            ("north-east", range(nx - 1, -1, -1), range(ny - 1, -1, -1)),
        ]
        for label, x_seq, y_seq in corners:
            x_list = list(x_seq)
            y_list = list(y_seq)
            if occ[x_list[0]][y_list[0]]:
                continue
            # Pareto-maximal empty axis-aligned rectangles anchored at this outer corner
            max_kx = nx
            for ky in range(1, ny + 1):
                iy_cur = y_list[ky - 1]
                kx_here = 0
                while kx_here < max_kx and not occ[x_list[kx_here]][iy_cur]:
                    kx_here += 1
                if kx_here == 0:
                    break
                max_kx = kx_here
                # Only treat an interior-bounding notch (doesn't swallow the whole edge) as a corner notch
                if kx_here < nx and ky < ny:
                    for ax in range(kx_here):
                        corner_covered.add((x_list[ax], iy_cur))
                    p_x = abs(xs[x_list[0]] - xs[x_list[kx_here]])
                    p_y = abs(ys[y_list[0]] - ys[y_list[ky]])
                    if (p_x / l_x > 0.20 + 1e-9) and (p_y / l_y > 0.20 + 1e-9):
                        corner_fail_msgs.append(
                            f"{label} reentrant corner projections ({p_x:.4g}/{l_x:.4g}={p_x/l_x:.1%}, "
                            f"{p_y:.4g}/{l_y:.4g}={p_y/l_y:.1%}) both exceed 20% (Table 12.3-1 Type 2)"
                        )

    uncovered_missing = [pt for pt in missing if pt not in corner_covered]
    boundary_uncovered = [
        (ix, iy) for ix, iy in uncovered_missing if ix in (0, nx - 1) or iy in (0, ny - 1)
    ]
    interior_missing = {
        (ix, iy) for ix, iy in uncovered_missing if 0 < ix < nx - 1 and 0 < iy < ny - 1
    }

    # Perimeter non-corner notch (e.g., U-notch on one edge) also creates reentrant corners
    type2_status = "pass"
    type2_detail = "Rectangular or corner-stepped plan complies with Type 2 (< 20% projections)."
    if corner_fail_msgs:
        type2_status = "fail"
        type2_detail = "; ".join(corner_fail_msgs)
    elif boundary_uncovered:
        # Check contiguous missing pockets on each boundary edge
        xs_b = {ix for ix, _ in boundary_uncovered}
        ys_b = {iy for _, iy in boundary_uncovered}
        min_ix, max_ix = min(xs_b), max(xs_b)
        min_iy, max_iy = min(ys_b), max(ys_b)
        x_lo = xs[max(0, min_ix - 1)]
        x_hi = xs[min(nx - 1, max_ix + 1)]
        y_lo = ys[max(0, min_iy - 1)]
        y_hi = ys[min(ny - 1, max_iy + 1)]
        p_x = x_hi - x_lo
        p_y = y_hi - y_lo
        if (p_x / l_x > 0.20 + 1e-9) and (p_y / l_y > 0.20 + 1e-9):
            type2_status = "fail"
            type2_detail = (
                f"Perimeter notch projections ({p_x:.4g}/{l_x:.4g}={p_x/l_x:.1%}, "
                f"{p_y:.4g}/{l_y:.4g}={p_y/l_y:.1%}) exceed 20% (Table 12.3-1 Type 2)."
            )
        else:
            type2_status = "undetermined"
            type2_detail = (
                f"Irregular perimeter grid absence at {(boundary_uncovered[:4])} could not be classified "
                f"unambiguously under Table 12.3-1 Type 2."
            )

    # Cell classification for enclosed plan area and framed cutouts (Type 3)
    horiz_edges: set[Tuple[Tuple[int, int], Tuple[int, int]]] = set()
    for el in floor_elems:
        if el.start_node in node_idx and el.end_node in node_idx:
            p1, p2 = node_idx[el.start_node], node_idx[el.end_node]
            if p1 != p2:
                horiz_edges.add((min(p1, p2), max(p1, p2)))

    # Walk adjacent grid edges along a segment to see if continuous framing exists across (p_a, p_b)
    def _has_line(p_a: Tuple[int, int], p_b: Tuple[int, int]) -> bool:
        return (min(p_a, p_b), max(p_a, p_b)) in horiz_edges

    enclosed_cells_area = 0.0
    cutout_area = 0.0
    for ix in range(nx - 1):
        for iy in range(ny - 1):
            cell_area = (xs[ix + 1] - xs[ix]) * (ys[iy + 1] - ys[iy])
            c_pts = [(ix, iy), (ix + 1, iy), (ix + 1, iy + 1), (ix, iy + 1)]
            # Cell is outside enclosed plan polygon if any of its corners was carved out by a corner notch
            if any((not occ[px][py]) and (px, py) in corner_covered for px, py in c_pts):
                continue
            if any((px, py) in boundary_uncovered for px, py in c_pts):
                continue
            enclosed_cells_area += cell_area
            if any((px, py) in interior_missing for px, py in c_pts):
                cutout_area += cell_area
                continue
            if floor_elems and (
                not occ[ix][iy] or not occ[ix + 1][iy] or not occ[ix + 1][iy + 1] or not occ[ix][iy + 1]
            ):
                cutout_area += cell_area
                continue
            # Also check if a cell has ZERO framing beams around all 4 edges when horizontal beams are explicitly given
            if floor_elems:
                e_count = sum([
                    _has_line((ix, iy), (ix + 1, iy)),
                    _has_line((ix, iy + 1), (ix + 1, iy + 1)),
                    _has_line((ix, iy), (ix, iy + 1)),
                    _has_line((ix + 1, iy), (ix + 1, iy + 1)),
                ])
                if e_count == 0:
                    cutout_area += cell_area

    enclosed_area = enclosed_cells_area if enclosed_cells_area > 1e-12 else gross_box_area
    framed_open_ratio = cutout_area / enclosed_area if enclosed_area > 1e-12 else 0.0
    return {
        "degenerate": False,
        "span_to_depth": ratio,
        "type2_status": type2_status,
        "type2_detail": type2_detail,
        "framed_open_ratio": framed_open_ratio,
        "enclosed_area": enclosed_area,
    }


def _check_vertical_continuity_and_orthogonality(model: StructuralModel) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Evaluate Table 12.3-1 Type 4 (out-of-plane vertical offsets) and Type 5 (nonparallel system)."""
    nodes = {n.id: n for n in (getattr(model, "nodes", None) or [])}
    elems = list(getattr(model, "elements", None) or [])
    if not elems:
        return (
            {"status": "undetermined", "detail": "Model has no elements to check vertical element continuity (Type 4)."},
            {"status": "undetermined", "detail": "Model has no elements to check framing orthogonality (Type 5)."},
        )

    base_z = _base_elevation(model)
    vertical_cols: List[Tuple[float, float, float, float, Any]] = []
    inclined_cols: List[Any] = []
    skew_elems: List[Any] = []

    for el in elems:
        ni = nodes.get(el.start_node)
        nj = nodes.get(el.end_node)
        if ni is None or nj is None:
            continue
        dx = float(nj.x) - float(ni.x)
        dy = float(nj.y) - float(ni.y)
        zi = float(node_elevation(model, ni))
        zj = float(node_elevation(model, nj))
        dz = zj - zi
        l_xy = math.hypot(dx, dy)
        length = math.hypot(l_xy, dz)
        if length <= 1e-9:
            continue

        if abs(dz) > 1e-4:
            if l_xy <= 1e-4 * length:
                roll = float(getattr(el, "roll_angle", 0.0) or 0.0)
                rem = abs(roll) % 90.0
                if min(rem, 90.0 - rem) > 1e-3:
                    skew_elems.append(el.id)
                z_lo, z_hi = (zi, zj) if zi <= zj else (zj, zi)
                vertical_cols.append((round(float(ni.x), 4), round(float(ni.y), 4), round(z_lo, 4), round(z_hi, 4), el.id))
            else:
                inclined_cols.append(el.id)
                if abs(dy) > 1e-4 * l_xy and abs(dx) > 1e-4 * l_xy:
                    skew_elems.append(el.id)
        else:
            if l_xy > 1e-6 and abs(dy) > 1e-4 * l_xy and abs(dx) > 1e-4 * l_xy:
                skew_elems.append(el.id)

    # Type 4: Out-of-plane offset irregularity
    if not vertical_cols and not inclined_cols:
        type4 = {"status": "undetermined", "detail": "No vertical lateral-force-resisting elements found to verify continuity (Type 4)."}
    elif inclined_cols:
        type4 = {
            "status": "fail",
            "detail": f"Element(s) {inclined_cols[:6]} are sloped/offset between story elevations (Table 12.3-1 Type 4).",
        }
    else:
        col_tops = {(x, y, z_hi) for x, y, _, z_hi, _ in vertical_cols}
        discontinuous = [
            (eid, (x, y, z_lo))
            for x, y, z_lo, _, eid in vertical_cols
            if z_lo > base_z + 1e-4 and (x, y, z_lo) not in col_tops
        ]
        if discontinuous:
            sample = ", ".join(f"{eid} at {pt}" for eid, pt in discontinuous[:4])
            type4 = {
                "status": "fail",
                "detail": f"Vertical element(s) do not stack continuously to the base ({sample}; Table 12.3-1 Type 4).",
            }
        else:
            type4 = {
                "status": "pass",
                "detail": "All vertical framing columns stack continuously along identical (X, Y) lines without out-of-plane offsets.",
            }

    # Type 5: Nonparallel system irregularity
    if skew_elems:
        type5 = {
            "status": "fail",
            "detail": f"Nonparallel or skewed framing element(s) {skew_elems[:6]} are not aligned with orthogonal X/Y axes (Table 12.3-1 Type 5).",
        }
    else:
        type5 = {
            "status": "pass",
            "detail": "All horizontal beams/braces and column local axes align orthogonally with the global X and Y axes.",
        }

    return type4, type5


def check_rigid_diaphragm_eligibility(
    model: StructuralModel,
    *,
    slab_type: Optional[str] = None,
    diaphragm_opening_ratio: Optional[float] = None,
) -> RigidDiaphragmEligibility:
    """
    Evaluate ASCE 7-22 §12.3.1.2 and Table 12.3-1 conditions for idealizing 3D floor
    diaphragms as rigid:
      1. Concrete slabs or concrete-filled metal deck (`diaphragm_construction`)
      2. Floor span-to-depth ratio <= 3.0 (`span_to_depth_ratio`)
      3. No Table 12.3-1 Type 2 reentrant corner irregularity (`type_2_reentrant_corner`)
      4. No Table 12.3-1 Type 3 diaphragm discontinuity irregularity (`type_3_diaphragm_discontinuity`)
      5. No Table 12.3-1 Type 4 out-of-plane offset irregularity (`type_4_out_of_plane_offset`)
      6. No Table 12.3-1 Type 5 nonparallel system irregularity (`type_5_nonparallel_system`)
    """
    if diaphragm_opening_ratio is not None:
        r_val = float(diaphragm_opening_ratio)
        if not (0.0 <= r_val <= 1.0):
            raise ValueError(f"diaphragm_opening_ratio must be in [0.0, 1.0], got {diaphragm_opening_ratio!r}.")

    # 1. Diaphragm construction (concrete slab or concrete-filled metal deck)
    norm_slab = _normalize_slab_type(slab_type)
    if norm_slab is None:
        c1 = {
            "status": "undetermined",
            "detail": (
                "Floor diaphragm construction (`slab_type`) was not provided; ASCE 7-22 §12.3.1.2 permits rigid "
                "idealization only for concrete slabs or concrete-filled metal deck."
            ),
        }
    elif norm_slab in _RIGID_SLAB_TYPES:
        c1 = {
            "status": "pass",
            "detail": f"Slab type {slab_type!r} qualifies under ASCE 7-22 §12.3.1.2 (concrete slab or concrete-filled metal deck).",
        }
    elif norm_slab in _NON_RIGID_SLAB_TYPES:
        c1 = {
            "status": "fail",
            "detail": f"Slab type {slab_type!r} is not a concrete slab or concrete-filled metal deck permitted by ASCE 7-22 §12.3.1.2.",
        }
    else:
        c1 = {
            "status": "undetermined",
            "detail": f"Unrecognized slab_type {slab_type!r}; cannot confirm concrete slab or concrete-filled metal deck.",
        }

    floors = _elevated_floors(model)
    nodes_by_id = {n.id: n for n in (getattr(model, "nodes", None) or [])}
    elems = list(getattr(model, "elements", None) or [])

    if not floors:
        c2 = {"status": "undetermined", "detail": "No elevated multi-node floors found to evaluate span-to-depth ratio."}
        c3 = {"status": "undetermined", "detail": "No elevated multi-node floors found to check Table 12.3-1 Type 2."}
        c4 = {"status": "undetermined", "detail": "No elevated multi-node floors found to check Table 12.3-1 Type 3."}
        max_sd: Optional[float] = None
        max_open: Optional[float] = float(diaphragm_opening_ratio) if diaphragm_opening_ratio is not None else None
        max_story_chg: Optional[float] = None
    else:
        floor_checks = []
        enclosed_areas: List[float] = []
        for _, fz, f_nodes in floors:
            f_nids = {n.id for n in f_nodes}
            f_elems = [
                el for el in elems
                if el.start_node in f_nids and el.end_node in f_nids
                and abs(float(node_elevation(model, nodes_by_id[el.start_node])) - fz) <= 1e-4
                and abs(float(node_elevation(model, nodes_by_id[el.end_node])) - fz) <= 1e-4
            ]
            fc_res = _check_floor_plan_grid(f_nodes, f_elems)
            floor_checks.append(fc_res)
            enclosed_areas.append(fc_res["enclosed_area"])

        # 2. Span-to-depth <= 3
        degenerate = [fc_res for fc_res in floor_checks if fc_res["degenerate"]]
        ratios = [fc_res["span_to_depth"] for fc_res in floor_checks if fc_res["span_to_depth"] is not None]
        if degenerate or not ratios:
            max_sd = None
            c2 = {"status": "fail", "detail": "Floor plan has zero plan width or depth along X or Y."}
        else:
            max_sd = round(max(ratios), 6)
            if max_sd <= 3.0 + 1e-9:
                c2 = {
                    "status": "pass",
                    "detail": f"Maximum floor span-to-depth ratio {max_sd:.4g} <= 3.0 (ASCE 7-22 §12.3.1.2).",
                }
            else:
                c2 = {
                    "status": "fail",
                    "detail": f"Maximum floor span-to-depth ratio {max_sd:.4g} > 3.0 (exceeds ASCE 7-22 §12.3.1.2 limit).",
                }

        # 3. Type 2: Reentrant corner irregularity
        t2_statuses = [fc_res["type2_status"] for fc_res in floor_checks]
        if "fail" in t2_statuses:
            msg = next(fc_res["type2_detail"] for fc_res in floor_checks if fc_res["type2_status"] == "fail")
            c3 = {"status": "fail", "detail": msg}
        elif "undetermined" in t2_statuses:
            msg = next(fc_res["type2_detail"] for fc_res in floor_checks if fc_res["type2_status"] == "undetermined")
            c3 = {"status": "undetermined", "detail": msg}
        else:
            c3 = {"status": "pass", "detail": floor_checks[0]["type2_detail"]}

        # 4. Type 3: Diaphragm discontinuity irregularity
        max_framed_open = max((fc_res["framed_open_ratio"] for fc_res in floor_checks), default=0.0)
        eff_open = max(max_framed_open, float(diaphragm_opening_ratio)) if diaphragm_opening_ratio is not None else max_framed_open
        max_open = round(eff_open, 6) if (diaphragm_opening_ratio is not None or max_framed_open > 0.0) else 0.0
        story_changes = [
            abs(enclosed_areas[i] - enclosed_areas[i - 1]) / max(enclosed_areas[i], enclosed_areas[i - 1])
            for i in range(1, len(enclosed_areas))
            if max(enclosed_areas[i], enclosed_areas[i - 1]) > 1e-12
        ]
        max_story_chg = round(max(story_changes), 6) if story_changes else 0.0

        if eff_open > 0.25 + 1e-9:
            c4 = {
                "status": "fail",
                "detail": f"Diaphragm opening ratio {eff_open:.1%} > 25% of gross enclosed area (Table 12.3-1 Type 3).",
            }
        elif max_story_chg > 0.50 + 1e-9:
            c4 = {
                "status": "fail",
                "detail": f"Story-to-story enclosed diaphragm area changes by {max_story_chg:.1%} > 50% (Table 12.3-1 Type 3).",
            }
        elif diaphragm_opening_ratio is not None:
            c4 = {
                "status": "pass",
                "detail": (
                    f"Diaphragm opening ratio {eff_open:.1%} <= 25% and story area change {max_story_chg:.1%} <= 50% "
                    f"(Table 12.3-1 Type 3)."
                ),
            }
        elif c1["status"] == "pass" and max_framed_open <= 1e-9 and max_story_chg <= 1e-9:
            c4 = {
                "status": "pass",
                "detail": (
                    "Uniform story framing with 0% framed bay cutouts on continuous concrete/composite slab "
                    "(pass `diaphragm_opening_ratio` if unframed slab openings exist)."
                ),
            }
        else:
            c4 = {
                "status": "undetermined",
                "detail": (
                    "Slab opening area and inter-story diaphragm stiffness continuity cannot be verified without "
                    "`slab_type` and/or `diaphragm_opening_ratio`."
                ),
            }

    # 5 & 6. Types 4 & 5
    c5, c6 = _check_vertical_continuity_and_orthogonality(model)

    return RigidDiaphragmEligibility(
        conditions={
            "diaphragm_construction": c1,
            "span_to_depth_ratio": c2,
            "type_2_reentrant_corner": c3,
            "type_3_diaphragm_discontinuity": c4,
            "type_4_out_of_plane_offset": c5,
            "type_5_nonparallel_system": c6,
        },
        max_span_to_depth=max_sd,
        max_opening_ratio=max_open,
        max_story_area_change=max_story_chg,
    )


def _normalize_mode(rigid_diaphragm: Optional[Union[bool, str]]) -> str:
    if rigid_diaphragm is None:
        return "auto"
    if isinstance(rigid_diaphragm, bool):
        return "forced_on" if rigid_diaphragm else "disabled"
    if isinstance(rigid_diaphragm, str):
        tok = rigid_diaphragm.strip().lower()
        if tok in ("", "auto"):
            return "auto"
        if tok in ("false", "off", "no", "0"):
            return "disabled"
        if tok in ("true", "on", "yes", "1"):
            return "forced_on"
    raise ValueError(f"Invalid rigid_diaphragm option {rigid_diaphragm!r}; expected None/'auto', False, or True.")


def apply_rigid_diaphragms(
    model: StructuralModel,
    *,
    rigid_diaphragm: Optional[Union[bool, str]] = None,
    slab_type: Optional[str] = None,
    diaphragm_opening_ratio: Optional[float] = None,
) -> Tuple[List[Diaphragm], Dict[str, Any], Optional[AppliedDefault]]:
    """
    Apply rigid Z-diaphragms per elevated floor when permitted by ASCE 7-22 §12.3.1.2 (in auto mode)
    or when explicitly forced on, returning ``(diaphragms, assumption_report, applied_default)``.
    """
    mode = _normalize_mode(rigid_diaphragm)
    elig = check_rigid_diaphragm_eligibility(
        model,
        slab_type=slab_type,
        diaphragm_opening_ratio=diaphragm_opening_ratio,
    )

    if mode == "disabled":
        model.diaphragms = []
        report = {
            "applied": False,
            "mode": mode,
            "clause": elig.clause,
            "eligible": elig.eligible,
            "n_diaphragms": 0,
            "diaphragm_ids": [],
            "failed_conditions": elig.failed_conditions,
            "undetermined_conditions": elig.undetermined_conditions,
            "conditions": elig.conditions,
            "summary": "Rigid diaphragms not applied: opted out by user (rigid_diaphragm=False).",
        }
        return [], report, None

    should_apply = elig.eligible if mode == "auto" else True
    if not should_apply:
        model.diaphragms = []
        reasons: List[str] = []
        if elig.failed_conditions:
            reasons.append("failed: " + ", ".join(elig.failed_conditions))
        if elig.undetermined_conditions:
            reasons.append("undetermined: " + ", ".join(elig.undetermined_conditions))
        reason_str = "; ".join(reasons) or "conditions not satisfied"
        report = {
            "applied": False,
            "mode": mode,
            "clause": elig.clause,
            "eligible": False,
            "n_diaphragms": 0,
            "diaphragm_ids": [],
            "failed_conditions": elig.failed_conditions,
            "undetermined_conditions": elig.undetermined_conditions,
            "conditions": elig.conditions,
            "summary": (
                f"Rigid diaphragms not applied automatically because ASCE 7-22 §12.3.1.2 conditions were not all "
                f"confirmed ({reason_str}). Pass `slab_type='concrete_slab'` (or `rigid_diaphragm=True`) to model "
                f"rigid diaphragms."
            ),
        }
        return [], report, None

    floors = _elevated_floors(model)
    sup_by_node = {s.node_id: s for s in (getattr(model, "supports", None) or [])}
    diaphragms: List[Diaphragm] = []
    skipped_floors: List[str] = []

    for idx, (story_name, _, f_nodes) in enumerate(floors, start=1):
        in_plane_fixed = [
            n.id for n in f_nodes
            if (sup := sup_by_node.get(n.id)) is not None and (sup.ux or sup.uy or sup.rz)
        ]
        if in_plane_fixed:
            skipped_floors.append(f"{story_name} (fixed in-plane support on {in_plane_fixed[:3]})")
            continue
        diaphragms.append(
            Diaphragm(
                id=f"D{idx}",
                name=f"Diaphragm {story_name}",
                node_ids=[n.id for n in f_nodes],
                axis="Z",
                rigidity="rigid",
            )
        )

    model.diaphragms = diaphragms
    default_record: Optional[AppliedDefault] = None
    if diaphragms and mode == "auto":
        default_record = AppliedDefault(
            name="rigid_diaphragm",
            value=f"rigid ({len(diaphragms)} floor(s))",
            source="ASCE 7-22 §12.3.1.2 (concrete slab, span-to-depth <= 3, no Type 2-5 horizontal irregularity)",
        )

    if diaphragms:
        summary = (
            f"Applied rigid Z-diaphragms ({[d.id for d in diaphragms]}) per ASCE 7-22 §12.3.1.2."
            if elig.eligible
            else f"Applied rigid Z-diaphragms ({[d.id for d in diaphragms]}) by explicit user override (`rigid_diaphragm=True`)."
        )
    else:
        summary = "Rigid diaphragms requested, but no eligible elevated multi-node floors exist."

    report = {
        "applied": bool(diaphragms),
        "mode": mode,
        "clause": elig.clause,
        "eligible": elig.eligible,
        "n_diaphragms": len(diaphragms),
        "diaphragm_ids": [d.id for d in diaphragms],
        "failed_conditions": elig.failed_conditions,
        "undetermined_conditions": elig.undetermined_conditions,
        "conditions": elig.conditions,
        "summary": summary,
    }
    if skipped_floors:
        report["skipped_floors"] = skipped_floors
    if mode == "forced_on" and not elig.eligible:
        unmet = elig.failed_conditions + elig.undetermined_conditions
        report["warning"] = (
            f"Rigid diaphragms forced on while ASCE 7-22 §12.3.1.2 condition(s) {unmet} are failed or undetermined."
        )
    return diaphragms, report, default_record
