"""
Commercial software interoperability tools for struct_agent.

Wraps struct_link for bidirectional model exchange with SAP2000 and ETABS.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .base import AgentError, ToolResult


def import_from_sap2000(
    s2k_path: Union[str, Path],
    *,
    project_title: Optional[str] = None,
    materialize_self_weight: bool = False,
    fy: Optional[float] = None,
    fyt: Optional[float] = None,
    cover: Optional[float] = None,
    allow_partial_import: bool = False,
) -> ToolResult:
    """
    Import a SAP2000 model text file (.s2k / .$2k) into a new struct_core.Project.

    Parameters
    ----------
    s2k_path : str or Path
        Path to the SAP2000 .s2k or .$2k text file.
    project_title : str, optional
        Title for the new Project (defaults to filename stem).
    materialize_self_weight : bool, optional
        Whether to explicitly materialize element self-weight loads into the model (default: False).
        Note: fem2d and fem3d solvers automatically compute and apply self-weight during analysis
        for cases with self_weight_multiplier > 0 without needing to mutate the project model.
        Leaving this False preserves a clean schema for roundtripping to SAP2000/ETABS without
        duplicated distributed loads.
    fy, fyt, cover : optional
        Reinforcement of the concrete frame sections the file gives none for: longitudinal and transverse yield
        strengths (strictly in the model stress unit; ``fyt`` defaults to ``fy``) and clear cover (model length
        unit; default 1.5 in, reported). Sections with reinforcement in the file keep it.
    allow_partial_import : bool, optional
        Allow importing partial model when the file contains unsupported tables (e.g. springs, areas),
        recording unhandled items in notes rather than raising ValueError.

    Returns
    -------
    ToolResult
        Success ToolResult containing the new Project in data["project"].
    """
    path = Path(s2k_path)
    if not path.exists():
        return ToolResult.failure(
            "import_from_sap2000",
            AgentError(
                error_type="file_not_found",
                message=f"SAP2000 file not found at {str(path)!r}",
                possible_causes=["Incorrect path or missing file"],
            ),
        )

    try:
        from struct_link import Sap2000FileReader
        from struct_core import Project
    except ImportError as exc:
        return ToolResult.failure(
            "import_from_sap2000",
            AgentError(
                error_type="dependency_error",
                message=f"struct_link is unavailable: {exc}",
                possible_causes=["struct_link is not installed in the active environment"],
            ),
        )

    try:
        reader = Sap2000FileReader()
        project = reader.read_project(path, title=project_title, allow_partial_import=allow_partial_import)
        model = project.model
        applied = _add_reinforcement(project, fy, fyt, cover)
        project.defaults_applied = list(applied)
        if materialize_self_weight:
            from struct_load import apply_self_weight
            apply_self_weight(project)
    except Exception as exc:
        return ToolResult.failure(
            "import_from_sap2000",
            AgentError(
                error_type="import_failure",
                message=f"Failed to parse SAP2000 file: {exc}",
                possible_causes=["Corrupt or unsupported .s2k syntax", "Missing required tables"],
            ),
        )

    return ToolResult.success(
        "import_from_sap2000",
        data={
            "project": project,
            "n_nodes": len(model.nodes),
            "n_elements": len(model.elements),
            "n_load_cases": len(getattr(model, "load_cases", [])),
            **_import_report(reader, model),
            **({"defaults_applied": [d.model_dump() for d in applied]} if applied else {}),
        },
        next_suggested_stage="MODEL_CREATED",
    )


def export_to_sap2000(
    project: Any,
    *,
    output_path: Union[str, Path],
    allow_partial_export: bool = False,
) -> ToolResult:
    """
    Export the structural model in a struct_core.Project into a SAP2000 .s2k text file.
    The generated loads (member self-weight, ELF story forces) are first recomputed from the current model
    (``recompute_generated_loads``), so the file holds the loads an analysis would solve.

    Parameters
    ----------
    project : struct_core.Project
        The Project holding the StructuralModel to export.
    output_path : str or Path
        Target filepath for the generated .s2k file.
    allow_partial_export : bool, optional
        Allow exporting without unsupported features (e.g. dropping support springs),
        recording dropped items in result data rather than raising ValueError.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "export_to_sap2000",
            AgentError(
                error_type="missing_input",
                message="No Project or StructuralModel provided to export_to_sap2000.",
                possible_causes=["Project was never created or has no model"],
            ),
        )

    try:
        from struct_link import Sap2000FileWriter
    except ImportError as exc:
        return ToolResult.failure(
            "export_to_sap2000",
            AgentError(
                error_type="dependency_error",
                message=f"struct_link is unavailable: {exc}",
                possible_causes=["struct_link is not installed in the active environment"],
            ),
        )

    # D9: the program analyses the loads written, so the generated loads follow the current model first
    from .generated_loads import GeneratedLoadsRefused, recompute_generated_loads, refused_result

    try:
        generated = recompute_generated_loads(project)
    except GeneratedLoadsRefused as exc:
        return refused_result("export_to_sap2000", exc)

    try:
        writer = Sap2000FileWriter()
        saved_path = writer.write_model(project, output_path, allow_partial_export=allow_partial_export)
    except Exception as exc:
        return ToolResult.failure(
            "export_to_sap2000",
            AgentError(
                error_type="export_failure",
                message=f"Failed to export SAP2000 file: {exc}",
                possible_causes=["Invalid file path or permission error"],
            ),
        )

    return ToolResult.success(
        "export_to_sap2000",
        data={
            "output_path": str(saved_path),
            "generated_loads": generated,
            "n_nodes": len(project.model.nodes),
            "n_elements": len(project.model.elements),
            **({"dropped_items": writer.dropped_items} if getattr(writer, "dropped_items", None) else {}),
            **({"dropped_springs": writer.dropped_springs} if getattr(writer, "dropped_springs", None) else {}),
            **_written_mass_sources(writer),
        },
    )


def import_from_etabs(
    e2k_path: Union[str, Path],
    *,
    project_title: Optional[str] = None,
    fy: Optional[float] = None,
    fyt: Optional[float] = None,
    cover: Optional[float] = None,
    allow_partial_import: bool = False,
) -> ToolResult:
    """
    Import an ETABS model text file (.e2k / .$et) into a new struct_core.Project.

    Parameters
    ----------
    e2k_path : str or Path
        Path to the ETABS .e2k text file.
    project_title : str, optional
        Title for the new Project (defaults to filename stem).
    fy, fyt, cover : optional
        Reinforcement of the concrete frame sections the file gives none for: longitudinal and transverse yield
        strengths (strictly in the model stress unit; ``fyt`` defaults to ``fy``) and clear cover (model length
        unit; default 1.5 in, reported). Sections with reinforcement in the file keep it.
    allow_partial_import : bool, optional
        Allow importing partial model when the file contains unsupported tables (e.g. springs, areas),
        recording unhandled items in notes rather than raising ValueError.
    """
    path = Path(e2k_path)
    if not path.exists():
        return ToolResult.failure(
            "import_from_etabs",
            AgentError(
                error_type="file_not_found",
                message=f"ETABS file not found at {str(path)!r}",
                possible_causes=["Incorrect path or missing file"],
            ),
        )

    try:
        from struct_link import EtabsFileReader
        from struct_core import Project
    except ImportError as exc:
        return ToolResult.failure(
            "import_from_etabs",
            AgentError(
                error_type="dependency_error",
                message=f"struct_link is unavailable: {exc}",
                possible_causes=["struct_link is not installed in the active environment"],
            ),
        )

    try:
        reader = EtabsFileReader()
        project = reader.read_project(path, title=project_title, allow_partial_import=allow_partial_import)
        model = project.model
        applied = _add_reinforcement(project, fy, fyt, cover)
        project.defaults_applied = list(applied)
    except Exception as exc:
        return ToolResult.failure(
            "import_from_etabs",
            AgentError(
                error_type="import_failure",
                message=f"Failed to parse ETABS file: {exc}",
                possible_causes=["Corrupt or unsupported .e2k syntax", "Missing required tables"],
            ),
        )

    return ToolResult.success(
        "import_from_etabs",
        data={
            "project": project,
            "n_nodes": len(model.nodes),
            "n_elements": len(model.elements),
            "n_load_cases": len(getattr(model, "load_cases", [])),
            **_import_report(reader, model),
            **({"defaults_applied": [d.model_dump() for d in applied]} if applied else {}),
        },
        next_suggested_stage="MODEL_CREATED",
    )


def export_to_etabs(
    project: Any,
    *,
    output_path: Union[str, Path],
    allow_partial_export: bool = False,
) -> ToolResult:
    """
    Export the structural model in a struct_core.Project into an ETABS .e2k text file.
    The generated loads (member self-weight, ELF story forces) are first recomputed from the current model
    (``recompute_generated_loads``), so the file holds the loads an analysis would solve.

    Parameters
    ----------
    project : struct_core.Project
        The Project holding the StructuralModel to export.
    output_path : str or Path
        Target filepath for the generated .e2k file.
    allow_partial_export : bool, optional
        Allow exporting without unsupported features (e.g. dropping support springs),
        recording dropped items in result data rather than raising ValueError.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "export_to_etabs",
            AgentError(
                error_type="missing_input",
                message="No Project or StructuralModel provided to export_to_etabs.",
                possible_causes=["Project was never created or has no model"],
            ),
        )

    nodes = getattr(project.model, "nodes", None) or []
    if nodes and not any(abs(getattr(n, "z", 0.0) or 0.0) > 1e-9 for n in nodes):
        # A 2D frame (Y vertical) has no stories in the ETABS sense: the file re-imported as 3 nodes and 0 elements
        return ToolResult.failure(
            "export_to_etabs",
            AgentError(
                error_type="unsupported_model",
                message="ETABS models are 3D and story-based, so this 2D frame (Y vertical) cannot be written as an "
                        ".e2k file. Export it with export_to_sap2000, or build the frame in 3D.",
            ),
        )

    try:
        from struct_link import EtabsFileWriter
    except ImportError as exc:
        return ToolResult.failure(
            "export_to_etabs",
            AgentError(
                error_type="dependency_error",
                message=f"struct_link is unavailable: {exc}",
                possible_causes=["struct_link is not installed in the active environment"],
            ),
        )

    # D9: the program analyses the loads written, so the generated loads follow the current model first
    from .generated_loads import GeneratedLoadsRefused, recompute_generated_loads, refused_result

    try:
        generated = recompute_generated_loads(project)
    except GeneratedLoadsRefused as exc:
        return refused_result("export_to_etabs", exc)

    try:
        writer = EtabsFileWriter()
        saved_path = writer.write_model(project, output_path, allow_partial_export=allow_partial_export)
    except Exception as exc:
        return ToolResult.failure(
            "export_to_etabs",
            AgentError(
                error_type="export_failure",
                message=f"Failed to export ETABS file: {exc}",
                possible_causes=["Invalid file path or permission error"],
            ),
        )

    return ToolResult.success(
        "export_to_etabs",
        data={
            "output_path": str(saved_path),
            "generated_loads": generated,
            "n_nodes": len(project.model.nodes),
            "n_elements": len(project.model.elements),
            **({"dropped_items": writer.dropped_items} if getattr(writer, "dropped_items", None) else {}),
            **({"dropped_springs": writer.dropped_springs} if getattr(writer, "dropped_springs", None) else {}),
            **_written_mass_sources(writer),
        },
    )


def _written_mass_sources(writer: Any) -> Dict[str, Any]:
    """The export report of the mass sources (decision D17): each mass source as the program gets it (flags and
    listed patterns), each mass-only pattern the writer added (``<pattern>_MASS``, with the pattern it copies, the
    sources that list it, and the reason), and the writer's messages (the mass source notes among them)."""
    out: Dict[str, Any] = {}
    if getattr(writer, "written_mass_sources", None):
        out["mass_sources_written"] = list(writer.written_mass_sources)
    if getattr(writer, "mass_only_patterns", None):
        out["mass_only_patterns"] = list(writer.mass_only_patterns)
    if getattr(writer, "messages", None):
        out["messages"] = list(writer.messages)
    return out


MOMENT_MAGNIFICATION_REASON = "not compared: moment magnification (ACI 318-25 §6.6.4)"


def _is_modal_result(result: Any) -> bool:
    return (
        getattr(result, "result_type", "") == "modal"
        or getattr(result, "modal_result", None) is not None
    )


def _select_verification_inputs(
    project: Any,
    *,
    include_modal: bool,
) -> tuple[Optional[Dict[str, Any]], Dict[str, str], str, str, str, list[str]]:
    """Select stored current results or flag a rerun, and infer the stiffness basis from the analysis.

    Returns ``(stored_results_or_none, not_compared_cases, stiffness_basis, result_source, reason, notes)``.
    """
    from struct_core import cracked_flexural_status
    from struct_core.analysis_result import STIFFNESS_BASIS_VALUES, format_stiffness_basis, parse_stiffness_basis
    from .model_state import is_current

    model = project.model
    results = getattr(project, "analysis_results", None) or {}
    lc_ids = {str(lc.id) for lc in getattr(model, "load_cases", None) or []}
    rsa_ids = {
        str(ac.id)
        for ac in (getattr(model, "analysis_cases", None) or [])
        if getattr(ac, "type", None) == "response_spectrum"
    }

    stored_static: Dict[str, Any] = {}
    stored_modal: Dict[str, Any] = {}
    for key, res in results.items():
        skey = str(key)
        rtype = getattr(res, "result_type", "")
        if _is_modal_result(res):
            if include_modal:
                stored_modal[skey] = res
            continue
        if rtype in ("envelope", "rsa", "time_history", "combination"):
            continue
        if skey in lc_ids:
            stored_static[skey] = res

    current_static = {k: r for k, r in stored_static.items() if is_current(project, r)}
    stale_static = {k: r for k, r in stored_static.items() if k not in current_static}
    current_modal = {k: r for k, r in stored_modal.items() if is_current(project, r)}
    stale_modal = {k: r for k, r in stored_modal.items() if k not in current_modal}

    active_key = getattr(project, "active_analysis_case", None)
    active_res = results.get(active_key) if active_key is not None else None

    def _basis_of(res: Any) -> Optional[str]:
        val = getattr(res, "stiffness_basis", None)
        if val in STIFFNESS_BASIS_VALUES:
            return str(val)
        return None

    # Infer stiffness basis from the agent's analysis (prefer current active/static/modal,
    # using a stale result only to recover the shear override for a rerun).
    stiffness_basis = "gross"
    if active_res is not None and is_current(project, active_res) and _basis_of(active_res):
        stiffness_basis = _basis_of(active_res)  # type: ignore[assignment]
    else:
        for group in (current_static, current_modal):
            chosen = next((_basis_of(r) for r in group.values() if _basis_of(r)), None)
            if chosen:
                stiffness_basis = chosen
                break
        else:
            for candidate in (active_res, *stale_static.values(), *stale_modal.values()):
                if candidate is not None and _basis_of(candidate):
                    stiffness_basis = _basis_of(candidate)  # type: ignore[assignment]
                    break

    # A rerun keeps the shear override, but always uses the current model for flexure.
    _, shear = parse_stiffness_basis(stiffness_basis)
    stiffness_basis = format_stiffness_basis(
        cracked=cracked_flexural_status(model).status == "cracked", include_shear_deformation=shear
    )
    notes: list[str] = []
    if not stored_static and not stored_modal:
        return (
            None,
            {},
            stiffness_basis,
            "rerun",
            "No stored static or modal analysis results on the project; reran ecosystem analysis.",
            notes,
        )

    if stale_static or (not current_static and not current_modal):
        return (
            None,
            {},
            stiffness_basis,
            "rerun",
            "The model changed after the stored analysis; reran ecosystem analysis.",
            notes,
        )

    selected: Dict[str, Any] = {}
    not_compared: Dict[str, str] = {}
    for k, r in current_static.items():
        rb = _basis_of(r) or "gross"
        if rb != stiffness_basis:
            notes.append(
                f"Skipped stored static case {k!r} (stiffness_basis={rb!r} differs from {stiffness_basis!r})."
            )
            continue
        selected[k] = r

    # Evaluate static linear_add combinations from current pattern results (C32)
    from .combination_evaluation import evaluate_combination, nonzero_factors

    for comb in getattr(model, "load_combinations", None) or []:
        cid = str(comb.id)
        if comb.combination_type != "linear_add":
            continue
        if set(nonzero_factors(comb)) & rsa_ids:
            continue
        try:
            eval_res, required = evaluate_combination(project, comb)
        except ValueError as exc:
            not_compared[cid] = str(exc)
            continue
        if required or eval_res is None:
            continue
        if bool(getattr(eval_res, "moment_magnified", False)):
            not_compared[cid] = MOMENT_MAGNIFICATION_REASON
            continue
        rb = _basis_of(eval_res) or "gross"
        if rb != stiffness_basis:
            notes.append(
                f"Skipped evaluated combination {cid!r} (stiffness_basis={rb!r} differs from {stiffness_basis!r})."
            )
            continue
        selected[cid] = eval_res

    if include_modal:
        for k, r in current_modal.items():
            rb = _basis_of(r) or "gross"
            if rb == stiffness_basis:
                selected[k] = r
            else:
                notes.append(
                    f"Skipped stored modal case {k!r} (stiffness_basis={rb!r} differs from {stiffness_basis!r})."
                )
        for k in sorted(stale_modal):
            notes.append(
                f"Excluded stale stored modal case {k!r} because the model changed after it was computed."
            )

    if not selected:
        return (
            None,
            {},
            stiffness_basis,
            "rerun",
            f"No current stored results matched stiffness_basis={stiffness_basis!r}; reran ecosystem analysis.",
            notes,
        )

    return (
        selected,
        not_compared,
        stiffness_basis,
        "stored",
        "Compared SAP2000 against the project's current stored analysis results.",
        notes,
    )


def _verification_mass_source(
    project: Any, csi_model: Any, *, prog_label: str
) -> tuple[Optional[Any], Dict[str, str], List[str]]:
    """The one mass source of the modal and response spectrum cases that ``verify_with_csi`` pushes.

    Each case takes the source the analysis tools give it (``resolve_dynamic_mass_source``): a modal case its
    ``mass_source_id``, else the active source (decision D17: there is no run-time source, and a case without either is
    refused); a response spectrum case the source of its modal case (CSI Analysis Reference Manual §17.21.3).
    SAP2000 and ETABS solve every modal case with the default mass source (the export refuses another one,
    ``_check_modal_case_mass_source``), so one source is pushed: the model's default mass source
    (``mapping.default_mass_source``, the active one) if a case uses it, else the source of the first case. Each case
    on another source is returned as not comparable, with the reason.

    Returns ``(mass_source or None when no case is pushed, {case ID: reason not compared}, notes)``. Raises
    ``ValueError`` when a case has no source (no ``mass_source_id`` and no active source, an undefined source, or a
    generated source that no longer matches the load patterns).
    """
    from struct_core import ModalAnalysis, ResponseSpectrumAnalysis
    from struct_link.backends.csi.mapping import default_mass_source

    from .analysis_cases import resolve_dynamic_mass_source
    from .rsa_cases import _resolve_modal_for_stored_rsa

    stored_by_id = {str(ac.id): ac for ac in (getattr(project.model, "analysis_cases", None) or [])}
    resolved: List[tuple[str, str, Any]] = []  # (case ID, kind, source)
    for ac in getattr(csi_model, "analysis_cases", None) or []:
        if isinstance(ac, ModalAnalysis):
            # A stored result of a case not in the model was solved without a stored case (run_analysis)
            stored = stored_by_id.get(str(ac.id))
            kind, subject = "modal case", f"modal case {ac.id}"
        elif isinstance(ac, ResponseSpectrumAnalysis):
            stored, _ = _resolve_modal_for_stored_rsa(project.model, ac)
            kind, subject = "response spectrum case", f"response spectrum {ac.id}"
        else:
            continue
        ms, _, _ = resolve_dynamic_mass_source(project, subject=subject, stored_case=stored, explicit_mass_source=None)
        resolved.append((str(ac.id), kind, ms))
    if not resolved:
        return None, {}, []

    model_default = default_mass_source(project.model)
    if model_default is not None and any(ms == model_default for _, _, ms in resolved):
        chosen, basis = model_default, "the model's default mass source"
    else:
        chosen, basis = resolved[0][2], f"the mass source of {resolved[0][1]} {resolved[0][0]}, the first case"
    not_comparable = {
        cid: (
            f"not compared: {kind} {cid} uses mass source {ms.id}, and {prog_label} solves every modal case with its "
            f"one default mass source, {chosen.id} ({basis}; CSI Analysis Reference Manual §17.21.3)"
        )
        for cid, kind, ms in resolved
        if ms != chosen
    }
    notes = [
        f"Mass source of the modal and response spectrum cases: {chosen.id}, resolved as the analysis tools resolve "
        f"it and pushed to {prog_label} as its default mass source, in the form whose program mass equals the "
        "ecosystem's."
    ]
    return chosen, not_comparable, notes


def _unsupported_model(prog_label: str, exc: Exception) -> ToolResult:
    return ToolResult.failure(
        "verify_with_csi",
        AgentError(
            error_type="unsupported_model",
            message=str(exc),
            possible_causes=[f"Model contains elements, supports, sections, or loads that {prog_label} live push refuses"],
        ),
    )


def _rerun_model_check(project: Any, include_modal: bool) -> Union[ToolResult, List[str]]:
    """The model check (P11, MCP_PLAN.md §3.3) of the ecosystem analyses verify_with_csi reruns: static, and modal when
    ``include_modal``. The refusal of the first check that refuses, or the warnings of both."""
    from ..validation.model import check_model_for_analysis

    warnings: List[str] = []
    for analysis_type in ("static", "modal") if include_modal else ("static",):
        check = check_model_for_analysis(project, analysis_type, "verify_with_csi")
        if isinstance(check, ToolResult):
            return check
        warnings += check
    return warnings


def verify_with_csi(
    project: Any,
    *,
    program: str = "sap2000",
    include_modal: bool = True,
    program_path: Optional[Union[str, Path]] = None,
) -> ToolResult:
    """
    Build the current structural model in SAP2000 or ETABS, run it, and compare its results with the ecosystem.
    The generated loads (member self-weight, ELF story forces) are first recomputed from the current model
    (``recompute_generated_loads``).

    Forwards all six components of each node's ``added_mass`` (``ux, uy, uz, rx, ry, rz``). The modal and response
    spectrum cases are compared with the mass source the analysis tools solve them with
    (``resolve_dynamic_mass_source``; a modal case without ``mass_source_id`` uses the active source, and a model
    without one is refused, decision D17), pushed as the program's default mass source in the form whose program mass equals the ecosystem's
    (element self-mass, load patterns times factors without their self-weight, joint added masses, and
    ``lateral_only`` for ETABS; SAP2000 refuses ``lateral_only=True``). The programs solve every modal case with one
    default mass source, so a case on another source is listed as not compared, with the reason.
    Compares the selected CSI program against the project's stored analysis results when they are current
    (the numbers used in design), and reruns the ecosystem analysis only when there are no stored results
    or the model changed after the analysis. The stiffness basis (gross or cracked, and any run-level shear
    override) is taken from the analysis the agent ran, and modal cases are set to a tight eigensolver
    convergence tolerance (1e-11). Second-order magnified combinations are listed as not compared rather
    than reported as differences, while primary load cases and first-order combinations are compared.
    Shell models are refused until the agent's analysis tools support shells.

    Parameters
    ----------
    project : struct_core.Project
        The Project holding the StructuralModel and any stored analysis results.
    program : str, optional
        CSI program to verify against (``"sap2000"`` or ``"etabs"``, default ``"sap2000"``).
    include_modal : bool, optional
        Include modal cases (periods and participating mass ratios) when present (default: True).
    program_path : str or Path, optional
        Explicit path to the CSI executable (programmatic override; not exposed to the LLM).
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="missing_input",
                message="No Project or StructuralModel provided to verify_with_csi.",
                possible_causes=["Project was never created or has no model"],
            ),
        )

    from .analysis import shell_model_refusal

    refusal = shell_model_refusal("verify_with_csi", project)
    if refusal is not None:
        return refusal

    prog = (program or "").strip().lower()
    if prog not in ("sap2000", "etabs"):
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="unsupported_program",
                message=(
                    f"Live CSI verification supports 'sap2000' and 'etabs'; got program={program!r}."
                ),
                possible_causes=["Requested a CSI program without a live verification backend"],
            ),
        )
    prog_label = "ETABS" if prog == "etabs" else "SAP2000"

    try:
        from struct_core.analysis_result import parse_stiffness_basis
        from struct_link.backends.csi.capabilities import (
            validate_etabs_export,
            validate_sap2000_export,
        )
        from struct_link.backends.csi.com import CsiApiError
        from struct_link.backends.csi.mapping import csi_units
        from struct_link.compare import (
            DEFAULT_MODAL_EIGEN_TOL,
            etabs_availability,
            run_ecosystem_with_loads,
            sap2000_availability,
            verify_project_with_etabs,
            verify_project_with_sap2000,
        )
    except ImportError as exc:
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="dependency_error",
                message=f"struct_link is unavailable: {exc}",
                possible_causes=["struct_link is not installed in the active environment"],
            ),
        )

    model = project.model
    units = (
        project.metadata.units
        if getattr(project, "metadata", None) is not None and project.metadata.units is not None
        else getattr(model, "units", None)
    )
    if units is None:
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="missing_input",
                message="Project units are not set; call set_project_units before verify_with_csi.",
                possible_causes=["Project metadata and StructuralModel both lack units"],
            ),
        )

    try:
        csi_units(units)
    except ValueError as exc:
        return _unsupported_model(prog_label, exc)

    # D9: SAP2000 or ETABS analyses the loads pushed to it, so the generated loads follow the current model first;
    # stored results whose loads change are then no longer current and the ecosystem analysis is rerun
    from .generated_loads import GeneratedLoadsRefused, recompute_generated_loads, refused_result

    try:
        generated = recompute_generated_loads(project)
    except GeneratedLoadsRefused as exc:
        return refused_result("verify_with_csi", exc)

    stored_results, not_compared_cases, stiffness_basis, result_source, result_source_reason, extra_notes = (
        _select_verification_inputs(project, include_modal=include_modal)
    )
    # A rerun is an analysis: it runs the model check before it solves and before SAP2000 or ETABS starts. Stored
    # results were checked by the tool that made them.
    check_warnings: List[str] = []
    if stored_results is None:
        check = _rerun_model_check(project, include_modal)
        if isinstance(check, ToolResult):
            return check
        check_warnings = check

    has_static = bool(getattr(model, "load_cases", None) or getattr(model, "load_combinations", None))
    has_model_modal = include_modal and any(
        getattr(ac, "type", "") == "modal" for ac in (getattr(model, "analysis_cases", None) or [])
    )
    has_stored_modal = include_modal and bool(
        stored_results and any(_is_modal_result(r) for r in stored_results.values())
    )
    if not (has_static or has_model_modal or has_stored_modal):
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="missing_input",
                message="The model has no load cases, load combinations, or modal analysis cases to verify.",
                possible_causes=["Apply loads or define a modal analysis case before calling verify_with_csi"],
            ),
        )

    _, shear_override = parse_stiffness_basis(stiffness_basis)

    # Build a deep copy for SAP2000 so the caller's project is never mutated.
    proj_for_csi = project.model_copy(deep=True)
    if shear_override is not None:
        for el in proj_for_csi.model.elements:
            if getattr(el, "type", None) == "beam":
                el.include_shear_deformation = shear_override

    # Ensure every stored modal case being verified has a matching ModalAnalysis on the SAP2000 copy.
    if include_modal and stored_results:
        from struct_core import ModalAnalysis

        existing_modal = {
            str(ac.id): ac
            for ac in (proj_for_csi.model.analysis_cases or [])
            if getattr(ac, "type", "") == "modal"
        }
        for case_id, res in stored_results.items():
            if not _is_modal_result(res):
                continue
            n_modes = len(getattr(getattr(res, "modal_result", None), "modes", None) or [])
            if n_modes <= 0:
                continue
            if case_id not in existing_modal:
                proj_for_csi.model.analysis_cases.append(
                    ModalAnalysis(id=case_id, num_modes=n_modes)
                )
            elif int(getattr(existing_modal[case_id], "num_modes", 0)) != n_modes:
                existing_modal[case_id].num_modes = n_modes

    # One mass source for the modal and response spectrum cases, the one the analysis tools use (C13); the program
    # gets it as its default mass source, and a case on another source is not compared
    try:
        dynamic_ms, mass_not_comparable, mass_notes = _verification_mass_source(
            project, proj_for_csi.model, prog_label=prog_label
        )
    except ValueError as exc:
        return ToolResult.failure("verify_with_csi", AgentError(error_type="invalid_input", message=str(exc)))
    extra_notes.extend(mass_notes)
    if dynamic_ms is not None:
        proj_for_csi.model.analysis_cases = [
            ac for ac in proj_for_csi.model.analysis_cases if str(ac.id) not in mass_not_comparable
        ]
        proj_for_csi.model.mass_source = dynamic_ms
        proj_for_csi.model.mass_sources = [dynamic_ms]
        not_compared_cases = {**not_compared_cases, **mass_not_comparable}
        if stored_results is not None:
            stored_results = {k: r for k, r in stored_results.items() if k not in mass_not_comparable}

    # Validate the CSI export of the copy before touching COM or checking installation.
    try:
        if prog == "etabs":
            validate_etabs_export(
                proj_for_csi.model,
                allow_partial_export=False,
                writer_name="verify_with_csi",
            )
        else:
            validate_sap2000_export(
                proj_for_csi.model,
                allow_shells=False,
                allow_partial_export=False,
                writer_name="verify_with_csi",
            )
    except ValueError as exc:
        return _unsupported_model(prog_label, exc)

    availability_fn = etabs_availability if prog == "etabs" else sap2000_availability
    available, reason = availability_fn(program_path=program_path)
    if not available:
        env_var = "ETABS_EXE / ETABS_PATH" if prog == "etabs" else "SAP2000_PATH"
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="csi_unavailable",
                message=reason,
                possible_causes=[
                    f"{prog_label} is not installed on this machine",
                    f"{env_var} environment variable is not set",
                    "comtypes is not installed in the active Python environment",
                ],
            ),
        )

    eco_applied = None
    if stored_results is not None:
        eco_res = stored_results
    else:
        try:
            eco_res, eco_applied = run_ecosystem_with_loads(
                project,
                include_modal=include_modal,
                include_shear_deformation=shear_override,
                stiffness_basis=stiffness_basis,
                mass_source=dynamic_ms,
            )
            eco_res = {k: r for k, r in eco_res.items() if k not in mass_not_comparable}
        except Exception as exc:
            return ToolResult.failure(
                "verify_with_csi",
                AgentError(
                    error_type="solver_failure",
                    message=f"Ecosystem rerun failed before {prog_label} comparison: {exc}",
                    possible_causes=["Unstable model or invalid boundary conditions/loads"],
                ),
            )

    if prog == "etabs":
        result_source_reason = result_source_reason.replace("SAP2000", "ETABS")
    try:
        if prog == "etabs":
            report = verify_project_with_etabs(
                proj_for_csi,
                ecosystem_results=eco_res,
                ecosystem_applied_loads=eco_applied,
                not_compared_cases=not_compared_cases,
                modal_eigen_tol=DEFAULT_MODAL_EIGEN_TOL,
                include_modal=include_modal,
                program_path=program_path,
                stiffness_basis=stiffness_basis,
                result_source=result_source,
                mass_source=dynamic_ms,
            )
        else:
            report = verify_project_with_sap2000(
                proj_for_csi,
                ecosystem_results=eco_res,
                ecosystem_applied_loads=eco_applied,
                not_compared_cases=not_compared_cases,
                modal_eigen_tol=DEFAULT_MODAL_EIGEN_TOL,
                include_modal=include_modal,
                strict_shells=False,
                program_path=program_path,
                stiffness_basis=stiffness_basis,
                result_source=result_source,
                mass_source=dynamic_ms,
            )
    except CsiApiError as exc:
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="csi_failure",
                message=str(exc),
                possible_causes=[f"{prog_label} failed to start, build, solve, or return results"],
            ),
        )
    except ValueError as exc:
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="unsupported_model",
                message=str(exc),
                possible_causes=[f"Model contains unsupported features for {prog_label} live verification"],
            ),
        )
    except Exception as exc:
        return ToolResult.failure(
            "verify_with_csi",
            AgentError(
                error_type="verification_failure",
                message=f"{prog_label} verification failed: {exc}",
                possible_causes=[f"Unexpected {prog_label} or comparison failure"],
            ),
        )

    combined_notes = list(extra_notes) + list(report.notes)
    data: Dict[str, Any] = {
        "program": report.program,
        "program_version": report.program_version,
        "overall_status": report.overall_status,
        "all_agreed": report.all_agreed,
        "has_unexplained_differences": report.has_unexplained_differences,
        "stiffness_basis": report.stiffness_basis,
        "result_source": report.result_source,
        "result_source_reason": result_source_reason,
        "cases_compared": [c.case_id for c in report.cases],
        "not_compared_cases": dict(report.not_compared_cases),
        "largest_differences": list(report.largest_differences(limit=10)),
        "summary_table": report.format_table(),
        "missing_in_csi": list(report.missing_in_csi),
        "missing_in_ecosystem": list(report.missing_in_ecosystem),
        "skipped_cases": list(report.skipped_cases),
        "push_messages": list(report.push_messages),
        "notes": combined_notes,
        "report": report.to_dict(),
    }
    if report.condition_number is not None:
        data["condition_number"] = report.condition_number
    if report.modal_eigen_tol is not None:
        data["modal_eigen_tol"] = report.modal_eigen_tol
    if check_warnings:
        data["warnings"] = check_warnings

    data["generated_loads"] = generated
    return ToolResult.success("verify_with_csi", data=data)


def _import_report(reader: Any, model: Any) -> Dict[str, Any]:
    """The imported materials, the reader's notes (e.g. a concrete material without f'c), and what the model still
    needs before reinforced-concrete design."""
    from .model import _material_summary, missing_design_inputs

    report: Dict[str, Any] = {"materials": [_material_summary(m) for m in model.materials]}
    if getattr(model, "diaphragms", None):
        report["n_diaphragms"] = len(model.diaphragms)
    if getattr(reader, "messages", None):
        report["import_notes"] = list(reader.messages)
    if getattr(reader, "ignored_tables", None):
        report["ignored_tables"] = list(reader.ignored_tables)
    if getattr(reader, "dropped_items", None):
        report["dropped_items"] = list(reader.dropped_items)
    missing = missing_design_inputs(model)
    if missing:
        report["before_design"] = missing
    return report


def _add_reinforcement(project: Any, fy: Optional[float], fyt: Optional[float], cover: Optional[float]) -> list:
    """Give the concrete frame sections without reinforcement in the file the bars ``fy`` / ``fyt`` (materials 'REBAR'
    and, when ``fyt`` differs, 'REBAR_TRANSVERSE') and the clear ``cover`` in the model units; nothing when neither is given.
    Returns the defaults applied."""
    if fy is None and fyt is None and cover is None:
        return []
    from .. import defaults
    from .materials import rebar_material
    from .units_input import check_realistic

    model = project.model
    units = project.metadata.units
    concrete = {m.id for m in model.materials if getattr(m, "type", None) == "concrete"}
    bare = [i for i, sec in enumerate(model.sections)
            if sec.material_id in concrete and hasattr(sec, "cover") and sec.rebar_material_id is None]
    if not bare:
        return []
    taken = {str(m.id) for m in model.materials}
    longitudinal, applied = rebar_material("REBAR" if "REBAR" not in taken else "REBAR_IMPORT", units=units, fy=fy)
    model.materials.append(longitudinal)
    transverse = longitudinal
    if fyt is not None and fyt != longitudinal.fy:
        transverse, used = rebar_material("REBAR_TRANSVERSE", units=units, fy=fyt)
        model.materials.append(transverse)
        applied += used
    if cover is None:
        cover = defaults.COVER.in_units(units)
        applied.append(defaults.COVER.record(model_units=units))
    check_realistic("cover", cover, units)
    for i in bare:
        sec = model.sections[i]
        model.sections[i] = sec.model_copy(update={
            "rebar_material_id": longitudinal.id, "transverse_rebar_material_id": transverse.id,
            "cover": sec.cover if sec.cover is not None else cover})
    return applied
