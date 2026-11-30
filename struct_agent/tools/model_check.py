"""
Model checking and open CSI model import tools for struct_agent.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from struct_core import ModelCheckReport, ModelReadReport, ResultsReadReport

from ..model_check import VALID_REPORT_FORMATS, VALID_TOPICS, describe_model_topic, run_checks, write_report
from ..model_check.results_drifts import computed_story_drifts
from ..model_check.results_story_computed import computed_max_avg_drifts, computed_story_forces
from .base import AgentError, ToolResult
from .link import _import_report


def _attach_args(tool_name: str, program: Any, process_id: Any) -> Union[ToolResult, Tuple[str, Any, Any]]:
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
    args = _attach_args("import_open_model", program, process_id)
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
            "n_nodes": len(model.nodes),
            "n_elements": len(model.elements),
            "n_load_cases": len(getattr(model, "load_cases", [])),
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
    args = _attach_args("import_open_results", program, process_id)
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
    return ToolResult.success(
        "import_open_results",
        data={"project": project, "read_report": read_report, "results": _results_summary(report)},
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
            }
            for f in report.findings
        ],
        "not_checked": [
            {"item": nc.item, "objects": [rr.describe_object(kind, oid) for kind, oid in nc.objects], "reason": nc.reason}
            for nc in report.not_checked
        ],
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
    cases, combinations, mass_source, materials, or stories), using program labels and listing items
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


def export_model_check_report(
    project: Any,
    path: Union[str, Path],
    format: str,
) -> ToolResult:
    """
    Write the stored ``ModelCheckReport`` (``project.model_check_report``) to ``path`` as
    ``'markdown'`` or ``'html'`` (required, no default). Does not modify the program model.
    """
    missing = _require_read_report("export_model_check_report", project)
    if missing is not None:
        return missing

    report = getattr(project, "model_check_report", None)
    if not isinstance(report, ModelCheckReport):
        return ToolResult.failure(
            "export_model_check_report",
            AgentError(
                error_type="missing_input",
                message="project.model_check_report is missing; call check_model before exporting the report.",
                possible_causes=["check_model has not been run yet on this project"],
            ),
        )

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
        out_path = write_report(report, path, fmt_key)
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
            "counts": {
                "error": report.error_count,
                "warning": report.warning_count,
                "info": report.info_count,
                "not_checked": len(report.not_checked),
                "dropped_items": len(report.read_report.dropped_items),
            },
        },
    )
