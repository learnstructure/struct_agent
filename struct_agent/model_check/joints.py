"""
Deterministic model checks MC01–MC04 (integrity, coincident joints, orphan joints, and support restraints).
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from struct_core import (
    AppliedDefault,
    DroppedItemKind,
    ModelCheckFinding,
    ModelReadReport,
    NotChecked,
    Project,
    ValidationIssue,
    validate_structural_model_issues,
)
from struct_link.backends.csi.base_reader import CsiFileReader

from .. import defaults
from .common import (
    _GEOM_REL_TOL,
    _ZERO_TOL,
    _active_support_nodes,
    _dropped_by_kinds,
    _format_dropped_sample,
    _is_active_support,
    _node_coords_map,
    _record_applied_default,
    _resolve_model_units,
    unit_label,
)
from .names import kind_names_text


def _capitalized(text: str) -> str:
    return text[:1].upper() + text[1:]

_MC01_DROPPED_KINDS: Tuple[DroppedItemKind, ...] = (
    "joint",
    "frame",
    "area",
    "restraint",
    "joint_mass",
    "frame_property",
    "material",
    "section",
    "load_pattern",
    "load",
    "analysis_case",
    "combination",
    "mass_source",
    "diaphragm",
)


def _classify_mc01_issue(
    issue: ValidationIssue,
    *,
    analysis_case_ids: Set[str],
    combo_ids: Set[str],
    inv_pattern_ids: Set[str],
    inv_all_cases: Set[str],
    has_dropped_restraints_or_joints: bool,
) -> Tuple[Optional[ModelCheckFinding], Optional[NotChecked]]:
    """Map one structured ``ValidationIssue`` to an MC01 finding, a ``NotChecked`` entry, or skip."""
    if (
        issue.kind == "missing_reference"
        and len(issue.objects) == 2
        and issue.objects[0][0] == "combination"
        and issue.objects[1][0] == "load_pattern"
    ):
        cid, ref = issue.objects[0][1], issue.objects[1][1]
        if ref in analysis_case_ids or ref in combo_ids:
            # CSI combinations may reference RSA/modal analysis cases or nested combinations.
            return None, None
        if ref in inv_all_cases:
            return None, NotChecked(
                item="MC01 (combination references)",
                objects=[("combination", cid), ("load_pattern", ref)],
                reason=(
                    "The combination names a load pattern or case that the program defines but that was not "
                    "imported; that reference was not checked."
                ),
            )

    if (
        issue.kind == "missing_reference"
        and len(issue.objects) == 2
        and issue.objects[0][0] == "mass_source"
        and issue.objects[1][0] == "load_pattern"
    ):
        mid, ref = issue.objects[0][1], issue.objects[1][1]
        if ref in inv_pattern_ids:
            return None, NotChecked(
                item="MC01 (mass source references)",
                objects=[("mass_source", mid), ("load_pattern", ref)],
                reason=(
                    "The mass source names a load pattern that the program defines but that was not imported; "
                    "that reference was not checked."
                ),
            )

    if issue.kind == "no_supports" and has_dropped_restraints_or_joints:
        return None, NotChecked(
            item="MC01 (supports)",
            reason=(
                "No supports were imported, but restraint or joint items were dropped on import; support "
                "presence was not checked."
            ),
        )

    return (
        ModelCheckFinding(
            check_id="MC01",
            severity="error",
            objects=list(issue.objects),
            clause="Model consistency",
            message=issue.message,
        ),
        None,
    )


def check_mc01(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC01 — Model integrity (duplicate IDs, missing references, zero-length elements, shell shape errors).

    Reuses ``struct_core.validate_structural_model_issues(model)``.
    """
    model = project.model
    dropped = read_report.dropped_items
    dropped_joints = _dropped_by_kinds(dropped, ("joint",))
    if not model.nodes and dropped_joints:
        return (
            [],
            [
                NotChecked(
                    item="MC01",
                    reason=(
                        "Joints were dropped on import and no nodes were imported; model integrity was not checked "
                        f"({_format_dropped_sample(dropped_joints)})."
                    ),
                )
            ],
        )

    issues = validate_structural_model_issues(model)
    analysis_case_ids = {str(ac.id) for ac in model.analysis_cases}
    combo_ids = {str(c.id) for c in model.load_combinations}
    inv_pattern_ids = {lp.name for lp in read_report.inventory.load_patterns}
    inv_all_cases = (
        inv_pattern_ids
        | {ac.name for ac in read_report.inventory.analysis_cases}
        | {c.name for c in read_report.inventory.combinations}
    )
    has_dropped_restraints_or_joints = bool(_dropped_by_kinds(dropped, ("restraint",)) or dropped_joints)

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    for issue in issues:
        finding, nc = _classify_mc01_issue(
            issue,
            analysis_case_ids=analysis_case_ids,
            combo_ids=combo_ids,
            inv_pattern_ids=inv_pattern_ids,
            inv_all_cases=inv_all_cases,
            has_dropped_restraints_or_joints=has_dropped_restraints_or_joints,
        )
        if finding is not None:
            findings.append(finding)
        if nc is not None:
            not_checked.append(nc)

    dropped_objs = _dropped_by_kinds(dropped, _MC01_DROPPED_KINDS)
    if dropped_objs:
        sample = _format_dropped_sample(dropped_objs)
        not_checked.append(
            NotChecked(
                item="MC01 (dropped objects)",
                reason=(
                    f"{len(dropped_objs)} dropped item(s) were not imported, so their integrity was not checked "
                    f"({sample})."
                ),
            )
        )
    return findings, not_checked


def _resolve_mc02_tolerance(
    project: Project,
    read_report: ModelReadReport,
    coincident_tolerance: Optional[float],
    defaults_applied: Optional[List[AppliedDefault]],
) -> Tuple[Optional[float], str, str, Optional[NotChecked]]:
    units = _resolve_model_units(project, read_report)
    if coincident_tolerance is None:
        if units is None:
            return (
                None,
                "",
                "",
                NotChecked(
                    item="MC02",
                    reason=(
                        "Model units are not defined, so default coincident_tolerance (0.001 m) cannot be "
                        "converted to the model's length unit."
                    ),
                ),
            )
        tol = float(defaults.COINCIDENT_TOLERANCE.in_units(units))
        tol_unit = unit_label(units, "length")
        rec = defaults.COINCIDENT_TOLERANCE.record(applies_to="MC02", model_units=units)
        _record_applied_default(project, rec, defaults_applied)
        default_note = f", the default {defaults.COINCIDENT_TOLERANCE.value:g} {defaults.COINCIDENT_TOLERANCE.unit}"
        return tol, tol_unit, default_note, None

    if (
        isinstance(coincident_tolerance, bool)
        or not isinstance(coincident_tolerance, (int, float))
        or not math.isfinite(float(coincident_tolerance))
        or float(coincident_tolerance) <= 0.0
    ):
        raise ValueError(
            "coincident_tolerance for MC02 must be a finite positive number in model length units "
            "(MODEL_CHECK_PLAN.md §8 Q1)."
        )
    tol_unit = unit_label(units, "length") if units is not None else "model length units"
    return float(coincident_tolerance), tol_unit, "", None


def _connected_joint_pairs(model: Any) -> Set[Tuple[str, str]]:
    pairs: Set[Tuple[str, str]] = set()
    for el in model.elements:
        a, b = str(el.start_node), str(el.end_node)
        pairs.add((a, b) if a <= b else (b, a))
    for sh in model.shell_elements:
        nids = [str(nid) for nid in sh.node_ids]
        for idx, u in enumerate(nids):
            for v in nids[idx + 1 :]:
                pairs.add((u, v) if u <= v else (v, u))
    return pairs


def _find_coincident_joint_findings(
    read_report: ModelReadReport,
    nodes: Sequence[Any],
    connected_pairs: Set[Tuple[str, str]],
    tol: float,
    tol_unit: str,
    default_note: str,
) -> List[ModelCheckFinding]:
    grid: Dict[Tuple[int, int, int], List[int]] = {}
    cells: List[Tuple[int, int, int]] = []
    coords: List[Tuple[float, float, float]] = []
    for idx, node in enumerate(nodes):
        pt = (float(node.x), float(node.y), float(getattr(node, "z", 0.0)))
        cell = (math.floor(pt[0] / tol), math.floor(pt[1] / tol), math.floor(pt[2] / tol))
        coords.append(pt)
        cells.append(cell)
        grid.setdefault(cell, []).append(idx)

    raw_findings: List[Tuple[Tuple[str, str], ModelCheckFinding]] = []
    for i, node_i in enumerate(nodes):
        id_i = str(node_i.id)
        pt_i = coords[i]
        cx, cy, cz = cells[i]
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    bucket = grid.get((cx + dx, cy + dy, cz + dz))
                    if bucket is None:
                        continue
                    for j in bucket:
                        if j <= i:
                            continue
                        id_j = str(nodes[j].id)
                        if id_i == id_j:
                            continue
                        pair_key = (id_i, id_j) if id_i <= id_j else (id_j, id_i)
                        if pair_key in connected_pairs:
                            continue
                        dist = math.dist(pt_i, coords[j])
                        if dist < tol:
                            raw_findings.append(
                                (
                                    pair_key,
                                    ModelCheckFinding(
                                        check_id="MC02",
                                        severity="warning",
                                        objects=[("joint", pair_key[0]), ("joint", pair_key[1])],
                                        clause="Modeling error",
                                        message=(
                                            f"{_capitalized(read_report.describe_object('joint', pair_key[0]))} "
                                            f"and {read_report.describe_object('joint', pair_key[1])} are "
                                            f"{dist:.6g} {tol_unit} "
                                            f"apart (closer than coincident_tolerance = {tol:.6g} {tol_unit}"
                                            f"{default_note}) and share no frame or shell element."
                                        ),
                                    ),
                                )
                            )
    raw_findings.sort(key=lambda item: item[0])
    return [item[1] for item in raw_findings]


def check_mc02(
    project: Project,
    read_report: ModelReadReport,
    *,
    coincident_tolerance: Optional[float] = None,
    defaults_applied: Optional[List[AppliedDefault]] = None,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC02 — Coincident joints closer than ``coincident_tolerance`` that share no frame or shell element.

    Uses a 3D spatial hash grid of cell size ``tol`` (O(n) expected time, checking only the 27 neighboring cells).
    """
    dropped = read_report.dropped_items
    dropped_elems = _dropped_by_kinds(dropped, ("frame", "area"))
    if dropped_elems:
        sample = _format_dropped_sample(dropped_elems)
        return (
            [],
            [
                NotChecked(
                    item="MC02",
                    reason=(
                        "Frame or area elements were dropped on import, so coincident-joint connectivity cannot be "
                        f"verified ({sample})."
                    ),
                )
            ],
        )

    tol, tol_unit, default_note, nc_units = _resolve_mc02_tolerance(
        project, read_report, coincident_tolerance, defaults_applied
    )
    if nc_units is not None or tol is None:
        return [], [nc_units]  # type: ignore[list-item]

    model = project.model
    findings = _find_coincident_joint_findings(
        read_report,
        list(model.nodes), _connected_joint_pairs(model), tol, tol_unit, default_note
    )
    not_checked: List[NotChecked] = []
    dropped_joints = _dropped_by_kinds(dropped, ("joint",))
    if dropped_joints:
        sample = _format_dropped_sample(dropped_joints)
        not_checked.append(
            NotChecked(
                item="MC02 (dropped joints)",
                reason=f"Dropped joints were not imported and could not be checked ({sample}).",
            )
        )
    return findings, not_checked


def _point_in_triangle_3d(
    pt: Tuple[float, float, float],
    a: Tuple[float, float, float],
    b: Tuple[float, float, float],
    c: Tuple[float, float, float],
    plane_tol: float,
) -> bool:
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    ap = (pt[0] - a[0], pt[1] - a[1], pt[2] - a[2])
    nx = ab[1] * ac[2] - ab[2] * ac[1]
    ny = ab[2] * ac[0] - ab[0] * ac[2]
    nz = ab[0] * ac[1] - ab[1] * ac[0]
    area2 = math.sqrt(nx * nx + ny * ny + nz * nz)
    if area2 <= _ZERO_TOL:
        return False
    dist_plane = abs(ap[0] * nx + ap[1] * ny + ap[2] * nz) / area2
    if dist_plane > plane_tol:
        return False
    # Project ap onto the triangle plane via barycentric dot products (Ericson, Real-Time Collision Detection)
    d00 = ab[0] * ab[0] + ab[1] * ab[1] + ab[2] * ab[2]
    d01 = ab[0] * ac[0] + ab[1] * ac[1] + ab[2] * ac[2]
    d11 = ac[0] * ac[0] + ac[1] * ac[1] + ac[2] * ac[2]
    d20 = ap[0] * ab[0] + ap[1] * ab[1] + ap[2] * ab[2]
    d21 = ap[0] * ac[0] + ap[1] * ac[1] + ap[2] * ac[2]
    denom = d00 * d11 - d01 * d01
    if abs(denom) <= _ZERO_TOL:
        return False
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    return u >= -_GEOM_REL_TOL and v >= -_GEOM_REL_TOL and w >= -_GEOM_REL_TOL


def _point_on_shell(pt: Tuple[float, float, float], verts: Sequence[Tuple[float, float, float]]) -> bool:
    if len(verts) < 3:
        return False
    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    diag = math.sqrt((max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2)
    if diag <= _ZERO_TOL:
        return False
    plane_tol = _GEOM_REL_TOL * diag
    if _point_in_triangle_3d(pt, verts[0], verts[1], verts[2], plane_tol):
        return True
    if len(verts) == 4 and _point_in_triangle_3d(pt, verts[0], verts[2], verts[3], plane_tol):
        return True
    return False


def _mc03_connected_and_geometry(model: Any, read_report: ModelReadReport) -> Tuple[
    Set[str],
    Set[str],
    Dict[str, Tuple[float, float, float]],
    List[Tuple[str, str, str, Tuple[float, float, float], Tuple[float, float, float]]],
    List[Tuple[str, Set[str], List[Tuple[float, float, float]]]],
]:
    connected_joints: Set[str] = set()
    for el in model.elements:
        connected_joints.add(str(el.start_node))
        connected_joints.add(str(el.end_node))
    for sh in model.shell_elements:
        for nid in sh.node_ids:
            connected_joints.add(str(nid))
    connected_joints.update(_active_support_nodes(model))
    for node in model.nodes:
        if not node.added_mass.is_zero():
            connected_joints.add(str(node.id))

    at_joints_reported: Set[str] = set()
    for msg in read_report.messages:
        for match in re.finditer(r"AtJoints\(([^)]+)\)", msg):
            for tok in match.group(1).split(","):
                cleaned = tok.strip()
                if cleaned:
                    at_joints_reported.add(cleaned)

    coords = _node_coords_map(model)
    frame_segments = [
        (str(el.id), str(el.start_node), str(el.end_node), coords[str(el.start_node)], coords[str(el.end_node)])
        for el in model.elements
        if str(el.start_node) in coords and str(el.end_node) in coords
    ]
    shell_polys = [
        (str(sh.id), {str(nid) for nid in sh.node_ids}, [coords[str(nid)] for nid in sh.node_ids])
        for sh in model.shell_elements
        if all(str(nid) in coords for nid in sh.node_ids)
    ]
    return connected_joints, at_joints_reported, coords, frame_segments, shell_polys


def _check_mc03_candidate_joint(
    read_report: ModelReadReport,
    nid: str,
    pt: Tuple[float, float, float],
    *,
    frame_segments: Sequence[Tuple[str, str, str, Tuple[float, float, float], Tuple[float, float, float]]],
    shell_polys: Sequence[Tuple[str, Set[str], List[Tuple[float, float, float]]]],
    at_joints_reported: Set[str],
    frame_mesh_dropped: bool,
    area_mesh_dropped: bool,
) -> Tuple[Optional[ModelCheckFinding], Optional[NotChecked]]:
    hit_frames = [
        fid
        for fid, sid, eid, a, b in frame_segments
        if nid not in (sid, eid) and CsiFileReader._point_strictly_on_segment(pt, a, b)
    ]
    if hit_frames:
        if nid in at_joints_reported:
            # Reported in read_report.messages as connected by frame auto-meshing AtJoints.
            return None, None
        if frame_mesh_dropped:
            return None, NotChecked(
                item="MC03 (joint on a frame span)",
                objects=[("joint", nid)],
                reason=(
                    f"The joint lies on the span of {kind_names_text(read_report, 'frame', hit_frames)}, and "
                    "frame auto-meshing was not read; whether auto-meshing connects them was not checked."
                ),
            )

    hit_shells = [
        sh_id
        for sh_id, sh_nids, verts in shell_polys
        if nid not in sh_nids and _point_on_shell(pt, verts)
    ]
    if hit_shells and area_mesh_dropped:
        return None, NotChecked(
            item="MC03 (joint on an area)",
            objects=[("joint", nid)],
            reason=(
                f"The joint lies on {kind_names_text(read_report, 'area', hit_shells)}, and area auto-meshing "
                "was not read; whether auto-meshing connects them was not checked."
            ),
        )

    return (
        ModelCheckFinding(
            check_id="MC03",
            severity="warning",
            objects=[("joint", nid)],
            clause="Modeling error",
            message=(
                f"{_capitalized(read_report.describe_object('joint', nid))} has no frame or shell element, "
                "no support, and no added mass."
            ),
        ),
        None,
    )


def check_mc03(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC03 — Joints with no frame or shell element, no support, and no added mass.
    """
    dropped = read_report.dropped_items
    blockers = _dropped_by_kinds(dropped, ("frame", "area", "restraint", "joint_mass"))
    if blockers:
        sample = _format_dropped_sample(blockers)
        return (
            [],
            [
                NotChecked(
                    item="MC03",
                    reason=(
                        "Frames, areas, point restraints, or joint masses were dropped on import, so orphan joints "
                        f"cannot be verified ({sample})."
                    ),
                )
            ],
        )

    model = project.model
    connected_joints, at_joints_reported, coords, frame_segments, shell_polys = _mc03_connected_and_geometry(
        model, read_report
    )
    frame_mesh_dropped = bool(_dropped_by_kinds(dropped, ("frame_mesh",)))
    area_mesh_dropped = bool(_dropped_by_kinds(dropped, ("area_mesh",)))

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    for node in model.nodes:
        nid = str(node.id)
        if nid in connected_joints:
            continue
        finding, nc = _check_mc03_candidate_joint(
            read_report,
            nid,
            coords[nid],
            frame_segments=frame_segments,
            shell_polys=shell_polys,
            at_joints_reported=at_joints_reported,
            frame_mesh_dropped=frame_mesh_dropped,
            area_mesh_dropped=area_mesh_dropped,
        )
        if finding is not None:
            findings.append(finding)
        if nc is not None:
            not_checked.append(nc)

    dropped_joints = _dropped_by_kinds(dropped, ("joint",))
    if dropped_joints:
        sample = _format_dropped_sample(dropped_joints)
        not_checked.append(
            NotChecked(
                item="MC03 (dropped joints)",
                reason=f"Dropped joints were not imported and could not be checked ({sample}).",
            )
        )
    return findings, not_checked


def _evaluate_mc04_restraints(model: Any) -> Tuple[List[Any], List[str]]:
    is_2d = getattr(model, "dimension", None) == "2D" or getattr(model, "vertical_axis", None) == "Y"
    if is_2d:
        required_axes: Tuple[Tuple[str, str, str], ...] = (("UX", "ux", "kx"), ("UY", "uy", "ky"))
    else:
        required_axes = (("UX", "ux", "kx"), ("UY", "uy", "ky"), ("UZ", "uz", "kz"))

    node_ids = {str(n.id) for n in model.nodes}
    active_supports = [
        sup for sup in model.supports if str(sup.node_id) in node_ids and _is_active_support(sup)
    ]
    missing_dirs = [
        label
        for label, dof_field, spring_field in required_axes
        if not any(bool(getattr(sup, dof_field)) or float(getattr(sup, spring_field)) > 0.0 for sup in active_supports)
    ]
    return active_supports, missing_dirs


def check_mc04(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC04 — Restraints: no restrained joint, or no support restraining one of the global translations UX, UY, UZ.
    """
    not_checked: List[NotChecked] = [
        NotChecked(
            item="MC04 (full mechanism check)",
            reason=(
                "Only global translational restraint counts (UX, UY, UZ) are checked; full rigid-body and internal "
                "mechanism check is deferred to a later stage."
            ),
        )
    ]
    active_supports, missing_dirs = _evaluate_mc04_restraints(project.model)
    dropped_restraints = _dropped_by_kinds(read_report.dropped_items, ("restraint", "joint"))
    if dropped_restraints:
        sample = _format_dropped_sample(dropped_restraints)
        if not active_supports or missing_dirs:
            not_checked.append(
                NotChecked(
                    item="MC04",
                    reason=(
                        "Restraint or joint items were dropped on import, so missing global translational restraints "
                        f"cannot be verified ({sample})."
                    ),
                )
            )
            return [], not_checked
        not_checked.append(
            NotChecked(
                item="MC04 (dropped restraints)",
                reason=(
                    f"Dropped restraint/joint item(s) were not imported ({sample}); imported supports already "
                    "restrain all required global translations."
                ),
            )
        )
        return [], not_checked

    findings: List[ModelCheckFinding] = []
    if not active_supports:
        findings.append(
            ModelCheckFinding(
                check_id="MC04",
                severity="error",
                objects=[],
                clause="Structural stability",
                message="Model has no restrained joint (rigid diaphragm constraints are not restraints).",
            )
        )
    elif missing_dirs:
        findings.append(
            ModelCheckFinding(
                check_id="MC04",
                severity="error",
                objects=[("joint", str(sup.node_id)) for sup in active_supports],
                clause="Structural stability",
                message=(
                    f"No support restrains global translation(s) {', '.join(missing_dirs)} "
                    "(rigid diaphragm constraints are not restraints)."
                ),
            )
        )
    return findings, not_checked
