"""
Deterministic model checks MC09 and MC10 (concrete cracked-section stiffness and rigid diaphragm eligibility).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import ModelCheckFinding, ModelReadReport, NotChecked, Project
from struct_link.backends.csi.mapping import load_type_from_csi
from struct_load.codes.asce7_diaphragm import check_rigid_diaphragm_eligibility

from .codes import concrete_gate, model_seismic_gate, with_note
from .common import (
    _dropped_by_kinds,
    _element_is_concrete,
    _format_dropped_sample,
    _is_lateral_analysis_case,
)

_STIFFNESS_MOD_KEYS_ONLY: Tuple[str, ...] = ("A", "As2", "As3", "J", "I2", "I3")


def _has_gross_stiffness(elem: Any) -> bool:
    mods = getattr(elem, "stiffness_modifiers", None)
    if not mods:
        return True
    for k in _STIFFNESS_MOD_KEYS_ONLY:
        if k in mods and abs(float(mods[k]) - 1.0) > 1e-6:
            return False
    return True


def _model_has_lateral_loads(model: Any, inv: Any) -> bool:
    for lp in inv.load_patterns:
        if lp.program_type:
            lt, rec = load_type_from_csi(lp.program_type)
            if rec and lt in ("seismic", "wind"):
                return True
    for ac in inv.analysis_cases:
        if _is_lateral_analysis_case(ac):
            return True
    for lc in getattr(model, "load_cases", []) or []:
        if getattr(lc, "load_type", None) in ("seismic", "wind"):
            return True
    for ac in getattr(model, "analysis_cases", []) or []:
        if getattr(ac, "type", None) in ("response_spectrum", "time_history"):
            return True
    return False


def check_mc09(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC09 — Concrete frames with gross stiffness in a model with lateral load patterns.
    """
    # ASCE 7-22 §12.7.3 (p. 123; PDF p. 184): structural modeling shall include cracked-section stiffness properties.
    # ACI 318-25 §6.6.3.1.1 (p. 85; PDF p. 86) & Table 6.6.3.1.1(a) (p. 86; PDF p. 87):
    # Elastic analysis uses reduced moments of inertia (columns 0.70 Ig, beams 0.35 Ig).
    model = project.model
    if not _model_has_lateral_loads(model, read_report.inventory):
        return [], []
    gate = concrete_gate(read_report.inventory)
    if not gate.runs:
        return [], [NotChecked(item="MC09", reason=gate.reason[0].upper() + gate.reason[1:] + ".")]

    not_checked: List[NotChecked] = []
    dropped = _dropped_by_kinds(read_report.dropped_items, ("frame", "material", "section", "frame_property"))
    if dropped:
        sample = _format_dropped_sample(dropped)
        if not model.elements:
            return (
                [],
                [
                    NotChecked(
                        item="MC09",
                        reason=(
                            "Frame, material, section, or frame-property items were dropped and no frames were "
                            f"imported; cracked-section stiffness was not checked ({sample})."
                        ),
                    )
                ],
            )
        not_checked.append(
            NotChecked(
                item="MC09 (dropped frame/section/property items)",
                reason=f"Dropped frame/section/property item(s) were not imported ({sample}).",
            )
        )

    gross_by_section: Dict[str, List[Any]] = {}
    for el in model.elements:
        if _element_is_concrete(model, el) and _has_gross_stiffness(el):
            gross_by_section.setdefault(str(el.section_id), []).append(el)

    findings = [
        ModelCheckFinding(
            check_id="MC09",
            severity="warning",
            objects=[("frame", str(el.id)) for el in elems],
            clause="ASCE 7-22 §12.7.3; ACI 318-25 §6.6.3.1.1",
            message=(
                f"{len(elems)} concrete frame(s) of section '{sid}' use gross uncracked stiffness modifiers "
                "(all modifiers = 1.0) in a model with lateral loads; ACI 318-25 Table 6.6.3.1.1(a) specifies "
                "reduced moments of inertia (0.35 Ig for beams, 0.70 Ig for columns)."
            ),
        )
        for sid, elems in gross_by_section.items()
    ]
    return with_note(findings, gate.note), not_checked


def _infer_rigid_slab_type(model: Any) -> Optional[str]:
    """Return 'concrete_slab' only when elevated horizontal slab shells exist and all use concrete material."""
    shells = list(getattr(model, "shell_elements", []) or [])
    if not shells:
        return None
    node_z = {str(n.id): float(getattr(n, "z", 0.0)) for n in model.nodes}
    if not node_z:
        return None
    base_z = min(node_z.values())
    found_horizontal = False
    for sh in shells:
        zs = [node_z[str(nid)] for nid in sh.node_ids if str(nid) in node_z]
        if len(zs) < 3:
            continue
        if max(zs) - min(zs) <= 1e-3 and max(zs) > base_z + 1e-4:
            found_horizontal = True
            if not _element_is_concrete(model, sh):
                return None
    return "concrete_slab" if found_horizontal else None


_ASSIGNED_TO_TEXT: Dict[str, str] = {
    "joints": "assigned to joints",
    "areas": "assigned to areas",
    "both": "assigned to joints and areas",
    "none": "not assigned to any object",
}


def _mc10_semi_rigid_not_checked(inv_diaphs: Sequence[Any]) -> List[NotChecked]:
    """One entry per semi-rigid diaphragm; the same reason for all, so the report lists them in one row."""
    return [
        NotChecked(
            item="MC10 (semi-rigid diaphragms)",
            objects=[("diaphragm", d.name)],
            reason=(
                f"Modeled in the program as semi-rigid and {_ASSIGNED_TO_TEXT[d.assigned_to]}; the ASCE 7-22 "
                "§12.3.1.2 check of the rigid-diaphragm assumption does not apply."
            ),
        )
        for d in inv_diaphs
        if d.rigidity == "semi_rigid"
    ]


def check_mc10(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC10 — ASCE 7-22 §12.3.1.2 / Table 12.3-1 rigid-diaphragm assumption check.
    """
    # ASCE 7-22 §12.3.1.2 (p. 118; PDF p. 179) & Table 12.3-1 (p. 119; PDF p. 180).
    model = project.model
    inv_diaphs = read_report.inventory.diaphragms
    gate = model_seismic_gate(read_report.inventory)
    if not gate.runs:
        return [], [NotChecked(item="MC10", reason=gate.reason[0].upper() + gate.reason[1:] + ".")]
    findings: List[ModelCheckFinding] = []
    not_checked = _mc10_semi_rigid_not_checked(inv_diaphs)

    if inv_diaphs:
        rigid_names = [d.name for d in inv_diaphs if d.rigidity == "rigid" and d.assignment_count > 0]
    else:
        rigid_names = [
            str(d.id) for d in (getattr(model, "diaphragms", []) or []) if getattr(d, "rigidity", None) == "rigid"
        ]
    if not rigid_names:
        return findings, not_checked

    dropped = _dropped_by_kinds(read_report.dropped_items, ("joint", "frame", "area"))
    if dropped:
        not_checked.append(
            NotChecked(
                item="MC10",
                reason=(
                    "Joint, frame, or area items were dropped on import, so rigid-diaphragm geometry and "
                    f"irregularities cannot be verified ({_format_dropped_sample(dropped)})."
                ),
            )
        )
        return findings, not_checked

    elig = check_rigid_diaphragm_eligibility(model, slab_type=_infer_rigid_slab_type(model))
    diaph_objs = [("diaphragm", name) for name in rigid_names]
    for cond_name, cond in elig.conditions.items():
        status = cond.get("status")
        detail = str(cond.get("detail") or "")
        if status == "fail":
            findings.append(
                ModelCheckFinding(
                    check_id="MC10",
                    severity="warning",
                    objects=diaph_objs,
                    clause=elig.clause,
                    message=detail,
                )
            )
        elif status == "undetermined":
            not_checked.append(NotChecked(item=f"MC10 ({cond_name})", reason=detail))

    return with_note(findings, gate.note), not_checked
