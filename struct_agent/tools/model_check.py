"""
Model checking and open CSI model import tools for struct_agent.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from struct_core import EditLog, ModelCheckReport, ModelReadReport, ResultsReadReport

from ..model_check import (
    RESULTS_CHECK_IDS,
    VALID_REPORT_FORMATS,
    VALID_RESULTS_TOPICS,
    VALID_TOPICS,
    describe_model_topic,
    describe_results_topic,
    dropped_item_rows,
    run_checks,
    run_results_checks,
    write_report,
)
from ..model_check.results_report import ResultsPart
from ..model_check.results_drifts import computed_story_drifts
from ..model_check.results_story_computed import computed_max_avg_drifts, computed_story_forces
from ..edits import load_log, log_path, unsaved_edit_time
from .base import AgentError, ToolResult
from .link import _import_report


def attach_args(tool_name: str, program: Any, process_id: Any) -> Union[ToolResult, Tuple[str, Any, Any]]:
    """Validate ``program`` and ``process_id`` of an open-model tool. Returns a failure ToolResult, or the program
    key, a new (unconnected) live session, and the CSI error class to catch."""
    if not isinstance(program, str) or not program.strip():
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="invalid_input",
                message="program must be a non-empty string ('sap2000' or 'etabs').",
            ),
        )
    prog_key = program.strip().lower()
    if prog_key not in {"sap2000", "etabs"}:
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="invalid_input",
                message=f"Unsupported CSI program {program!r}; expected 'sap2000' or 'etabs'.",
            ),
        )
    if process_id is not None and (isinstance(process_id, bool) or not isinstance(process_id, int) or process_id <= 0):
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="invalid_input",
                message=f"process_id must be a positive integer when provided, got {process_id!r}.",
            ),
        )

    try:
        from struct_link.backends.csi.com import CsiApiError
        from struct_link.registry import get_live_session
    except ImportError as exc:
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="dependency_error",
                message=f"struct_link live CSI session is unavailable: {exc}",
                possible_causes=["struct_link or pywin32/comtypes is not installed in the active environment"],
            ),
        )
    return prog_key, get_live_session(prog_key), CsiApiError


def _unsaved_edits(tool_name: str, prog_key: str, read_report: Any) -> Optional[ToolResult]:
    """A failure when edits were applied to an ETABS model after its last save (MODEL_EDITS_PLAN.md §4.4): ETABS is
    read from the .$et of the last save, which does not hold them, so the read would return the model before the
    edits without notice. SAP2000 is read from its tables, which hold them."""
    if prog_key != "etabs" or read_report is None or read_report.model_file is None:
        return None  # no model file, so no edit log beside it
    model_file = Path(read_report.model_file)
    when = unsaved_edit_time(model_file)
    if when is None:
        return None
    return ToolResult.failure(tool_name, AgentError(
        error_type="csi_attach_or_read_failure",
        message=(f"Edits were applied to {model_file} at {when} (edit log {log_path(model_file)}) after its last "
                 "save, and ETABS is read from the .$et of the last save, which does not hold them. Save the model in "
                 "ETABS, then read it again."),
    ))


def import_open_model(
    program: str,
    process_id: Optional[int] = None,
) -> ToolResult:
    """
    Attach to an already running SAP2000 or ETABS instance, read the open model with partial import,
    and detach cleanly without closing the program or changing the open model.

    Parameters
    ----------
    program : str
        CSI program name: ``"sap2000"`` or ``"etabs"``.
    process_id : int, optional
        Optional OS process ID of the running SAP2000.exe or ETABS.exe instance when attaching to
        a specific instance among multiple running sessions.

    Returns
    -------
    ToolResult
        Success ToolResult containing ``project``, ``read_report`` (:class:`struct_core.ModelReadReport`),
        and model/report summary counts.
    """
    args = attach_args("import_open_model", program, process_id)
    if isinstance(args, ToolResult):
        return args
    prog_key, session, CsiApiError = args
    attached = False
    try:
        session.attach(pid=process_id)
        attached = True
        project = session.read_model(allow_partial_import=True)
        read_report = getattr(session, "read_report", None)
    except (CsiApiError, ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
        return ToolResult.failure(
            "import_open_model",
            AgentError(
                error_type="csi_attach_or_read_failure",
                message=f"Failed to read open {prog_key.upper()} model: {exc}",
                possible_causes=[
                    f"No running {prog_key.upper()} instance is available to attach to",
                    "In ETABS, the open model has never been saved to a .edb file",
                    "The open model is locked or missing required units/definitions",
                ],
            ),
        )
    finally:
        if attached or session.is_connected():
            session.close()

    unsaved = _unsaved_edits("import_open_model", prog_key, read_report)
    if unsaved is not None:
        return unsaved
    if read_report is not None:
        project.read_report = read_report
    project.model_check_report = None

    model = project.model
    n_dropped = len(read_report.dropped_items) if read_report is not None else len(session.dropped_items)
    return ToolResult.success(
        "import_open_model",
        data={
            "project": project,
            "read_report": read_report,
            "program": prog_key,
            "saved_state": read_report.saved_state_note() if read_report is not None else None,
            "n_nodes": len(model.nodes),
            "n_elements": len(model.elements),
            "n_load_patterns": len(getattr(model, "load_patterns", [])),
            "n_dropped_items": n_dropped,
            **_import_report(session, model),
        },
        next_suggested_stage="MODEL_CREATED",
    )


def _results_summary(report: ResultsReadReport) -> Dict[str, Any]:
    """Counts, case status, and not-read reasons of a results read (the values stay on the project)."""
    return {
        "program": report.program,
        "units": report.units,
        "read_time": report.read_time,
        "model_locked": report.model_locked,
        "case_status": [{"name": s.name, "case_type": s.case_type, "status": s.status} for s in report.case_status],
        "combinations": [c.name for c in report.combinations],
        "n_base_reaction_rows": len(report.base_reactions),
        "n_story_point_displacements": len(report.joint_displacements),
        "modal_cases": {name: len(res.modes) for name, res in report.modal.items()},
        "n_story_drifts": len(report.story_drifts),
        "story_drift_source": sorted({d.source for d in report.story_drifts}),
        "n_story_forces": len(report.story_forces),
        "n_max_avg_drifts": len(report.max_avg_drifts),
        "n_diaphragm_displacements": len(report.diaphragm_displacements),
        "n_joint_masses": len(report.joint_masses),
        "concrete_design_code": report.concrete_design_code,
        "n_concrete_design_rows": len(report.concrete_design),
        "not_read": [entry.reason() for entry in report.not_read],
    }


def import_open_results(
    program: str,
    process_id: Optional[int] = None,
) -> ToolResult:
    """
    Attach to a running SAP2000 or ETABS instance, read the open model (as ``import_open_model``) and the analysis
    results the program has, and detach without closing or changing anything. Nothing is run or unlocked. Results are
    read only from a locked model; on an unlocked model every case and combination is listed as not read.

    Read: the status of every analysis case and combination; base reactions of each finished case and readable
    combination (``Results.BaseReact``); joint displacements at the story points; modal periods and participating
    mass ratios; story drifts (ETABS: ``Results.StoryDrifts``; SAP2000: computed from the joint displacements by
    :func:`struct_agent.model_check.results_drifts.computed_story_drifts`); assembled joint masses
    (``Results.AssembledJointMass_1``); story forces and maximum over average edge drifts (ETABS: its display tables,
    with the diaphragm center of mass displacements; SAP2000: computed from the column end forces and the story point
    displacements by :mod:`struct_agent.model_check.results_story_computed`); the concrete frame design summary
    (code, and per beam, column, and joint: section, design combinations, required steel areas, ratios, and the
    program's error and warning text) where the design was run and is current. Values are in the model's units.

    Parameters
    ----------
    program : str
        CSI program name: ``"sap2000"`` or ``"etabs"``.
    process_id : int, optional
        OS process ID of the SAP2000.exe or ETABS.exe instance, when several are running.

    Returns
    -------
    ToolResult
        Success ToolResult with ``project`` (holding ``read_report`` and ``results_read_report``), ``read_report``,
        and ``results`` (a summary: case status, counts, and the reasons of everything not read).
    """
    args = attach_args("import_open_results", program, process_id)
    if isinstance(args, ToolResult):
        return args
    prog_key, session, CsiApiError = args
    try:
        session.attach(pid=process_id)
        project = session.read_model(allow_partial_import=True)
        read_report = session.read_report
        report, results = session.read_results()
    except (CsiApiError, ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
        return ToolResult.failure(
            "import_open_results",
            AgentError(
                error_type="csi_attach_or_read_failure",
                message=f"Failed to read the results of the open {prog_key.upper()} model: {exc}",
                possible_causes=[
                    f"No running {prog_key.upper()} instance is available to attach to",
                    "In ETABS, the open model has never been saved to a .edb file",
                ],
            ),
        )
    finally:
        if session.is_connected():
            session.close()

    unsaved = _unsaved_edits("import_open_results", prog_key, read_report)
    if unsaved is not None:
        return unsaved
    if report.model_locked and not session.PROGRAM_STORY_DRIFTS:
        drifts, not_computed = computed_story_drifts(project.model, results)
        report.story_drifts.extend(drifts)
        report.not_read.extend(not_computed)
        dropped = any(d.kind in ("frame", "area") for d in read_report.dropped_items)
        forces, not_computed = computed_story_forces(project.model, report.column_end_forces, results, dropped,
                                                     report.messages)
        report.story_forces.extend(forces)
        report.not_read.extend(not_computed)
        edges, not_computed = computed_max_avg_drifts(project.model, results, report.messages)
        report.max_avg_drifts.extend(edges)
        report.not_read.extend(not_computed)
    project.read_report = read_report
    project.results_read_report = report
    project.model_check_report = None
    project.results_check_report = None
    return ToolResult.success(
        "import_open_results",
        data={"project": project, "read_report": read_report, "saved_state": read_report.saved_state_note(),
              "results": _results_summary(report)},
        next_suggested_stage="MODEL_CREATED",
    )


def _require_read_report(tool_name: str, project: Any) -> Optional[ToolResult]:
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="missing_input",
                message=f"No Project or StructuralModel provided to {tool_name}.",
                possible_causes=["Call import_open_model first to read an open SAP2000 or ETABS model"],
            ),
        )
    rr = getattr(project, "read_report", None)
    if not isinstance(rr, ModelReadReport):
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="missing_input",
                message=(
                    f"{tool_name} requires the ModelReadReport stored by import_open_model; "
                    "project.read_report is missing."
                ),
                possible_causes=["Call import_open_model('sap2000' | 'etabs') before calling this tool"],
            ),
        )
    return None


def _summarize_check_report(report: ModelCheckReport, checks_run: List[str]) -> Dict[str, Any]:
    rr = report.read_report
    return {
        "program": rr.program,
        "version": rr.version,
        "model_file": rr.model_file,
        "units": rr.units,
        "read_time": rr.read_time,
        "checks_run": checks_run,
        "counts": {
            "error": report.error_count,
            "warning": report.warning_count,
            "info": report.info_count,
            "total_findings": len(report.findings),
            "not_checked": len(report.not_checked),
            "dropped_items": len(rr.dropped_items),
        },
        "findings": [
            {
                "check_id": f.check_id,
                "severity": f.severity,
                "objects": f.formatted_objects(rr),
                "raw_objects": [[kind, oid] for kind, oid in f.objects],
                "clause": f.clause,
                "message": f.message,
                "has_fix": f.fix is not None,  # propose_fix can propose it (MODEL_EDITS_PLAN.md §3)
            }
            for f in report.findings
        ],
        "not_checked": [
            {"item": nc.item, "objects": [rr.describe_object(kind, oid) for kind, oid in nc.objects], "reason": nc.reason}
            for nc in report.not_checked
        ],
        "dropped_items": dropped_item_rows(rr),
        "defaults_applied": [d.model_dump(mode="json") for d in report.defaults_applied],
    }


def check_model(
    project: Any,
    checks: Optional[Sequence[str]] = None,
) -> ToolResult:
    """
    Run deterministic model checks (all checks or the listed check IDs) on the imported open CSI model.

    Uses the ``ModelReadReport`` stored on ``project.read_report`` by ``import_open_model`` and stores
    the resulting ``ModelCheckReport`` on ``project.model_check_report``. Does not modify the program model.
    """
    missing = _require_read_report("check_model", project)
    if missing is not None:
        return missing

    check_ids: Optional[List[str]] = None
    if checks is not None:
        if isinstance(checks, (str, bytes)) or not isinstance(checks, Sequence) or len(checks) == 0:
            return ToolResult.failure(
                "check_model",
                AgentError(
                    error_type="invalid_input",
                    message="checks must be a non-empty list of check IDs (e.g. ['MC01', 'MC05']) or None.",
                ),
            )
        check_ids = [str(c).strip().upper() for c in checks]

    try:
        report = run_checks(project, project.read_report, check_ids=check_ids)
    except ValueError as exc:
        return ToolResult.failure(
            "check_model",
            AgentError(error_type="invalid_input", message=str(exc)),
        )

    project.model_check_report = report
    from ..model_check import CHECK_REGISTRY

    ran = check_ids if check_ids is not None else list(CHECK_REGISTRY.keys())
    return ToolResult.success("check_model", data=_summarize_check_report(report, ran))


def describe_model(
    project: Any,
    topic: str,
) -> ToolResult:
    """
    Return a read-only summary of one aspect of the imported CSI model (sections, load_patterns,
    cases, combinations, mass_source, materials, stories, or seismic_criteria), using program labels and listing items
    not included. Does not modify the program model.
    """
    missing = _require_read_report("describe_model", project)
    if missing is not None:
        return missing

    if not isinstance(topic, str) or not topic.strip():
        return ToolResult.failure(
            "describe_model",
            AgentError(
                error_type="invalid_input",
                message=f"topic must be a non-empty string in {list(VALID_TOPICS)}.",
            ),
        )

    try:
        payload = describe_model_topic(project, project.read_report, topic)
    except ValueError as exc:
        return ToolResult.failure(
            "describe_model",
            AgentError(error_type="invalid_input", message=str(exc)),
        )

    return ToolResult.success("describe_model", data=payload)


def _require_results(tool_name: str, project: Any) -> Optional[ToolResult]:
    missing = _require_read_report(tool_name, project)
    if missing is not None:
        return missing
    if not isinstance(project.results_read_report, ResultsReadReport):
        return ToolResult.failure(
            tool_name,
            AgentError(
                error_type="missing_input",
                message=f"{tool_name} requires the ResultsReadReport stored by import_open_results; "
                        "project.results_read_report is missing.",
                possible_causes=["Call import_open_results('sap2000' | 'etabs') before calling this tool"],
            ),
        )
    return None


def _results_check_args(checks: Any, drift_limit_structure_type: Any, beta_stability: Any) -> Union[str, Any]:
    """The check IDs (None for all), or an error message for an invalid argument."""
    from struct_load import DRIFT_LIMIT_STRUCTURE_TYPES

    if drift_limit_structure_type is not None and drift_limit_structure_type not in DRIFT_LIMIT_STRUCTURE_TYPES:
        return (f"drift_limit_structure_type must be a row of ASCE 7-22 Table 12.12-1, one of "
                f"{list(DRIFT_LIMIT_STRUCTURE_TYPES)}, got {drift_limit_structure_type!r}.")
    if beta_stability is not None and (isinstance(beta_stability, bool) or not isinstance(beta_stability, (int, float))
                                       or not math.isfinite(beta_stability) or beta_stability <= 0.0):
        return f"beta_stability must be a positive number (ASCE 7-22 Eq. 12.8-19), got {beta_stability!r}."
    if checks is None:
        return None
    if isinstance(checks, (str, bytes)) or not isinstance(checks, Sequence) or len(checks) == 0:
        return f"checks must be a non-empty list of results check IDs from {list(RESULTS_CHECK_IDS)}, or None."
    return [str(c).strip().upper() for c in checks]


def check_results(
    project: Any,
    checks: Optional[Sequence[str]] = None,
    drift_limit_structure_type: Optional[str] = None,
    beta_stability: Optional[float] = None,
) -> ToolResult:
    """
    Run the results checks RC01-RC06 (or the listed IDs) on the program's results read by ``import_open_results``,
    and store the report on ``project.results_check_report``. Nothing is run in the program and the model is not
    changed; results are read only from a locked model, so on an unlocked model every check is "not checked".

    ``drift_limit_structure_type`` is the row of ASCE 7-22 Table 12.12-1 for RC03 (one of
    ``struct_load.DRIFT_LIMIT_STRUCTURE_TYPES``); None applies ``defaults.DRIFT_LIMIT_STRUCTURE_TYPE`` and reports it.
    ``beta_stability`` is beta of Eq. 12.8-19 for RC05 (positive; RC05 also tests that it is not less than
    1.25/Omega_0 of each pattern); None applies ``defaults.BETA_STABILITY`` and reports it.
    """
    missing = _require_results("check_results", project)
    if missing is not None:
        return missing
    check_ids = _results_check_args(checks, drift_limit_structure_type, beta_stability)
    if isinstance(check_ids, str):
        return ToolResult.failure("check_results", AgentError(error_type="invalid_input", message=check_ids))
    try:
        report = run_results_checks(project, check_ids, drift_limit_structure_type=drift_limit_structure_type,
                                    beta_stability=beta_stability)
    except ValueError as exc:
        return ToolResult.failure("check_results", AgentError(error_type="invalid_input", message=str(exc)))
    project.results_check_report = report
    rr = project.results_read_report
    data = _summarize_check_report(report, check_ids if check_ids is not None else list(RESULTS_CHECK_IDS))
    data.update({"results_read_time": rr.read_time, "model_locked": rr.model_locked,
                 "concrete_design_code": rr.concrete_design_code})
    return ToolResult.success("check_results", data=data)


def describe_results(
    project: Any,
    topic: str,
) -> ToolResult:
    """
    Answer a read-only question on the program's results read by ``import_open_results``: ``topic`` is one of
    case_status, base_reactions, modal, story_drifts, story_forces, or design_summary. Values are the program's, in
    the model's units, with program labels; what was not read is listed with its reason. The model is not changed.
    """
    missing = _require_results("describe_results", project)
    if missing is not None:
        return missing
    try:
        payload = describe_results_topic(project, topic)
    except ValueError as exc:
        return ToolResult.failure("describe_results", AgentError(error_type="invalid_input", message=str(exc)))
    return ToolResult.success("describe_results", data=payload)


def _load_model_edits(project: Any) -> Optional[EditLog]:
    """Load the model's edit log when present and non-empty, else None."""
    if not project.read_report.model_file:
        return None
    loaded = load_log(Path(project.read_report.model_file))
    return loaded if loaded.entries else None


def export_model_check_report(
    project: Any,
    path: Union[str, Path],
    format: str,
) -> ToolResult:
    """
    Write the stored model check report (``project.model_check_report``, from ``check_model``), when the results were
    read and checked (``project.results_check_report``, from ``check_results``), its results part, and when the model
    has an edit log beside its file, its edits part, to ``path`` as ``'markdown'`` or ``'html'`` (required, no
    default). At least one of ``model_check_report`` and ``results_check_report`` must exist. Does not modify the
    program model.
    """
    missing = _require_read_report("export_model_check_report", project)
    if missing is not None:
        return missing

    report = project.model_check_report
    checks = project.results_check_report
    if not isinstance(report, ModelCheckReport) and not isinstance(checks, ModelCheckReport):
        return ToolResult.failure(
            "export_model_check_report",
            AgentError(
                error_type="missing_input",
                message="No check report to export: call check_model or check_results (or both) first.",
                possible_causes=["Neither check_model nor check_results has been run on this project"],
            ),
        )
    results = (ResultsPart(results=project.results_read_report, checks=checks)
               if isinstance(checks, ModelCheckReport) and isinstance(project.results_read_report, ResultsReadReport)
               else None)

    if not isinstance(path, (str, Path)) or not str(path).strip():
        return ToolResult.failure(
            "export_model_check_report",
            AgentError(error_type="invalid_input", message="path must be a non-empty file path."),
        )
    if not isinstance(format, str) or format.strip().lower() not in VALID_REPORT_FORMATS:
        return ToolResult.failure(
            "export_model_check_report",
            AgentError(
                error_type="invalid_input",
                message=f"format must be 'markdown' or 'html', got {format!r}.",
            ),
        )

    fmt_key = format.strip().lower()
    try:
        edits = _load_model_edits(project)
        out_path = write_report(report, path, fmt_key, results, edits)
    except (ValueError, OSError) as exc:
        return ToolResult.failure(
            "export_model_check_report",
            AgentError(error_type="export_failure", message=f"Failed to write model check report: {exc}"),
        )

    return ToolResult.success(
        "export_model_check_report",
        data={
            "path": str(out_path),
            "format": fmt_key,
            "size_bytes": out_path.stat().st_size,
            "counts": None if report is None else {
                "error": report.error_count,
                "warning": report.warning_count,
                "info": report.info_count,
                "not_checked": len(report.not_checked),
                "dropped_items": len(report.read_report.dropped_items),
            },
            "results_counts": None if results is None else {
                "error": checks.error_count,
                "warning": checks.warning_count,
                "info": checks.info_count,
                "not_checked": len(checks.not_checked),
            },
            "edit_entries": len(edits.entries) if edits is not None else 0,
        },
    )
