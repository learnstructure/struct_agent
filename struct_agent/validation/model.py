"""Structural-model validation tool."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple, Union

from struct_core.structural_model.validation import (
    StructuralValidationError,
    validate_project_issues,
    validate_structural_model_issues,
)

from ..tools.base import AgentError, ToolResult


def validate_model(model_or_project: Any = None, *, project: Any = None) -> ToolResult:
    """
    Validate a :class:`struct_core.StructuralModel` (or a Project that
    owns one) using struct_core's schema-level validator.

    This is intentionally the only kind of validation performed at this
    stage — it does not check analysis, design, or detailing results.
    Those have their own validators.
    """
    target = project if project is not None else model_or_project
    model = getattr(target, "model", target)

    try:
        if hasattr(target, "model") and hasattr(target, "seismic_criteria"):
            issues = validate_project_issues(target)
        else:
            issues = validate_structural_model_issues(model)
    except StructuralValidationError as exc:
        return ToolResult.failure(
            "validate_model",
            AgentError(
                error_type="schema_error",
                message=str(exc),
                possible_causes=[
                    "Missing nodes, elements, materials, or sections",
                    "Element references unknown node/material/section IDs",
                    "Support references unknown node ID",
                ],
            ),
            data={"errors": [str(exc)]},
            next_suggested_stage="MODEL_CREATED",
        )
    except Exception as exc:  # pragma: no cover - defensive guard
        return ToolResult.failure(
            "validate_model",
            AgentError(
                error_type="validation_error",
                message=f"Unexpected error during model validation: {exc}",
                possible_causes=["Internal error in struct_core validator"],
            ),
        )

    errors = [issue.message for issue in issues]
    if errors:
        return ToolResult.failure(
            "validate_model",
            AgentError(
                error_type="schema_error",
                message=f"Model has {len(errors)} schema problem(s).",
                possible_causes=errors[:5],
            ),
            data={"errors": errors, "issues": [issue.model_dump() for issue in issues]},
            next_suggested_stage="MODEL_CREATED",
        )

    data = {
        "n_nodes": len(getattr(model, "nodes", [])),
        "n_elements": len(getattr(model, "elements", [])),
        "n_materials": len(getattr(model, "materials", [])),
        "n_sections": len(getattr(model, "sections", [])),
        "n_supports": len(getattr(model, "supports", [])),
        "errors": [],
        "issues": [],
    }
    diaphs = getattr(model, "diaphragms", None) or []
    if diaphs:
        data["n_diaphragms"] = len(diaphs)
    # Shell elements are reported only when present, so that frame-model results are unchanged. Shape and normal
    # warnings (CSI Analysis Reference Manual §10.2.1) do not fail validation but are returned.
    shells = getattr(model, "shell_elements", None) or []
    if shells or getattr(model, "shell_sections", None):
        from struct_core.geometry import check_model_shells

        data["n_shell_elements"] = len(shells)
        data["n_shell_sections"] = len(model.shell_sections)
        data["shell_warnings"] = [i.message for i in check_model_shells(model) if i.severity == "warning"]

    return ToolResult.success("validate_model", data=data, next_suggested_stage="MODEL_VALIDATED")

# The analysis types that read the objects of a validation issue, by the issue's kind and the kind of its first object
# (the object that is wrong; struct_core ValidationIssue). A closed mapping (rule 13): an issue outside it refuses every
# analysis. The issues an analysis does not read are reported as warnings and do not refuse it (the user's decisions of
# 9 December 2026, MCP_PLAN.md §3.3 P11). A section's missing material and its missing reinforcement material share a
# signature: ``analysis_issues`` tells them apart by the section's material_id.
# A time-history analysis (run_time_history) reads what a modal analysis reads: the geometry, the sections and their
# materials (stiffness and density), the supports, the nodal mass, the mass source and the load patterns it turns into
# mass (tools.analysis_cases.resolve_dynamic_mass_source, ASCE 7-22 §12.7.2), and the diaphragms (fem3d constraints). It applies only the
# ground motion: it reads no load combination and no analysis case of the model.
_ALL = ("static", "modal", "response_spectrum", "time_history")
_DYNAMIC = ("modal", "response_spectrum", "time_history")
_WITH_COMBINATIONS = ("static", "response_spectrum")  # the response spectrum design envelope adds the gravity ones
ANALYSIS_READS: Dict[Tuple[str, Optional[str]], Tuple[str, ...]] = {
    ("duplicate_id", "joint"): _ALL,  # a node or a support
    ("duplicate_id", "frame"): _ALL,
    ("duplicate_id", "material"): _ALL,
    ("duplicate_id", "section"): _ALL,
    ("duplicate_id", "load_pattern"): _ALL,  # static applies them; the mass source of the dynamic ones scales them
    ("duplicate_id", "combination"): _WITH_COMBINATIONS,
    ("duplicate_id", "area"): _ALL,
    ("duplicate_id", "diaphragm"): _ALL,
    ("duplicate_id", "group"): (),
    ("duplicate_id", "story"): (),  # stories come from the geometry (struct_core.frame_stories)
    ("missing_reference", "section"): _ALL,  # its material_id; a missing reinforcement material is not read
    ("missing_reference", "frame"): _ALL,
    ("missing_reference", "joint"): _ALL,  # a support or an area load
    ("missing_reference", "load_pattern"): _ALL,  # a load on a missing joint or frame: applied, or turned into mass
    ("missing_reference", "combination"): _WITH_COMBINATIONS,
    ("missing_reference", "mass_source"): _DYNAMIC,
    ("missing_reference", "area"): _ALL,
    ("missing_reference", "diaphragm"): _ALL,
    ("missing_reference", "group"): (),
    ("missing_reference", "analysis_case"): ("modal", "response_spectrum"),  # Modal mass_source_id, RSA modal_case_id
    ("invalid_section", "section"): (),  # cover and reinforcement material type: design inputs
    ("invalid_section", "frame"): _ALL,  # a general section without I2 or J in 3D
    ("invalid_load", "load_pattern"): _ALL,  # applied, or turned into mass
    ("zero_length", "frame"): _ALL,
    ("no_supports", None): _ALL,
    ("shell_geometry", "area"): _ALL,
    ("shell_geometry", None): _ALL,
    ("invalid_diaphragm", "diaphragm"): _ALL,
    ("invalid_diaphragm", "joint"): _ALL,
    ("invalid_diaphragm", None): _ALL,
    # Mass on a degree of freedom without stiffness: fem2d has no such DOF and fem3d drops it, so the modes are
    # those of the model without it (tests/test_equal_mass_baseline.py); SAP2000 and ETABS give mechanism modes
    ("invalid_nodal_mass", "joint"): (),
    ("invalid_story", "story"): (),
    ("invalid_story", None): (),
    ("invalid_analysis_case", "analysis_case"): ("response_spectrum",),  # an RSA case of the model
}
ANALYSIS_TYPES = _ALL


def analysis_issues(validation: ToolResult, analysis_type: str, model: Any = None
                    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The issues of a ``validate_model`` result (its structured ``issues``) that refuse an analysis of
    ``analysis_type`` (one of ``ANALYSIS_TYPES``), and the ones it does not read (warnings), as ``(errors, warnings)``.
    ``model``: the validated model, which tells a section's missing material (read) from its missing reinforcement
    material (not read); without it, both refuse."""
    if analysis_type not in ANALYSIS_TYPES:
        raise ValueError(f"analysis_type must be one of {ANALYSIS_TYPES}, got {analysis_type!r}")
    material_of = {str(s.id): str(s.material_id) for s in model.sections} if model is not None else {}
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    for issue in validation.data["issues"]:
        objects = issue["objects"]
        subject = objects[0][0] if objects else None
        key = (issue["kind"], subject)
        read = key not in ANALYSIS_READS or analysis_type in ANALYSIS_READS[key]
        if key == ("missing_reference", "section") and len(objects) == 2 and str(objects[0][1]) in material_of:
            read = str(objects[1][1]) == material_of[str(objects[0][1])]
        elif key == ("missing_reference", "analysis_case") and analysis_type == "modal":
            read = len(objects) >= 2 and objects[1][0] == "mass_source"
        (errors if read else warnings).append(issue)
    return errors, warnings


def check_model_for_analysis(project: Any, analysis_type: str, tool: str) -> Union[ToolResult, List[str]]:
    """The validation every analysis tool runs once before it solves (P11, MCP_PLAN.md §3.3).

    ``validate_model``'s issues in what an analysis of ``analysis_type`` reads (``ANALYSIS_READS``) refuse it: the
    result is ``tool``'s refusal (``invalid_model``) with the validation's messages and its structured issues
    (``validation_errors``). Otherwise the result is the list of warnings, one per issue the analysis does not read,
    for the tool's ``warnings``."""
    errors, unread = analysis_issues(validate_model(project), analysis_type, project.model)
    analysis = analysis_type.replace("_", " ")
    warnings = [f"validate_model: {i['message']} (not read by a {analysis} analysis)" for i in unread]
    if not errors:
        return warnings
    causes = [i["message"] for i in errors]
    return ToolResult.failure(
        tool,
        AgentError(
            error_type="invalid_model",
            message=f"validate_model found {len(errors)} error(s) in what a {analysis} analysis reads; the model was "
                    "not analysed. Correct them and run the analysis again.",
            possible_causes=causes[:10] + ([f"... and {len(causes) - 10} more (validation_errors)"]
                                           if len(causes) > 10 else []),
        ),
        data={"validation_errors": errors, **({"warnings": warnings} if warnings else {})},
    )
