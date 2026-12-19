"""Explicit ACI 318-25 §6.6.3.1.1 frame properties (pp. 85–86)."""

from typing import Literal

from struct_core import (
    ACI_CRACKED_INERTIA, ConcreteMaterial, Project, RSA_DRIFT_CHECK_TEXT,
    classify_frame_members, cracked_flexural_status,
)

from .base import AgentError, ToolResult


def _overwrite(item, factor):
    before = item.stiffness_modifiers
    after = {k: v for k, v in (before or {}).items() if k not in ("I2", "I3")}
    if factor is not None:
        after.update(I2=factor, I3=factor)
    item.stiffness_modifiers = after or None
    return {"id": item.id, "before": before, "after": item.stiffness_modifiers}


def apply_aci_stiffness_modifiers(project: Project, *, mode: Literal["aci_cracked", "gross"]) -> ToolResult:
    """Reset concrete flexure and optionally apply Table 6.6.3.1.1(a) on frames only."""
    tool = "apply_aci_stiffness_modifiers"
    if mode not in ("aci_cracked", "gross"):
        return ToolResult.failure(tool, AgentError(error_type="invalid_input",
                                  message=f"Unknown mode {mode!r}. Choose aci_cracked or gross."))
    if project is None or project.model is None:
        return ToolResult.failure(tool, AgentError(error_type="missing_input", message="A project model is required."))
    model = project.model
    try:
        roles = classify_frame_members(model)
        status = cracked_flexural_status(model)
        concrete = set(status.cracked_element_ids + status.unmodified_element_ids)
        sections, skipped = [], []
        for section in model.sections:
            material = model.material_of(section)
            if material is None:
                raise ValueError(f"Section {section.id!r} references missing material {section.material_id!r}")
            if isinstance(material, ConcreteMaterial):
                sections.append(section)
            else:
                skipped.append(section.id)
        if concrete - roles.keys():
            raise ValueError(f"Cannot classify concrete members {concrete - roles.keys()}")
    except (ValueError, KeyError) as exc:
        return ToolResult.failure(tool, AgentError(error_type="invalid_input", message=str(exc)))

    updated = []
    notes = []
    for element in model.elements:
        if element.id in concrete:
            role = roles[element.id]
            factor = ACI_CRACKED_INERTIA[role] if mode == "aci_cracked" else None
            updated.append(dict(_overwrite(element, factor), role=role))
            if role == "brace" and factor is not None:
                notes.append(f"{element.id}: ACI 318-25 Table 6.6.3.1.1(a), p. 86, braces taken as columns.")
    return ToolResult.success(tool, {
        "mode": mode, "updated_sections": [_overwrite(s, None) for s in sections],
        "updated_elements": updated, "skipped_section_ids": skipped,
        "skipped_element_ids": status.non_concrete_element_ids, "notes": notes,
    })


def stiffness_refusal(status):
    """Use the same guidance for drift and second-order analysis."""
    code = {"gross": "gross_sections", "partial": "partial_sections",
            "no_concrete_frames": "no_concrete_frames"}[status.status]
    reason = RSA_DRIFT_CHECK_TEXT[code]
    if status.status == "partial":
        reason += f" Unmodified concrete members: {status.unmodified_element_ids}."
    return code, reason


def unchecked_stiffness(procedure, status):
    from struct_interpret.asce7_22.drift_stability import unchecked_report

    code, reason = stiffness_refusal(status)
    report = unchecked_report(procedure, code)
    report.unchecked_reason = reason
    return report
