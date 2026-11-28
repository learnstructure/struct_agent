"""
Deterministic model checks MC01–MC06 and the check registry (``MODEL_CHECK_PLAN.md`` §4, M2).

Each check has the signature::

    check(project, read_report) -> (List[ModelCheckFinding], List[NotChecked])

Every finding names its affected objects by ``struct_core`` ID in ``objects`` as ``(kind, id)`` pairs and does not
format CSI program labels into the message; report formatting applies ``read_report.format_object`` later.
Before reporting any finding, each check inspects ``read_report.dropped_items`` and ``read_report.inventory``
(Rule 8: no finding from missing data).
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from struct_core import (
    AppliedDefault,
    ModelCheckFinding,
    ModelCheckReport,
    ModelReadReport,
    NotChecked,
    Project,
    parse_units,
    validate_structural_model,
)
from struct_link.backends.csi.base_reader import CsiFileReader
from struct_link.backends.csi.mapping import load_type_from_csi

from .. import defaults
from ..tools.units_input import unit_label

_ZERO_TOL = 1e-12
_GEOM_REL_TOL = 1e-6
_MIN_STORAGE_LIVE_MASS_FACTOR = 0.25

CheckFn = Callable[[Project, ModelReadReport], Tuple[List[ModelCheckFinding], List[NotChecked]]]


@dataclass(frozen=True)
class CheckSpec:
    """Registry metadata and entry point for one deterministic model check."""

    check_id: str
    title: str
    basis: str
    func: CheckFn


# ── Rule 8 dropped-item classifiers ──────────────────────────────────────────

def _dropped_joints(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            (item.startswith("Joint ") and not item.startswith(("Joint load ", "Joint added mass ", "Joint local axes ")))
            or (item.startswith("Point ") and not item.startswith(("Point load ", "Point mass ", "Point springs")))
            or item in (
                "JOINT COORDINATES",
                "$POINT COORDINATES",
                "CONNECTIVITY - JOINT",
                "Malformed line in $POINT COORDINATES",
            )
        ):
            hits.append(item)
    return hits


def _dropped_frames(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            (
                item.startswith("Frame ")
                and not item.startswith(
                    (
                        "Frame load ",
                        "Frame point load ",
                        "Frame added mass ",
                        "Frame section ",
                        "Frame insertion point offsets",
                        "Frame auto-meshing",
                    )
                )
            )
            or item.startswith("Line connectivity ")
            or item == "Unsupported frame sections"
            or item in (
                "CONNECTIVITY - FRAME",
                "$LINE CONNECTIVITIES",
                "$LINE ASSIGNS",
                "Malformed line in $LINE CONNECTIVITIES",
                "Malformed line in $LINE ASSIGNS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_areas(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            (
                item.startswith("Area ")
                and not item.startswith(
                    (
                        "Area load ",
                        "Area section ",
                        "Area auto-meshing",
                        "Area diaphragms",
                    )
                )
            )
            or item.startswith("Area connectivity ")
            or "with >4 joints" in item
            or "(unsupported section)" in item
            or "shell element(s)" in item
            or item in (
                "CONNECTIVITY - AREA",
                "AREA SECTION ASSIGNMENTS",
                "$AREA CONNECTIVITIES",
                "$AREA ASSIGNS",
                "Malformed line in $AREA CONNECTIVITIES",
                "Malformed line in $AREA ASSIGNS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_frame_auto_mesh(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        low = item.lower()
        if any(
            tok in low
            for tok in ("frame auto-mesh", "frame auto mesh", "line assignments - auto mesh", "automeshoptions")
        ):
            hits.append(item)
    return hits


def _dropped_area_auto_mesh(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        low = item.lower()
        if any(tok in low for tok in ("area auto-mesh", "area auto mesh", "automeshoptions")):
            hits.append(item)
    return hits


def _dropped_point_restraints(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            item.startswith(("Restraint ", "Point springs", "Support springs"))
            or item in (
                "JOINT RESTRAINT ASSIGNMENTS",
                "JOINT SPRING ASSIGNMENTS",
                "$POINT ASSIGNS",
                "Malformed line in $POINT ASSIGNS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_any_restraints(dropped_items: Sequence[str]) -> List[str]:
    hits = _dropped_point_restraints(dropped_items)
    for item in dropped_items:
        if "ADDRESTRAINT" in item and item not in hits:
            hits.append(item)
    return hits


def _dropped_joint_mass(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            item.startswith(("Joint added mass ", "Point mass "))
            or item in (
                "JOINT ADDED MASS ASSIGNMENTS",
                "JOINT ADDED MASS BY WEIGHT",
                "$POINT ASSIGNS",
                "Malformed line in $POINT ASSIGNS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_load_patterns(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            item.startswith("Load pattern ")
            or item in (
                "LOAD PATTERN DEFINITIONS",
                "$LOADPATTERNS",
                "Malformed line in $LOADPATTERNS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_mass_sources(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            (item.startswith("Mass source ") and "INCLUDELATERALMASS" not in item)
            or item in (
                "MASS SOURCE",
                "$MASS SOURCE",
                "Malformed line in $MASS SOURCE",
                "MASS SOURCE DEFINITIONS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_gravity_loads(dropped_items: Sequence[str]) -> List[str]:
    hits: List[str] = []
    for item in dropped_items:
        if (
            item.startswith(("Joint load ", "Frame load ", "Frame point load ", "Area load ", "Static load case "))
            or "area load(s)" in item
            or "one-way load distribution" in item
            or item in (
                "JOINT LOADS",
                "FRAME LOADS",
                "AREA LOADS",
                "$POINT LOADS",
                "$LINE LOADS",
                "$AREA LOADS",
            )
        ):
            hits.append(item)
    return hits


def _dropped_area_mass_weight_mods(dropped_items: Sequence[str]) -> List[str]:
    return [item for item in dropped_items if "mass/weight modifiers" in item.lower()]


def _dropped_model_objects_for_mc01(dropped_items: Sequence[str]) -> List[str]:
    prefixes = (
        "Material ",
        "Frame section ",
        "Concrete section ",
        "Area section ",
        "Shell section ",
        "Static load case ",
        "Load case ",
        "Modal case ",
        "RSA case ",
        "Auto seismic pattern ",
        "Combination ",
        "Semi-rigid diaphragm",
        "Semi-rigid area diaphragms",
        "Area diaphragms",
        "Overlapping diaphragm",
    )
    direct = set(_dropped_joints(dropped_items))
    direct.update(_dropped_frames(dropped_items))
    direct.update(_dropped_areas(dropped_items))
    direct.update(_dropped_point_restraints(dropped_items))
    direct.update(_dropped_load_patterns(dropped_items))
    direct.update(_dropped_mass_sources(dropped_items))
    hits: List[str] = []
    for item in dropped_items:
        if item in direct or item.startswith(prefixes):
            hits.append(item)
    return hits


# ── Shared geometry & model helpers ──────────────────────────────────────────

def _dedup_objects(pairs: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    seen: Set[Tuple[str, str]] = set()
    out: List[Tuple[str, str]] = []
    for kind, obj_id in pairs:
        key = (str(kind), str(obj_id))
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _parse_python_list_suffix(text: str) -> List[str]:
    match = re.search(r"(\[[^\]]*\])", text)
    if match is None:
        return []
    try:
        val = ast.literal_eval(match.group(1))
    except (SyntaxError, ValueError):
        return []
    if isinstance(val, (list, tuple)):
        return [str(x) for x in val]
    return []


def _extract_mc01_objects(err: str) -> List[Tuple[str, str]]:
    """Extract canonical ``(kind, struct_core_id)`` pairs from a ``validate_structural_model`` message."""
    objs: List[Tuple[str, str]] = []

    if m := re.match(r"Duplicate Node ID found: '([^']+)'", err):
        objs.append(("joint", m.group(1)))
    elif m := re.match(r"Duplicate Material ID found: '([^']+)'", err):
        objs.append(("material", m.group(1)))
    elif m := re.match(r"Duplicate Section ID found: '([^']+)'", err):
        objs.append(("section", m.group(1)))
    elif m := re.match(r"Duplicate Element ID found: '([^']+)' \((shell element)\)", err):
        objs.append(("area", m.group(1)))
    elif m := re.match(r"Duplicate Element ID found: '([^']+)'", err):
        objs.append(("frame", m.group(1)))
    elif m := re.match(r"Duplicate Load Case ID found: '([^']+)'", err):
        objs.append(("load_pattern", m.group(1)))
    elif m := re.match(r"Duplicate Load Combination ID found: '([^']+)'", err):
        objs.append(("combination", m.group(1)))
    elif m := re.match(r"Duplicate group ID found: '([^']+)'", err):
        objs.append(("group", m.group(1)))
    elif m := re.match(r"Duplicate Story name found: '([^']+)'", err):
        objs.append(("story", m.group(1)))
    elif m := re.match(r"Duplicate Story elevation found: .*\(story '([^']+)'\)", err):
        objs.append(("story", m.group(1)))
    elif m := re.match(r"Duplicate Diaphragm ID found: '([^']+)'", err):
        objs.append(("diaphragm", m.group(1)))
    elif m := re.match(r"(?:Shell section|Section) '([^']+)' references missing material_id '([^']+)'", err):
        objs.extend([("section", m.group(1)), ("material", m.group(2))])
    elif m := re.match(r"Section '([^']+)' references missing \S+ '([^']+)'", err):
        objs.extend([("section", m.group(1)), ("material", m.group(2))])
    elif m := re.match(r"Section '([^']+)' \S+ '([^']+)' is a ", err):
        objs.extend([("section", m.group(1)), ("material", m.group(2))])
    elif m := re.match(r"Section '([^']+)' ", err):
        objs.append(("section", m.group(1)))
    elif m := re.match(r"Element '([^']+)' references missing (?:start_node|end_node) '([^']+)'", err):
        objs.extend([("frame", m.group(1)), ("joint", m.group(2))])
    elif m := re.match(r"Element '([^']+)' references missing section_id '([^']+)'", err):
        objs.extend([("frame", m.group(1)), ("section", m.group(2))])
    elif m := re.match(r"GeneralSection '([^']+)' on beam element '([^']+)' ", err):
        objs.extend([("frame", m.group(2)), ("section", m.group(1))])
    elif m := re.match(r"Element '([^']+)' has zero length between Node '([^']+)' and Node '([^']+)'", err):
        objs.extend([("frame", m.group(1)), ("joint", m.group(2)), ("joint", m.group(3))])
    elif m := re.match(r"Shell element '([^']+)' references missing shell section '([^']+)'", err):
        objs.extend([("area", m.group(1)), ("section", m.group(2))])
    elif m := re.match(r"Shell element '([^']+)' references missing node\(s\) ", err):
        objs.append(("area", m.group(1)))
        for nid in _parse_python_list_suffix(err):
            objs.append(("joint", nid))
    elif m := re.match(r"Shell element '([^']+)'", err):
        objs.append(("area", m.group(1)))
    elif m := re.match(r"(?:Duplicate support defined on Node|Support references missing node_id) '([^']+)'", err):
        objs.append(("joint", m.group(1)))
    elif m := re.match(r"Point load in Load Case '([^']+)' references missing node_id '([^']+)'", err):
        objs.extend([("load_pattern", m.group(1)), ("joint", m.group(2))])
    elif m := re.match(r"(?:Distributed load|Element point load) in Load Case '([^']+)' references missing element_id '([^']+)'", err):
        objs.extend([("load_pattern", m.group(1)), ("frame", m.group(2))])
    elif m := re.match(r"(?:Distributed load|Element point load) in Load Case '([^']+)' on element '([^']+)' ", err):
        objs.extend([("load_pattern", m.group(1)), ("frame", m.group(2))])
    elif m := re.match(r"Shell load in Load Case '([^']+)' references missing shell element\(s\) ", err):
        objs.append(("load_pattern", m.group(1)))
        for eid in _parse_python_list_suffix(err):
            objs.append(("area", eid))
    elif m := re.match(r"AreaLoad references missing node_id '([^']+)'", err):
        objs.append(("joint", m.group(1)))
    elif m := re.match(r"LoadCombination '([^']+)' references missing load_case_id '([^']+)'", err):
        objs.extend([("combination", m.group(1)), ("load_pattern", m.group(2))])
    elif m := re.match(r"MassSource '([^']+)' references missing load_case_id '([^']+)'", err):
        objs.extend([("mass_source", m.group(1)), ("load_pattern", m.group(2))])
    elif m := re.match(r"Group '([^']+)' (?:contains duplicate|references missing) (node|element|shell element)\(s\) ", err):
        objs.append(("group", m.group(1)))
        kind_map = {"node": "joint", "element": "frame", "shell element": "area"}
        mkind = kind_map[m.group(2)]
        for mid in _parse_python_list_suffix(err):
            objs.append((mkind, mid))
    elif m := re.match(r"Story '([^']+)' ", err):
        objs.append(("story", m.group(1)))
    elif m := re.match(r"Node '([^']+)' is assigned to multiple diaphragms \('([^']+)' and '([^']+)'\)", err):
        objs.extend([("joint", m.group(1)), ("diaphragm", m.group(2)), ("diaphragm", m.group(3))])
    elif m := re.match(r"Node '([^']+)' is an unconnected joint of rigid diaphragm '([^']+)' ", err):
        objs.extend([("joint", m.group(1)), ("diaphragm", m.group(2))])
    elif m := re.match(r"Node '([^']+)' ", err):
        objs.append(("joint", m.group(1)))
    elif m := re.match(r"Diaphragm '([^']+)' .* node '([^']+)' ", err):
        objs.extend([("diaphragm", m.group(1)), ("joint", m.group(2))])
    elif m := re.match(r"Diaphragm '([^']+)' references missing node\(s\) ", err):
        objs.append(("diaphragm", m.group(1)))
        for nid in _parse_python_list_suffix(err):
            objs.append(("joint", nid))
    elif m := re.match(r"Diaphragm '([^']+)'", err):
        objs.append(("diaphragm", m.group(1)))
    elif m := re.match(r"ResponseSpectrumAnalysis '([^']+)' .* diaphragm '([^']+)'", err):
        objs.extend([("analysis_case", m.group(1)), ("diaphragm", m.group(2))])
    elif m := re.match(r"ResponseSpectrumAnalysis '([^']+)'", err):
        objs.append(("analysis_case", m.group(1)))

    return _dedup_objects(objs)


def _node_coords_map(model: Any) -> Dict[str, Tuple[float, float, float]]:
    return {
        str(n.id): (float(n.x), float(n.y), float(getattr(n, "z", 0.0)))
        for n in model.nodes
    }


def _active_support_nodes(model: Any) -> Set[str]:
    active: Set[str] = set()
    for sup in model.supports:
        if (
            bool(sup.ux)
            or bool(sup.uy)
            or bool(sup.uz)
            or bool(sup.rx)
            or bool(sup.ry)
            or bool(sup.rz)
            or float(sup.kx) > 0.0
            or float(sup.ky) > 0.0
            or float(sup.kz) > 0.0
            or float(sup.krx) > 0.0
            or float(sup.kry) > 0.0
            or float(sup.krz) > 0.0
        ):
            active.add(str(sup.node_id))
    return active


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


def _point_on_shell(
    pt: Tuple[float, float, float],
    verts: Sequence[Tuple[float, float, float]],
) -> bool:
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


def _resolve_model_units(project: Project, read_report: ModelReadReport) -> Any:
    if project.metadata is not None and project.metadata.units is not None:
        return project.metadata.units
    if project.model is not None and project.model.units is not None:
        return project.model.units
    if read_report.units:
        return parse_units(read_report.units)
    return None


def _has_explicit_loads(lc: Any) -> bool:
    return bool(
        lc.point_loads
        or any(not dl.is_self_weight for dl in lc.element_loads)
        or lc.element_point_loads
        or any(not sl.is_self_weight for sl in lc.shell_loads)
        or lc.area_loads
    )


# ── Checks MC01–MC06 ─────────────────────────────────────────────────────────

def check_mc01(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC01 — Model integrity (duplicate IDs, missing references, zero-length elements, shell shape errors).

    Reuses ``struct_core.validate_structural_model(model, raise_error=False)``.

    Rule 8 (dropped items making MC01 partial or not checked):
    - Not checked: empty model when joints were dropped (``Joint ...``, ``Point ...``, ``JOINT COORDINATES``,
      ``$POINT COORDINATES``, ``CONNECTIVITY - JOINT``).
    - Skipped per-reference / emitted as ``NotChecked``: a ``LoadCombination`` or ``MassSource`` term referencing an
      item in ``read_report.inventory`` that was dropped on partial import, or missing supports when restraints or
      joints were dropped (``Restraint ...``, ``Point springs``, ``ADDRESTRAINT``, ``JOINT RESTRAINT ASSIGNMENTS``).
    - Partial (reported in ``NotChecked``): any dropped model object (joints, frames, areas, restraints, materials,
      sections, load patterns, load/modal/RSA/auto-seismic cases, combinations, diaphragms, mass sources) is excluded
      from ``StructuralModel`` and therefore not validated by ``validate_structural_model``.
    """
    model = project.model
    dropped = read_report.dropped_items
    dropped_joints = _dropped_joints(dropped)
    if not model.nodes and dropped_joints:
        return (
            [],
            [
                NotChecked(
                    item="MC01",
                    reason=(
                        "Joints were dropped on import and no nodes were imported; model integrity was not checked "
                        f"({'; '.join(dropped_joints[:5])})."
                    ),
                )
            ],
        )

    errors = validate_structural_model(model, raise_error=False)

    analysis_case_ids = {str(ac.id) for ac in model.analysis_cases}
    combo_ids = {str(c.id) for c in model.load_combinations}
    inv_pattern_ids = {lp.name for lp in read_report.inventory.load_patterns}
    inv_case_ids = {ac.name for ac in read_report.inventory.analysis_cases}
    inv_combo_ids = {c.name for c in read_report.inventory.combinations}
    inv_all_cases = inv_pattern_ids | inv_case_ids | inv_combo_ids

    dropped_restraints = _dropped_any_restraints(dropped)
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []

    for err in errors:
        comb_match = re.match(r"LoadCombination '([^']+)' references missing load_case_id '([^']+)'", err)
        if comb_match is not None:
            cid, ref = comb_match.group(1), comb_match.group(2)
            if ref in analysis_case_ids or ref in combo_ids:
                # CSI combinations may reference RSA/modal analysis cases or nested combinations.
                continue
            if ref in inv_all_cases:
                not_checked.append(
                    NotChecked(
                        item=f"MC01 (combination {cid})",
                        reason=(
                            f"Combination '{cid}' references '{ref}', which exists in the program inventory but "
                            "was dropped on import; that reference was not checked."
                        ),
                    )
                )
                continue

        ms_match = re.match(r"MassSource '([^']+)' references missing load_case_id '([^']+)'", err)
        if ms_match is not None:
            mid, ref = ms_match.group(1), ms_match.group(2)
            if ref in inv_pattern_ids:
                not_checked.append(
                    NotChecked(
                        item=f"MC01 (mass source {mid})",
                        reason=(
                            f"Mass source '{mid}' references load pattern '{ref}', which exists in the program "
                            "inventory but was dropped on import; that reference was not checked."
                        ),
                    )
                )
                continue

        if err == "Model contains nodes but has no supports (unconstrained mechanism)" and (
            dropped_restraints or dropped_joints
        ):
            not_checked.append(
                NotChecked(
                    item="MC01 (supports)",
                    reason=(
                        "No supports were imported, but restraint or joint items were dropped on import; support "
                        "presence was not checked."
                    ),
                )
            )
            continue

        findings.append(
            ModelCheckFinding(
                check_id="MC01",
                severity="error",
                objects=_extract_mc01_objects(err),
                clause="Model consistency",
                message=err,
            )
        )

    dropped_objs = _dropped_model_objects_for_mc01(dropped)
    if dropped_objs:
        sample = "; ".join(dropped_objs[:5]) + ("..." if len(dropped_objs) > 5 else "")
        not_checked.append(
            NotChecked(
                item="MC01 (dropped objects)",
                reason=(
                    f"{len(dropped_objs)} dropped item(s) were not imported into StructuralModel and were not "
                    f"checked for model integrity ({sample})."
                ),
            )
        )

    return findings, not_checked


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
    Default tolerance: ``defaults.COINCIDENT_TOLERANCE`` (0.001 m, approved 27 November 2026), converted to the
    model's length unit and recorded in ``defaults_applied`` and ``project.defaults_applied``.

    Rule 8 (dropped items making MC02 partial or not checked):
    - Not checked: any dropped frame or area connectivity/object (``Frame ...``, ``Line connectivity ...``,
      ``Area ...``, ``Area connectivity ...``, ``with >4 joints``, ``(unsupported section)``, ``shell element(s)``,
      ``CONNECTIVITY - FRAME``, ``CONNECTIVITY - AREA``, ``$LINE CONNECTIVITIES``, ``$AREA CONNECTIVITIES``), because
      two nearby joints could be connected by a dropped element.
    - Not checked when ``coincident_tolerance`` is omitted and model units are missing.
    - Partial (reported in ``NotChecked``): dropped joints (``Joint ...``, ``Point ...``, ``JOINT COORDINATES``,
      ``$POINT COORDINATES``) are absent from ``model.nodes`` and therefore not checked.
    """
    dropped = read_report.dropped_items
    dropped_elems = _dropped_frames(dropped) + _dropped_areas(dropped)
    if dropped_elems:
        sample = "; ".join(dropped_elems[:5]) + ("..." if len(dropped_elems) > 5 else "")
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

    units = _resolve_model_units(project, read_report)
    if coincident_tolerance is None:
        if units is None:
            return (
                [],
                [
                    NotChecked(
                        item="MC02",
                        reason=(
                            "Model units are not defined, so default coincident_tolerance (0.001 m) cannot be "
                            "converted to the model's length unit."
                        ),
                    )
                ],
            )
        tol = float(defaults.COINCIDENT_TOLERANCE.in_units(units))
        tol_unit = unit_label(units, "length")
        rec = defaults.COINCIDENT_TOLERANCE.record(applies_to="MC02", model_units=units)
        if defaults_applied is not None:
            defaults_applied.append(rec)
        existing_keys = {
            (d.name, d.applies_to, d.value, d.unit)
            for d in project.defaults_applied
        }
        if (rec.name, rec.applies_to, rec.value, rec.unit) not in existing_keys:
            project.defaults_applied.append(rec)
        default_note = (
            f" [default: {defaults.COINCIDENT_TOLERANCE.value:g} {defaults.COINCIDENT_TOLERANCE.unit}]"
        )
    else:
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
        tol = float(coincident_tolerance)
        tol_unit = unit_label(units, "length") if units is not None else "model length units"
        default_note = ""

    model = project.model
    connected_pairs: Set[Tuple[str, str]] = set()
    for el in model.elements:
        a, b = str(el.start_node), str(el.end_node)
        connected_pairs.add((a, b) if a <= b else (b, a))
    for sh in model.shell_elements:
        nids = [str(nid) for nid in sh.node_ids]
        for idx, u in enumerate(nids):
            for v in nids[idx + 1 :]:
                connected_pairs.add((u, v) if u <= v else (v, u))

    nodes = list(model.nodes)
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
                                            f"Joints '{pair_key[0]}' and '{pair_key[1]}' are {dist:.6g} {tol_unit} "
                                            f"apart (closer than coincident_tolerance = {tol:.6g} {tol_unit}"
                                            f"{default_note}) and share no frame or shell element."
                                        ),
                                    ),
                                )
                            )

    raw_findings.sort(key=lambda item: item[0])
    findings = [item[1] for item in raw_findings]

    not_checked: List[NotChecked] = []
    dropped_joints = _dropped_joints(dropped)
    if dropped_joints:
        sample = "; ".join(dropped_joints[:5]) + ("..." if len(dropped_joints) > 5 else "")
        not_checked.append(
            NotChecked(
                item="MC02 (dropped joints)",
                reason=f"Dropped joints were not imported and could not be checked ({sample}).",
            )
        )

    return findings, not_checked


def check_mc03(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC03 — Joints with no frame or shell element, no support, and no added mass.

    A joint counts as connected when a frame or shell ends at it, when it has a support/spring or non-zero added
    mass, or when the program connects it by frame auto-meshing reported in ``read_report.messages`` (``AtJoints(...)``).
    When frame or area auto-meshing was dropped on import and a candidate joint lies on a frame span or on a shell
    edge/interior, the joint is recorded in ``NotChecked`` rather than flagged as a false finding.

    Rule 8 (dropped items making MC03 partial or not checked):
    - Not checked: any dropped frames, areas, point restraints/springs, or joint added mass (``Frame ...``,
      ``Area ...``, ``Restraint ...``, ``Point springs``, ``Joint added mass ...``, ``Point mass ...``), because an
      apparently orphan joint could carry one of those dropped assignments.
    - Per-joint ``NotChecked`` (never a finding): candidate joint lying strictly on a frame span when frame
      auto-meshing was dropped (``Frame auto-meshing``, ``FRAME AUTO MESH ASSIGNMENTS``,
      ``LINE ASSIGNMENTS - AUTO MESH``), or lying on a shell edge/interior when area auto-meshing was dropped
      (``Area auto-meshing``, ``AREA AUTO MESH ASSIGNMENTS``).
    - Partial (reported in ``NotChecked``): dropped joints were not imported and therefore not checked.
    """
    dropped = read_report.dropped_items
    blockers = (
        _dropped_frames(dropped)
        + _dropped_areas(dropped)
        + _dropped_point_restraints(dropped)
        + _dropped_joint_mass(dropped)
    )
    if blockers:
        sample = "; ".join(blockers[:5]) + ("..." if len(blockers) > 5 else "")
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

    frame_mesh_dropped = bool(_dropped_frame_auto_mesh(dropped))
    area_mesh_dropped = bool(_dropped_area_auto_mesh(dropped))
    coords = _node_coords_map(model)

    frame_segments: List[Tuple[str, str, str, Tuple[float, float, float], Tuple[float, float, float]]] = []
    for el in model.elements:
        sid = str(el.start_node)
        eid = str(el.end_node)
        if sid in coords and eid in coords:
            frame_segments.append((str(el.id), sid, eid, coords[sid], coords[eid]))

    shell_polys: List[Tuple[str, Set[str], List[Tuple[float, float, float]]]] = []
    for sh in model.shell_elements:
        nids = [str(nid) for nid in sh.node_ids]
        if all(nid in coords for nid in nids):
            shell_polys.append((str(sh.id), set(nids), [coords[nid] for nid in nids]))

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []

    for node in model.nodes:
        nid = str(node.id)
        if nid in connected_joints:
            continue
        pt = coords[nid]

        hit_frames = [
            fid
            for fid, sid, eid, a, b in frame_segments
            if nid not in (sid, eid) and CsiFileReader._point_strictly_on_segment(pt, a, b)
        ]
        if hit_frames:
            if nid in at_joints_reported:
                # Reported in read_report.messages as connected by frame auto-meshing AtJoints.
                continue
            if frame_mesh_dropped:
                not_checked.append(
                    NotChecked(
                        item=f"MC03 (joint {nid})",
                        reason=(
                            f"Joint '{nid}' lies on frame span(s) {hit_frames}, and frame auto-meshing was dropped "
                            "on import; connectivity via auto-meshing was not checked."
                        ),
                    )
                )
                continue

        hit_shells = [
            sh_id
            for sh_id, sh_nids, verts in shell_polys
            if nid not in sh_nids and _point_on_shell(pt, verts)
        ]
        if hit_shells and area_mesh_dropped:
            not_checked.append(
                NotChecked(
                    item=f"MC03 (joint {nid})",
                    reason=(
                        f"Joint '{nid}' lies on shell element(s) {hit_shells}, and area auto-meshing was dropped "
                        "on import; connectivity via auto-meshing was not checked."
                    ),
                )
            )
            continue

        findings.append(
            ModelCheckFinding(
                check_id="MC03",
                severity="warning",
                objects=[("joint", nid)],
                clause="Modeling error",
                message=f"Joint '{nid}' has no frame or shell element, no support, and no added mass.",
            )
        )

    dropped_joints = _dropped_joints(dropped)
    if dropped_joints:
        sample = "; ".join(dropped_joints[:5]) + ("..." if len(dropped_joints) > 5 else "")
        not_checked.append(
            NotChecked(
                item="MC03 (dropped joints)",
                reason=f"Dropped joints were not imported and could not be checked ({sample}).",
            )
        )

    return findings, not_checked


def check_mc04(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC04 — Restraints: no restrained joint, or no support restraining one of the global translations UX, UY, UZ.

    Rigid diaphragm constraints are not restraints. Both fixed DOFs (``ux``, ``uy``, ``uz``) and positive translational
    spring stiffnesses (``kx``, ``ky``, ``kz``) count as translational restraints. For 2D models (Y vertical), only UX
    and UY are required. A full rigid-body and internal mechanism check is deferred and always listed in ``NotChecked``.

    Rule 8 (dropped items making MC04 partial or not checked):
    - Not checked (when no imported support restrains a required direction): any dropped restraints or joints
      (``Restraint ...``, ``Point springs``, ``Support springs``, ``ADDRESTRAINT``, ``JOINT RESTRAINT ASSIGNMENTS``,
      ``JOINT SPRING ASSIGNMENTS``, ``$POINT ASSIGNS``, or dropped joints), because the dropped restraint may provide
      the missing global translation restraint.
    - Partial (reported in ``NotChecked``): when restraints/joints were dropped but all required global translations
      are already restrained by imported supports.
    """
    model = project.model
    not_checked: List[NotChecked] = [
        NotChecked(
            item="MC04 (full mechanism check)",
            reason=(
                "Only global translational restraint counts (UX, UY, UZ) are checked; full rigid-body and internal "
                "mechanism check is deferred to a later stage."
            ),
        )
    ]

    is_2d = getattr(model, "dimension", None) == "2D" or getattr(model, "vertical_axis", None) == "Y"
    if is_2d:
        required_axes: Tuple[Tuple[str, str, str], ...] = (("UX", "ux", "kx"), ("UY", "uy", "ky"))
    else:
        required_axes = (("UX", "ux", "kx"), ("UY", "uy", "ky"), ("UZ", "uz", "kz"))

    node_ids = {str(n.id) for n in model.nodes}
    active_supports = [
        sup
        for sup in model.supports
        if str(sup.node_id) in node_ids
        and (
            bool(sup.ux)
            or bool(sup.uy)
            or bool(sup.uz)
            or bool(sup.rx)
            or bool(sup.ry)
            or bool(sup.rz)
            or float(sup.kx) > 0.0
            or float(sup.ky) > 0.0
            or float(sup.kz) > 0.0
            or float(sup.krx) > 0.0
            or float(sup.kry) > 0.0
            or float(sup.krz) > 0.0
        )
    ]

    missing_dirs = [
        label
        for label, dof_field, spring_field in required_axes
        if not any(bool(getattr(sup, dof_field)) or float(getattr(sup, spring_field)) > 0.0 for sup in active_supports)
    ]

    dropped = read_report.dropped_items
    dropped_restraints = _dropped_any_restraints(dropped) + _dropped_joints(dropped)
    if dropped_restraints:
        sample = "; ".join(dropped_restraints[:5]) + ("..." if len(dropped_restraints) > 5 else "")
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


def check_mc05(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC05 — Self-weight load patterns, from ``read_report.inventory.load_patterns`` as the program states them.

    - Warning if no load pattern carries self-weight (``self_weight_multiplier != 0``).
    - Error if more than one load pattern carries self-weight (counted more than once in combinations that include
      multiple self-weight patterns).

    Rule 8 (dropped items making MC05 partial or not checked):
    - Not checked (when 0 or 1 self-weight patterns are present): any dropped load pattern (``Load pattern ...``,
      ``LOAD PATTERN DEFINITIONS``, ``$LOADPATTERNS``, ``Malformed line in $LOADPATTERNS``), because a dropped
      pattern could carry self-weight.
    - Partial (reported in ``NotChecked``): when 2+ self-weight patterns are already in the inventory and additional
      load patterns were dropped.
    """
    # ASCE 7-22 §2.3 (p. 7; PDF p. 68) and §3.1.1 (p. 11; PDF p. 72): dead load D includes the weight of all materials
    # of construction incorporated into the building.
    del project  # MC05 evaluates the program-stated load-pattern inventory directly.
    dropped = read_report.dropped_items
    dropped_lp = _dropped_load_patterns(dropped)
    inv_patterns = read_report.inventory.load_patterns
    sw_patterns = [lp for lp in inv_patterns if abs(float(lp.self_weight_multiplier)) > _ZERO_TOL]

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []

    if len(sw_patterns) > 1:
        names = ", ".join(f"'{lp.name}' ({lp.self_weight_multiplier:g})" for lp in sw_patterns)
        findings.append(
            ModelCheckFinding(
                check_id="MC05",
                severity="error",
                objects=[("load_pattern", lp.name) for lp in sw_patterns],
                clause="ASCE 7-22 §2.3, §3.1.1",
                message=(
                    f"More than one load pattern carries self-weight ({names}); self-weight is counted more than "
                    "once in any load combination that includes more than one of them."
                ),
            )
        )
        if dropped_lp:
            sample = "; ".join(dropped_lp[:5]) + ("..." if len(dropped_lp) > 5 else "")
            not_checked.append(
                NotChecked(
                    item="MC05 (dropped load patterns)",
                    reason=f"Additional load pattern(s) were dropped on import and not checked ({sample}).",
                )
            )
        return findings, not_checked

    if dropped_lp:
        sample = "; ".join(dropped_lp[:5]) + ("..." if len(dropped_lp) > 5 else "")
        not_checked.append(
            NotChecked(
                item="MC05",
                reason=(
                    "Load pattern(s) were dropped on import, so self-weight pattern coverage cannot be verified "
                    f"({sample})."
                ),
            )
        )
        return [], not_checked

    if not sw_patterns:
        findings.append(
            ModelCheckFinding(
                check_id="MC05",
                severity="warning",
                objects=[],
                clause="ASCE 7-22 §2.3, §3.1.1",
                message="No load pattern carries self-weight (self_weight_multiplier != 0).",
            )
        )

    return findings, not_checked


def check_mc06(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC06 — Mass source check from ``read_report.inventory.mass_sources`` (not the mapped ``struct_core.MassSource``).

    Evaluates the default mass source (listing any non-default mass sources in ``NotChecked``) against ASCE 7-22
    §12.7.2 (p. 123; PDF p. 184):
    - Error: element self-mass is enabled (``include_elements=True``) AND a self-weight load pattern is included in
      ``loads`` (element mass counted twice).
    - Warning: dead or superimposed dead pattern carrying loads (or carrying self-weight when ``include_elements`` is
      False) is omitted from the mass source, or included with multiplier < 1.0.
    - Warning (live load per ASCE 7-22 §12.7.2 Item 1 and Exception (b)):
      * Ordinary floor live load or roof live load is included in the mass source (ASCE 7-22 §12.7.2 includes >= 25%
        of floor live load only in storage areas, and Exception (b) excludes public garages and open parking).
      * Storage live load carrying loads is omitted from the mass source or included with multiplier < 0.25.

    Rule 8 (dropped items making MC06 partial or not checked):
    - Not checked: no mass source in inventory, no unique default among multiple mass sources, or the default mass
      source (or mass-source table) was dropped (``Mass source ...``, ``MASS SOURCE``, ``$MASS SOURCE``).
    - Per-pattern ``NotChecked``: dead, superimposed dead, or storage live pattern with no imported explicit loads
      and no self-weight when gravity loads, frames, or areas were dropped (``Joint load ...``, ``Frame load ...``,
      ``Area load ...``, ``area load(s)``, ``one-way load distribution``, dropped frames/areas).
    - Partial (reported in ``NotChecked``): non-default mass sources, dropped load patterns, or dropped area
      mass/weight modifiers (``mass/weight modifiers``).
    """
    # ASCE 7-22 §12.7.2 (p. 123; PDF p. 184):
    # Effective seismic weight W includes dead load above the base plus:
    #   1. >= 25% of floor live load in storage areas (Exception (b): public garages / open parking excluded);
    #   2. Partition weight (actual or >= 10 psf / 0.48 kN/m^2 where required by §4.3.2);
    #   3. Total operating weight of permanent equipment;
    #   4. 15% of uniform design snow load where flat roof snow load Pf > 45 psf (2.16 kN/m^2);
    #   5. Weight of landscaping and similar materials at roof gardens (§3.1.4);
    #   6. Weight of fluids and bulk material expected during normal use.
    dropped = read_report.dropped_items
    dropped_ms = _dropped_mass_sources(dropped)
    inv_ms = read_report.inventory.mass_sources
    inv_patterns = read_report.inventory.load_patterns

    if not inv_ms:
        if dropped_ms:
            sample = "; ".join(dropped_ms[:5]) + ("..." if len(dropped_ms) > 5 else "")
            return (
                [],
                [
                    NotChecked(
                        item="MC06",
                        reason=f"Mass source definition was dropped on import and was not checked ({sample}).",
                    )
                ],
            )
        return (
            [],
            [NotChecked(item="MC06", reason="No mass source is recorded in the program inventory.")],
        )

    not_checked: List[NotChecked] = []
    default_ms_list = [ms for ms in inv_ms if ms.is_default]
    if len(default_ms_list) == 1:
        active_ms = default_ms_list[0]
        for other in inv_ms:
            if other is not active_ms:
                not_checked.append(
                    NotChecked(
                        item=f"MC06 (mass source {other.name})",
                        reason=(
                            f"Mass source '{other.name}' is not the program's default mass source "
                            f"('{active_ms.name}') and was not checked."
                        ),
                    )
                )
    elif len(inv_ms) == 1:
        active_ms = inv_ms[0]
    else:
        return (
            [],
            [
                NotChecked(
                    item="MC06",
                    reason="Multiple mass sources are defined and no unique default mass source is marked.",
                )
            ],
        )

    active_ms_dropped = [
        item
        for item in dropped_ms
        if item in ("MASS SOURCE", "$MASS SOURCE", "Malformed line in $MASS SOURCE", "MASS SOURCE DEFINITIONS")
        or active_ms.name.lower() in item.lower()
    ]
    if active_ms_dropped:
        return (
            [],
            [
                NotChecked(
                    item="MC06",
                    reason=(
                        f"Default mass source '{active_ms.name}' could not be imported cleanly "
                        f"({'; '.join(active_ms_dropped)}) and was not checked."
                    ),
                )
            ],
        )

    dropped_lp = _dropped_load_patterns(dropped)
    if dropped_lp:
        sample = "; ".join(dropped_lp[:5]) + ("..." if len(dropped_lp) > 5 else "")
        not_checked.append(
            NotChecked(
                item="MC06 (dropped load patterns)",
                reason=f"Dropped load pattern(s) were not checked against '{active_ms.name}' ({sample}).",
            )
        )

    dropped_mw = _dropped_area_mass_weight_mods(dropped)
    if dropped_mw:
        sample = "; ".join(dropped_mw[:5]) + ("..." if len(dropped_mw) > 5 else "")
        not_checked.append(
            NotChecked(
                item="MC06 (area mass/weight modifiers)",
                reason=(
                    "Area mass/weight modifiers were dropped on import, so element mass scaling on those areas was "
                    f"not checked ({sample})."
                ),
            )
        )

    model = project.model
    lc_by_upper: Dict[str, Any] = {str(lc.id).upper(): lc for lc in model.load_cases}
    sw_upper: Set[str] = {
        lp.name.upper() for lp in inv_patterns if abs(float(lp.self_weight_multiplier)) > _ZERO_TOL
    }

    active_load_mult: Dict[str, float] = {}
    if active_ms.include_loads:
        for msl in active_ms.loads:
            key = msl.load_pattern.upper()
            prev = active_load_mult[key] if key in active_load_mult else 0.0
            active_load_mult[key] = prev + float(msl.multiplier)

    findings: List[ModelCheckFinding] = []

    # 1. Double-counted self-mass: element self-mass ON + self-weight pattern in mass source loads
    if active_ms.include_elements and active_ms.include_loads:
        seen_double: Set[str] = set()
        for msl in active_ms.loads:
            key = msl.load_pattern.upper()
            if abs(float(msl.multiplier)) > _ZERO_TOL and key in sw_upper and key not in seen_double:
                seen_double.add(key)
                findings.append(
                    ModelCheckFinding(
                        check_id="MC06",
                        severity="error",
                        objects=[("mass_source", active_ms.name), ("load_pattern", msl.load_pattern)],
                        clause="ASCE 7-22 §12.7.2",
                        message=(
                            f"Mass source '{active_ms.name}' enables element self-mass and also includes self-weight "
                            f"load pattern '{msl.load_pattern}' (multiplier {float(msl.multiplier):g}); element mass "
                            "is counted twice."
                        ),
                    )
                )

    dropped_load_data = _dropped_gravity_loads(dropped) + _dropped_areas(dropped) + _dropped_frames(dropped)
    has_dropped_loads = bool(dropped_load_data)

    # 2. Check each inventory load pattern against ASCE 7-22 §12.7.2
    for lp in inv_patterns:
        key = lp.name.upper()
        lc = lc_by_upper[key] if key in lc_by_upper else None
        has_sw = key in sw_upper
        has_explicit = _has_explicit_loads(lc) if lc is not None else False
        mult = active_load_mult[key] if key in active_load_mult else 0.0
        in_ms = abs(mult) > _ZERO_TOL

        # Classify pattern type using program_type first, then imported LoadCase.load_type
        load_type: Optional[str] = None
        if lp.program_type is not None and lp.program_type.strip():
            mapped, recognized = load_type_from_csi(lp.program_type)
            if recognized:
                load_type = mapped
                if load_type == "live" and (
                    "storage" in lp.name.lower()
                    or (lc is not None and getattr(lc, "load_type", None) == "storage_live")
                ):
                    load_type = "storage_live"
        if load_type is None and lc is not None and getattr(lc, "load_type", None):
            load_type = lc.load_type

        if load_type in ("dead", "super_dead"):
            if not in_ms:
                if has_explicit:
                    findings.append(
                        ModelCheckFinding(
                            check_id="MC06",
                            severity="warning",
                            objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                            clause="ASCE 7-22 §12.7.2",
                            message=(
                                f"Dead/superimposed dead pattern '{lp.name}' carries loads but is not included in "
                                f"mass source '{active_ms.name}'."
                            ),
                        )
                    )
                elif has_sw and not active_ms.include_elements:
                    findings.append(
                        ModelCheckFinding(
                            check_id="MC06",
                            severity="warning",
                            objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                            clause="ASCE 7-22 §12.7.2",
                            message=(
                                f"Mass source '{active_ms.name}' disables element self-mass and omits self-weight "
                                f"dead pattern '{lp.name}', so structural self-weight is omitted from seismic weight."
                            ),
                        )
                    )
                elif not has_sw and has_dropped_loads:
                    not_checked.append(
                        NotChecked(
                            item=f"MC06 (load pattern {lp.name})",
                            reason=(
                                f"Dead/superimposed dead pattern '{lp.name}' has no imported explicit loads, and "
                                "load or element data were dropped on import; omission from mass source was not checked."
                            ),
                        )
                    )
            elif mult < 1.0 - _ZERO_TOL:
                findings.append(
                    ModelCheckFinding(
                        check_id="MC06",
                        severity="warning",
                        objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                        clause="ASCE 7-22 §12.7.2",
                        message=(
                            f"Dead/superimposed dead pattern '{lp.name}' has multiplier {mult:g} (< 1.0) in mass "
                            f"source '{active_ms.name}'; effective seismic weight W includes 100% of dead load."
                        ),
                    )
                )

        elif load_type == "storage_live":
            if not in_ms:
                if has_explicit:
                    findings.append(
                        ModelCheckFinding(
                            check_id="MC06",
                            severity="warning",
                            objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                            clause="ASCE 7-22 §12.7.2 Item 1",
                            message=(
                                f"Storage live load pattern '{lp.name}' carries loads but is not included in mass "
                                f"source '{active_ms.name}'; ASCE 7-22 §12.7.2 Item 1 requires at least 25% of "
                                "storage floor live load (unless Exception (a) <= 5% applies)."
                            ),
                        )
                    )
                elif has_dropped_loads:
                    not_checked.append(
                        NotChecked(
                            item=f"MC06 (load pattern {lp.name})",
                            reason=(
                                f"Storage live pattern '{lp.name}' has no imported loads, and load/element data were "
                                "dropped on import; omission from mass source was not checked."
                            ),
                        )
                    )
            elif mult < _MIN_STORAGE_LIVE_MASS_FACTOR - _ZERO_TOL:
                findings.append(
                    ModelCheckFinding(
                        check_id="MC06",
                        severity="warning",
                        objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                        clause="ASCE 7-22 §12.7.2 Item 1",
                        message=(
                            f"Storage live load pattern '{lp.name}' has multiplier {mult:g} (< 0.25) in mass source "
                            f"'{active_ms.name}'; ASCE 7-22 §12.7.2 Item 1 requires at least 25%."
                        ),
                    )
                )

        elif load_type == "live":
            if in_ms:
                findings.append(
                    ModelCheckFinding(
                        check_id="MC06",
                        severity="warning",
                        objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                        clause="ASCE 7-22 §12.7.2 Item 1",
                        message=(
                            f"Floor live load pattern '{lp.name}' is included in mass source '{active_ms.name}' "
                            f"(multiplier {mult:g}); ASCE 7-22 §12.7.2 includes floor live load (>= 25%) only for "
                            "storage areas, and Exception (b) excludes public garages and open parking structures."
                        ),
                    )
                )

        elif load_type == "roof_live":
            if in_ms:
                findings.append(
                    ModelCheckFinding(
                        check_id="MC06",
                        severity="warning",
                        objects=[("mass_source", active_ms.name), ("load_pattern", lp.name)],
                        clause="ASCE 7-22 §12.7.2",
                        message=(
                            f"Roof live load pattern '{lp.name}' is included in mass source '{active_ms.name}' "
                            f"(multiplier {mult:g}); ASCE 7-22 §12.7.2 does not include roof live load Lr in W."
                        ),
                    )
                )

    return findings, not_checked


# ── Registry & Runner ────────────────────────────────────────────────────────

CHECK_REGISTRY: Dict[str, CheckSpec] = {
    "MC01": CheckSpec(
        check_id="MC01",
        title="Model integrity",
        basis="Model consistency (struct_core.validate_structural_model)",
        func=check_mc01,
    ),
    "MC02": CheckSpec(
        check_id="MC02",
        title="Coincident unconnected joints",
        basis="Modeling error (members meant to meet do not)",
        func=check_mc02,
    ),
    "MC03": CheckSpec(
        check_id="MC03",
        title="Unconnected orphan joints",
        basis="Modeling error (joint with no element, support, or mass)",
        func=check_mc03,
    ),
    "MC04": CheckSpec(
        check_id="MC04",
        title="Support restraints",
        basis="Structural stability (global translational restraints UX, UY, UZ)",
        func=check_mc04,
    ),
    "MC05": CheckSpec(
        check_id="MC05",
        title="Self-weight load patterns",
        basis="ASCE 7-22 §2.3, §3.1.1 (dead load D)",
        func=check_mc05,
    ),
    "MC06": CheckSpec(
        check_id="MC06",
        title="Mass source definition",
        basis="ASCE 7-22 §12.7.2 (effective seismic weight W)",
        func=check_mc06,
    ),
}


def run_checks(
    project: Project,
    read_report: ModelReadReport,
    *,
    check_ids: Optional[Sequence[str]] = None,
    coincident_tolerance: Optional[float] = None,
    defaults_applied: Optional[List[AppliedDefault]] = None,
) -> ModelCheckReport:
    """
    Run registered deterministic model checks (all checks when ``check_ids`` is ``None``) and return a
    :class:`struct_core.ModelCheckReport`.
    """
    if check_ids is None:
        selected_ids = list(CHECK_REGISTRY.keys())
    else:
        selected_ids = [str(cid).strip().upper() for cid in check_ids]
        unknown = [cid for cid in selected_ids if cid not in CHECK_REGISTRY]
        if unknown:
            raise ValueError(
                f"Unknown model check ID(s): {unknown}. Available checks: {list(CHECK_REGISTRY.keys())}."
            )

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    for cid in selected_ids:
        spec = CHECK_REGISTRY[cid]
        if cid == "MC02":
            c_findings, c_not_checked = check_mc02(
                project,
                read_report,
                coincident_tolerance=coincident_tolerance,
                defaults_applied=defaults_applied,
            )
        else:
            c_findings, c_not_checked = spec.func(project, read_report)
        findings.extend(c_findings)
        not_checked.extend(c_not_checked)

    return ModelCheckReport(
        read_report=read_report,
        findings=findings,
        not_checked=not_checked,
    )
