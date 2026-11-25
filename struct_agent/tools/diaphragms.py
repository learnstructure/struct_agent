"""
Floor diaphragm generator for 3D building frame models using ASCE 7-22 §12.3.1.2
eligibility checks from ``struct_load``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple, Union

from struct_core import AppliedDefault, Diaphragm, StructuralModel
from struct_load.codes.asce7_diaphragm import (
    _elevated_floors,
    check_rigid_diaphragm_eligibility as _check_rigid_diaphragm_eligibility,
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
    elig = _check_rigid_diaphragm_eligibility(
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
