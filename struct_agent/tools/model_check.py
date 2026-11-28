"""
Model checking and open CSI model import tools for struct_agent.
"""

from __future__ import annotations

from typing import Optional

from .base import AgentError, ToolResult
from .link import _import_report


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
    if not isinstance(program, str) or not program.strip():
        return ToolResult.failure(
            "import_open_model",
            AgentError(
                error_type="invalid_input",
                message="program must be a non-empty string ('sap2000' or 'etabs').",
            ),
        )
    prog_key = program.strip().lower()
    if prog_key not in {"sap2000", "etabs"}:
        return ToolResult.failure(
            "import_open_model",
            AgentError(
                error_type="invalid_input",
                message=f"Unsupported CSI program {program!r}; expected 'sap2000' or 'etabs'.",
            ),
        )
    if process_id is not None and (isinstance(process_id, bool) or not isinstance(process_id, int) or process_id <= 0):
        return ToolResult.failure(
            "import_open_model",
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
            "import_open_model",
            AgentError(
                error_type="dependency_error",
                message=f"struct_link live CSI session is unavailable: {exc}",
                possible_causes=["struct_link or pywin32/comtypes is not installed in the active environment"],
            ),
        )

    session = get_live_session(prog_key)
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
