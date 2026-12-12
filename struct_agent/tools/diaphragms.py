"""
Rigid floor diaphragms on the named stories of a 3D model.

``define_rigid_diaphragms`` is the public tool: it defines one rigid Z-diaphragm per story named, keeps the
diaphragms of the other stories, and reports the ASCE 7-22 §12.3.1.2 conditions of each story. The 3D model
builders (``create_frame_model``, ``create_model_from_plan_draft``) decide whether to define diaphragms
(``builder_rigid_diaphragms``) and define them through the same core, :func:`_define_story_diaphragms`. The
§12.3.1.2 and Table 12.3-1 conditions are evaluated by ``struct_load``'s checker.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple, Union

from struct_core import (
    AppliedDefault,
    Diaphragm,
    StructuralModel,
    in_plane_support_dofs,
    validate_structural_model_issues,
    vertical_axis,
)
from struct_load import elevated_floors
from struct_load.codes.asce7_diaphragm import check_rigid_diaphragm_eligibility as _check_rigid_diaphragm_eligibility

from .base import AgentError, ToolResult

if TYPE_CHECKING:  # the checker's result type, not re-exported here (struct_load/tests/test_diaphragms.py, D7)
    from struct_load.codes.asce7_diaphragm import RigidDiaphragmEligibility

_TOOL = "define_rigid_diaphragms"
_ALL_STORIES = "all"
_SPAN_TO_DEPTH_LIMIT = 3.0  # ASCE 7-22 §12.3.1.2 (p. 117)
_CLAUSE = "ASCE 7-22 §12.3.1.2 (p. 117) and Table 12.3-1 (p. 118)"
_STATUS = {"pass": "met", "fail": "not_met", "undetermined": "not_checked"}
_FEW_JOINTS = (
    "fewer than two joints above the base at its elevation (a story at or below the base level is not a floor)"
)

# The §12.3.1.2 conditions: (key of struct_load's checker, clause, requirement, scope, how it is evaluated). The
# clause names the diaphragm construction and span-to-depth ratio of each diaphragm, and the Type 2-5 horizontal
# irregularities of the structure: those four are evaluated once for the whole structure.
_CONDITIONS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ("diaphragm_construction", "ASCE 7-22 §12.3.1.2 (p. 117)",
     "concrete slab or concrete-filled metal deck", "story",
     "from slab_type, as stated by the engineer"),
    ("span_to_depth_ratio", "ASCE 7-22 §12.3.1.2 (p. 117)",
     "span-to-depth ratio of 3 or less", "story",
     "longer over shorter plan extent of the story's joints"),
    ("type_2_reentrant_corner", "ASCE 7-22 §12.3.1.2; Table 12.3-1 Type 2 (p. 118)",
     "no reentrant corner irregularity (both plan projections beyond a reentrant corner over 20%)", "structure",
     "missing joints at the corners and edges of each floor's plan grid"),
    ("type_3_diaphragm_discontinuity", "ASCE 7-22 §12.3.1.2; Table 12.3-1 Type 3 (p. 118)",
     "no diaphragm discontinuity irregularity (open area over 25% of the gross enclosed area, or a change of "
     "effective stiffness over 50% from one story to the next)", "structure",
     "framed bays without joints or beams, the diaphragm_opening_ratio given, and the change of enclosed floor "
     "area between stories as the measure of the change of stiffness"),
    ("type_4_out_of_plane_offset", "ASCE 7-22 §12.3.1.2; Table 12.3-1 Type 4 (p. 118)",
     "no out-of-plane offset irregularity of a vertical element", "structure",
     "frame columns: sloped columns, and columns that do not continue down to the base"),
    ("type_5_nonparallel_system", "ASCE 7-22 §12.3.1.2; Table 12.3-1 Type 5 (p. 118)",
     "no nonparallel system irregularity (vertical elements parallel to the major orthogonal axes)", "structure",
     "frame members and column local axes against the global X and Y axes"),
)

_HOW_TO_NAME_STORIES = (
    "Create the named stories first: create_frame_model names its levels Story1, Story2, ... (3D); "
    "create_model_from_plan_draft and create_project (model 'stories', each {name, elevation}) take them from the "
    "input; the SAP2000 and ETABS imports read them from the program; the studio's stories editor (Phase 2 M3) "
    "edits them."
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


def _resolve_story_names(model: StructuralModel, story_ids: Union[Sequence[str], str]) -> List[str]:
    """The story names asked for, bottom to top; refuses a model without stories and an unknown or repeated name."""
    from struct_load import detect_model_dimensionality

    if detect_model_dimensionality(model) != "3d" or vertical_axis(model) != "z":
        raise ValueError(
            "Rigid diaphragms are horizontal (axis='Z') plane constraints of 3D models with a vertical Z axis; "
            "this model is not one."
        )
    if not model.stories:
        raise ValueError(f"The model has no named stories, so no story can be given a diaphragm. {_HOW_TO_NAME_STORIES}")
    by_elevation = sorted(model.stories, key=lambda st: st.elevation)
    if isinstance(story_ids, str):
        if story_ids != _ALL_STORIES:
            raise ValueError(
                f"story_ids must be a list of story names or 'all'; got the string {story_ids!r}."
            )
        return [st.name for st in by_elevation]
    names = list(story_ids)
    if not names or not all(isinstance(n, str) for n in names):
        raise ValueError(f"story_ids must be a non-empty list of story names, or 'all'; got {story_ids!r}.")
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        raise ValueError(f"story_ids lists story name(s) {repeated} more than once.")
    known = [st.name for st in by_elevation]
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"Unknown story name(s) {unknown}; the model's stories are {known}.")
    return [n for n in known if n in names]


def _story_records(
    model: StructuralModel,
    names: List[str],
    elig: RigidDiaphragmEligibility,
    diaphragm_ids: Dict[str, str],
) -> List[Dict[str, Any]]:
    """The §12.3.1.2 conditions of each story named, each met, not met, or not checked (with the reason)."""
    elevations = {st.name: st.elevation for st in model.stories}
    records: List[Dict[str, Any]] = []
    for name in names:
        conditions: List[Dict[str, Any]] = []
        for key, clause, requirement, scope, evaluated_by in _CONDITIONS:
            if key == "span_to_depth_ratio":
                ratio = elig.floor_span_to_depth[name]
                if ratio is None:
                    status, detail = "not_met", "The story's joints have zero plan width or depth."
                elif ratio <= _SPAN_TO_DEPTH_LIMIT + 1e-9:
                    status, detail = "met", f"Span-to-depth ratio {ratio:.4g} <= {_SPAN_TO_DEPTH_LIMIT:g}."
                else:
                    status, detail = "not_met", f"Span-to-depth ratio {ratio:.4g} > {_SPAN_TO_DEPTH_LIMIT:g}."
            else:
                status = _STATUS[elig.conditions[key]["status"]]
                detail = elig.conditions[key]["detail"]
            conditions.append({
                "condition": key, "clause": clause, "requirement": requirement, "scope": scope,
                "evaluated_by": evaluated_by, "status": status,
                ("reason" if status == "not_checked" else "detail"): detail,
            })
        records.append({
            "story": name,
            "elevation": elevations[name],
            "diaphragm_id": diaphragm_ids[name],
            "conditions": conditions,
            "all_met": all(c["status"] == "met" for c in conditions),
        })
    return records


def _define_story_diaphragms(
    model: StructuralModel,
    story_ids: Union[Sequence[str], str],
    elig: RigidDiaphragmEligibility,
) -> Dict[str, Any]:
    """
    Define one rigid Z-diaphragm on each story named, joining the joints at the story elevation, and replace only
    the diaphragms of those stories. With ``'all'``, a story that cannot take one (:func:`_story_obstacles`) is
    skipped and listed in ``skipped_stories``. Raises ``ValueError`` (and changes nothing) for a listed story that
    cannot take one, when no story can, and for a diaphragm that fails the model validation.
    """
    names = _resolve_story_names(model, story_ids)
    floors = {floor_name: f_nodes for floor_name, _, f_nodes in elevated_floors(model)}
    obstacles = _story_obstacles(model, names, floors)
    reasons = "; ".join(f"'{n}': {r}" for n, r in obstacles.items())
    if obstacles and not isinstance(story_ids, str):
        raise ValueError(
            f"Story(ies) {list(obstacles)} cannot take a rigid diaphragm ({reasons}). Name the other stories in "
            f"story_ids."
        )
    if len(obstacles) == len(names):
        raise ValueError(f"No named story can take a rigid diaphragm ({reasons}).")
    skipped = [{"story": n, "reason": r} for n, r in obstacles.items()]
    names = [n for n in names if n not in obstacles]
    story_joints = {n.id for name in names for n in floors[name]}
    replaced = [d for d in model.diaphragms if d.axis == "Z" and set(d.node_ids) & story_joints]
    kept = [d for d in model.diaphragms if d not in replaced]
    ids, id_notes = _story_diaphragm_ids(model, names, {d.id for d in kept})
    new = {
        name: Diaphragm(id=ids[name], name=f"Diaphragm {name}",
                        node_ids=[n.id for n in floors[name]], axis="Z", rigidity="rigid")
        for name in names
    }
    candidate = model.model_copy(update={"diaphragms": kept + list(new.values())})
    new_ids = {d.id for d in new.values()}
    issues = [i.message for i in validate_structural_model_issues(candidate)
              if any(kind == "diaphragm" and oid in new_ids for kind, oid in i.objects)]
    if issues:
        raise ValueError("The diaphragms cannot be defined: " + " ".join(issues))
    model.diaphragms = kept + list(new.values())
    return {
        "story_ids": names,
        "diaphragm_ids": [new[n].id for n in names],
        "replaced_diaphragm_ids": [d.id for d in replaced],
        "kept_diaphragm_ids": [d.id for d in kept],
        "skipped_stories": skipped,
        "stories": _story_records(model, names, elig, {n: new[n].id for n in names}),
        "id_notes": id_notes,
    }


def _story_diaphragm_ids(model: StructuralModel, names: List[str], kept_ids: set) -> Tuple[Dict[str, str], List[str]]:
    """The ID of the new diaphragm of each story named: ``D{i}`` (i is the story's position among all stories of the
    model, from the bottom) when no kept diaphragm has it, otherwise the smallest free ``D{k}``, given bottom to top
    after the free ``D{i}``. Returns the IDs by story and one note per story that does not take its ``D{i}``. A builder
    starts with no diaphragms, so its stories take D1..Dn."""
    order = {st.name: idx for idx, st in enumerate(sorted(model.stories, key=lambda st: st.elevation), start=1)}
    ids = {name: f"D{order[name]}" for name in names if f"D{order[name]}" not in kept_ids}
    taken = kept_ids | set(ids.values())
    notes: List[str] = []
    for name in names:
        if name in ids:
            continue
        k = next(k for k in range(1, len(taken) + 2) if f"D{k}" not in taken)
        ids[name] = f"D{k}"
        taken.add(ids[name])
        notes.append(f"Story '{name}' takes D{k}: D{order[name]} is the ID of a kept diaphragm.")
    return ids, notes


def _story_obstacles(model: StructuralModel, names: List[str], floors: Dict[str, List[Any]]) -> Dict[str, str]:
    """Why a story cannot take a rigid diaphragm: fewer than two joints above the base at its elevation, or a joint
    with a fixed in-plane restraint. Stories without an obstacle are left out."""
    dofs = in_plane_support_dofs(vertical_axis(model).upper())  # the diaphragm axis is the vertical axis
    fixed_dofs = {s.node_id: [dof for dof in dofs if getattr(s, dof)] for s in model.supports}
    obstacles: Dict[str, str] = {}
    for name in names:
        if name not in floors:
            obstacles[name] = _FEW_JOINTS
            continue
        restrained = {n.id: fixed_dofs[n.id] for n in floors[name] if fixed_dofs.get(n.id)}
        if restrained:
            obstacles[name] = (
                f"joint(s) restrained in plane {restrained}; a rigid diaphragm joint takes no fixed in-plane "
                f"restraint (out-of-plane restraints and springs are allowed)"
            )
    return obstacles


def _report_messages(records: List[Dict[str, Any]]) -> List[str]:
    """Plain statements of the conditions not met and not checked: story conditions per story, structure once."""
    messages: List[str] = []
    structure = {c["condition"]: c for c in records[0]["conditions"] if c["scope"] == "structure"}
    unmet_any = False
    for rec in records:
        unmet = [c["condition"] for c in rec["conditions"] if c["scope"] == "story" and c["status"] == "not_met"]
        if unmet:
            unmet_any = True
            messages.append(f"Story '{rec['story']}': §12.3.1.2 condition(s) not met: {unmet}.")
    unmet_structure = [k for k, c in structure.items() if c["status"] == "not_met"]
    if unmet_structure:
        unmet_any = True
        messages.append(f"The structure has the Table 12.3-1 irregularity(ies) {unmet_structure} (§12.3.1.2).")
    unchecked = sorted({c["condition"] for rec in records for c in rec["conditions"] if c["status"] == "not_checked"})
    if unchecked:
        messages.append(f"§12.3.1.2 condition(s) not checked: {unchecked}; the reasons are in the report.")
    if unmet_any:
        messages.append(
            "The rigid diaphragms are defined as asked. A diaphragm that does not meet §12.3.1.2 is not idealized as "
            "rigid by that clause: §12.3.1 then requires the analysis to consider the diaphragm stiffness "
            "(semirigid), and the rigid idealization is the engineer's decision."
        )
    return messages


def define_rigid_diaphragms(
    project: Any,
    story_ids: Union[List[str], str],
    *,
    slab_type: Optional[str] = None,
    diaphragm_opening_ratio: Optional[float] = None,
) -> ToolResult:
    """
    Define a rigid Z-diaphragm on each named story in ``story_ids`` (a list of story names, or ``'all'``), joining
    the joints at the story elevation. The diaphragms of the other stories are kept. A story's diaphragm is ``D{i}``
    (i is the story's position among all stories of the model, from the bottom), or the smallest free ``D{k}`` when
    a kept diaphragm has ``D{i}`` (``messages`` says so); ``diaphragm_ids`` lists the IDs given. Reports the ASCE 7-22
    §12.3.1.2 conditions of each story as met, not met, or not checked (with the reason); the diaphragms are
    defined as asked in every case.

    A story cannot take a diaphragm when it has fewer than two joints above the base at its elevation, or a joint
    with a fixed in-plane restraint (``struct_core.in_plane_support_dofs('Z')``: ux, uy, rz). The base level is not part of ``'all'``: a story at or below
    the base (``base_elevation``, else the lowest support) has no joints above it. ``'all'`` skips every story that
    cannot take a diaphragm and reports it with its reason (``skipped_stories``, ``messages``), and is refused only
    when no story can. A story named in a list that cannot take one is refused.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(_TOOL, AgentError(error_type="missing_input", message=f"No valid Project provided to {_TOOL}."))
    model = project.model
    try:
        elig = _check_rigid_diaphragm_eligibility(
            model, slab_type=slab_type, diaphragm_opening_ratio=diaphragm_opening_ratio,
        )
        data = _define_story_diaphragms(model, story_ids, elig)
    except ValueError as exc:
        return ToolResult.failure(_TOOL, AgentError(error_type="invalid_input", message=str(exc)))
    data["n_diaphragms"] = len(model.diaphragms)
    data["clause"] = _CLAUSE
    data["conditions_met"] = all(rec["all_met"] for rec in data["stories"])
    data["messages"] = [f"Story '{s['story']}' skipped: {s['reason']}." for s in data["skipped_stories"]]
    data["messages"] += data.pop("id_notes") + _report_messages(data["stories"])
    return ToolResult.success(_TOOL, data=data)


def builder_rigid_diaphragms(
    model: StructuralModel,
    *,
    rigid_diaphragm: Optional[Union[bool, str]],
    slab_type: Optional[str],
    diaphragm_opening_ratio: Optional[float],
) -> Tuple[Dict[str, Any], Optional[AppliedDefault]]:
    """
    The diaphragm choice of a 3D model builder on its new model: every story gets a rigid diaphragm when all
    ASCE 7-22 §12.3.1.2 conditions are met (``rigid_diaphragm`` None, 'auto') or when forced (True); none when
    disabled (False). Returns ``(assumption_report, applied_default)``; the diaphragms are defined by
    :func:`_define_story_diaphragms` on ``'all'``, and the report lists any story it skips (``skipped_stories``).
    """
    mode = _normalize_mode(rigid_diaphragm)
    elig = _check_rigid_diaphragm_eligibility(
        model, slab_type=slab_type, diaphragm_opening_ratio=diaphragm_opening_ratio,
    )
    report: Dict[str, Any] = {
        "applied": False, "mode": mode, "clause": elig.clause, "eligible": elig.eligible,
        "n_diaphragms": 0, "diaphragm_ids": [],
        "failed_conditions": elig.failed_conditions,
        "undetermined_conditions": elig.undetermined_conditions,
        "conditions": elig.conditions,
    }
    model.diaphragms = []
    if mode == "disabled":
        report["summary"] = "Rigid diaphragms not applied: opted out by user (rigid_diaphragm=False)."
        return report, None
    if mode == "auto" and not elig.eligible:
        reasons: List[str] = []
        if elig.failed_conditions:
            reasons.append("failed: " + ", ".join(elig.failed_conditions))
        if elig.undetermined_conditions:
            reasons.append("undetermined: " + ", ".join(elig.undetermined_conditions))
        report["summary"] = (
            f"Rigid diaphragms not applied automatically because ASCE 7-22 §12.3.1.2 conditions were not all "
            f"confirmed ({'; '.join(reasons)}). Pass `slab_type='concrete_slab'` (or `rigid_diaphragm=True`) to "
            f"model rigid diaphragms."
        )
        return report, None

    defined = _define_story_diaphragms(model, _ALL_STORIES, elig)
    ids = defined["diaphragm_ids"]
    report.update(applied=True, n_diaphragms=len(ids), diaphragm_ids=ids)
    if elig.eligible:
        report["summary"] = f"Applied rigid Z-diaphragms ({ids}) per ASCE 7-22 §12.3.1.2."
    else:
        report["summary"] = f"Applied rigid Z-diaphragms ({ids}) by explicit user override (`rigid_diaphragm=True`)."
    if defined["skipped_stories"]:
        report["skipped_stories"] = defined["skipped_stories"]
    if not elig.eligible:
        report["warning"] = (
            f"Rigid diaphragms forced on while ASCE 7-22 §12.3.1.2 condition(s) "
            f"{elig.failed_conditions + elig.undetermined_conditions} are failed or undetermined."
        )
    default_record: Optional[AppliedDefault] = None
    if mode == "auto":
        default_record = AppliedDefault(
            name="rigid_diaphragm",
            value=f"rigid ({len(ids)} floor(s))",
            source="ASCE 7-22 §12.3.1.2 (concrete slab, span-to-depth <= 3, no Type 2-5 horizontal irregularity)",
        )
    return report, default_record
