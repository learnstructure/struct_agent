"""
Edit tools on the model open in SAP2000 or ETABS (``MODEL_EDITS_PLAN.md`` §6). They only propose: each returns a
change list, which the runner holds as pending, and which is applied only after a person confirms it through the
host (``AgentRunner.confirm_edit``). No tool here applies or confirms an edit.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence

from struct_core import ModelCheckFinding
from struct_link.backends.csi.com import COMError
from struct_link.backends.csi.edits import model_identity, present_units

from ..edits import EditRefused, change_list_lines, load_log, log_path, rsa_fix_change_list, undo_change_list
from ..edits.attach import attach
from ..edits.combination_proposals import combination_change_list
from ..edits.frame_proposals import frame_change_list
from ..edits.load_proposals import load_change_list
from ..edits.log import same_file
from ..edits.proposals import latest_undoable
from .base import AgentError, ToolResult

# Errors of the program calls (CsiApiError and EditRefused are RuntimeErrors; COMError when the program is busy or
# shows a dialog) and of the inputs, as the open-model tools of tools/model_check.py catch them
_ERRORS = (RuntimeError, ValueError, KeyError, TypeError, OSError, COMError)

WAITING = ("Waiting for the engineer's confirmation in the program window. This tool cannot apply the change list, "
           "and a reply in the chat is not a confirmation.")


def _failure(tool: str, exc: Exception) -> ToolResult:
    kind = "edit_refused" if isinstance(exc, EditRefused) else "csi_attach_or_read_failure"
    return ToolResult.failure(tool, AgentError(error_type=kind, message=str(exc)))


def _read_report(tool: str, project: Any) -> Any:
    rr = getattr(project, "read_report", None) if project is not None else None
    if rr is None:
        raise EditRefused(f"{tool} needs the model read from the program first (import_open_model or "
                          "import_open_results).")
    return rr


def _candidates(project: Any, check_id: str, objects: Optional[Sequence[str]]) -> List[ModelCheckFinding]:
    report = project.results_check_report if check_id.upper().startswith("RC") else project.model_check_report
    if report is None:
        raise EditRefused(f"No checks were run for {check_id}: call check_results (RC checks) or check_model (MC "
                          "checks) first.")
    wanted = [str(o) for o in (objects or [])]
    return [f for f in report.findings if f.check_id == check_id.upper() and f.fix is not None
            and all(w in {oid for _, oid in f.objects} for w in wanted)]


def _same_model(session: Any, rr: Any) -> Any:
    """The identity of the open model, which must be the model that was read."""
    ident = model_identity(session.sap_model)
    if not same_file(ident.model_file, rr.model_file):
        raise EditRefused(f"The open model is {ident.model_file}, not {rr.model_file}, which was read; read the open "
                          "model again.")
    return ident


def propose_fix(project: Any, check_id: str, objects: Optional[Sequence[str]] = None,
                process_id: Optional[int] = None) -> ToolResult:
    """
    Propose the fix that a finding states as data (E1: the response spectrum scale factor of RC02, times V/V_t,
    rounded up to 4 significant figures). Reads the program, changes nothing, and returns a change list (object,
    old value, new value, side effects) that the engineer applies or rejects in the program window.

    Parameters
    ----------
    check_id : str
        The check whose finding is fixed, e.g. ``"RC02"``.
    objects : list of str, optional
        Names of objects of the finding (e.g. the response spectrum case), when the check has several findings.
    process_id : int, optional
        Process ID of SAP2000.exe or ETABS.exe, when several instances run.
    """
    tool = "propose_fix"
    try:
        rr = _read_report(tool, project)
        found = _candidates(project, check_id, objects)
        if len(found) != 1:
            names = [[oid for _, oid in f.objects] for f in found]
            raise EditRefused(f"{len(found)} {check_id} findings with a fix match objects {list(objects or [])}"
                              + (f" ({names}); name the objects of one." if found else "."))
        session, pid = attach(rr.program, process_id)
        try:
            ident = _same_model(session, rr)
            with present_units(session.sap_model, found[0].fix.units):
                cl = rsa_fix_change_list(session.sap_model, found[0], program=rr.program, version=session.version,
                                         process_id=pid, model_file=str(ident.model_file), locked=ident.locked)
        finally:
            session.close()
    except _ERRORS as exc:  # returned to the model with its reason; nothing was changed
        return _failure(tool, exc)
    return ToolResult.success(tool, data={"change_list": cl, "change_list_lines": change_list_lines(cl),
                                          "status": WAITING})


def propose_frame_edit(project: Any, selection: Dict[str, Any], section: Optional[str] = None,
                       modifiers: Optional[Dict[str, Any]] = None, releases: Optional[Dict[str, Any]] = None,
                       process_id: Optional[int] = None) -> ToolResult:
    """
    Propose a change of the section, the property modifiers, or the end releases of frame objects of the model open
    in SAP2000 or ETABS. Reads the program, changes nothing, and returns a change list with one row per frame object
    and change, which the engineer applies or rejects in the program window.

    Parameters
    ----------
    selection : dict
        Exactly one of ``{"frames": [names]}`` (SAP2000 names, ETABS unique names), ``{"group": name}``, or
        ``{"story": name, "members": ["column", "beam", "brace"]}`` (ETABS stories; in SAP2000 the levels of the
        read model, else refused).
    section : str, optional
        An existing frame section to assign.
    modifiers : dict, optional
        Unitless modifiers to set, by name (``area``, ``shear_area_2``, ``shear_area_3``, ``torsion``, ``i22``,
        ``i33``, ``mass``, ``weight``); the others keep each frame's value.
    releases : dict, optional
        ``i_end`` and ``j_end`` (the released degrees of freedom, U1 to R3), optional ``i_fixity`` and ``j_fixity``
        (springs of released degrees of freedom, in model units), and optional ``force_unit``, ``length_unit``.
    process_id : int, optional
        Process ID of SAP2000.exe or ETABS.exe, when several instances run.
    """
    tool = "propose_frame_edit"
    try:
        rr = _read_report(tool, project)
        if rr.units is None:
            raise EditRefused("The read report states no units; read the model again (import_open_model).")
        session, pid = attach(rr.program, process_id)
        try:
            ident = _same_model(session, rr)
            with present_units(session.sap_model, rr.units):
                cl = frame_change_list(session.sap_model, project, rr, selection, section, modifiers, releases,
                                       version=session.version, process_id=pid, model_file=str(ident.model_file),
                                       locked=ident.locked)
        finally:
            session.close()
    except _ERRORS as exc:  # returned to the model with its reason; nothing was changed
        return _failure(tool, exc)
    return ToolResult.success(tool, data={"change_list": cl, "change_list_lines": change_list_lines(cl),
                                          "status": WAITING})


def _propose_in_model_units(tool: str, project: Any, process_id: Optional[int],
                            build: Callable[..., Any]) -> ToolResult:
    """Attach, check that the open model is the one read, and call ``build(m, rr, version=, process_id=, model_file=,
    locked=)`` in the read report's units; the result is the change list, or the refusal."""
    try:
        rr = _read_report(tool, project)
        if rr.units is None:
            raise EditRefused("The read report states no units; read the model again (import_open_model).")
        session, pid = attach(rr.program, process_id)
        try:
            ident = _same_model(session, rr)
            with present_units(session.sap_model, rr.units):
                cl = build(session.sap_model, rr, version=session.version, process_id=pid,
                           model_file=str(ident.model_file), locked=ident.locked)
        finally:
            session.close()
    except _ERRORS as exc:  # returned to the model with its reason; nothing was changed
        return _failure(tool, exc)
    return ToolResult.success(tool, data={"change_list": cl, "change_list_lines": change_list_lines(cl),
                                          "status": WAITING})


def propose_load_edit(project: Any, add_pattern: Optional[Dict[str, Any]] = None,
                      frame_loads: Optional[Dict[str, Any]] = None, case_loads: Optional[Dict[str, Any]] = None,
                      process_id: Optional[int] = None) -> ToolResult:
    """
    Propose one load edit of the model open in SAP2000 or ETABS: add a load pattern, replace the distributed loads of
    one pattern on selected frames, or set or add pattern loads of a linear static case. Reads the program, changes
    nothing, and returns a change list that the engineer applies or rejects in the program window.

    Parameters
    ----------
    add_pattern : dict, optional
        ``name``, ``pattern_type`` (Dead, Super Dead, Live, Reduce Live, Quake, Wind, Snow, Other, Temperature, Roof
        Live), ``self_weight_multiplier`` (0 or more), ``add_load_case`` (true: the program adds the linear static case
        of the same name).
    frame_loads : dict, optional
        ``selection`` (as in propose_frame_edit), ``pattern``, ``direction`` (local 1 to 3, X, Y, projected X or Y,
        gravity, projected gravity), and ``value`` (force per length, uniform over the whole length) or ``values``
        with ``relative_distances`` (one linear segment); optional ``force_unit``, ``length_unit``. The load replaces
        every distributed load of the pattern on each frame.
    case_loads : dict, optional
        ``case`` (a linear static case) and ``loads``, a list of ``{pattern, scale_factor}`` to set or add; the case's
        other loads are kept.
    process_id : int, optional
        Process ID of SAP2000.exe or ETABS.exe, when several instances run.
    """
    return _propose_in_model_units(
        "propose_load_edit", project, process_id,
        lambda m, rr, **kw: load_change_list(m, project, rr, add_pattern, frame_loads, case_loads, **kw))


def propose_combination_edit(project: Any, combination: str, terms: List[Dict[str, Any]],
                             combo_type: Optional[str] = None, process_id: Optional[int] = None) -> ToolResult:
    """
    Propose a new load combination, or a change of the terms of an existing one, in the model open in SAP2000 or
    ETABS. Reads the program, changes nothing, and returns a change list that the engineer applies or rejects in the
    program window.

    Parameters
    ----------
    combination : str
        Name of the combination: a new name adds it, an existing name changes it.
    terms : list of dict
        ``{kind: "case" or "combination", name, scale_factor}``: terms to set or add. Terms of an existing combination
        that are not named keep their factors.
    combo_type : str, optional
        Required for a new combination (Linear Additive, Envelope, Absolute Additive, SRSS, Range Additive); refused for
        an existing one, whose type is not changed.
    process_id : int, optional
        Process ID of SAP2000.exe or ETABS.exe, when several instances run.
    """
    return _propose_in_model_units(
        "propose_combination_edit", project, process_id,
        lambda m, rr, **kw: combination_change_list(m, rr, combination, combo_type, terms, **kw))


def propose_undo(project: Any, process_id: Optional[int] = None) -> ToolResult:
    """
    Propose the undo of the latest applied edit of the open model (from its edit log). Each object must still hold the
    value read back after that edit, else nothing is proposed. Returns a change list that the engineer applies or
    rejects in the program window.
    """
    tool = "propose_undo"
    try:
        rr = _read_report(tool, project)
        session, pid = attach(rr.program, process_id)
        try:
            ident = _same_model(session, rr)
            log = load_log(ident.model_file)
            with present_units(session.sap_model, latest_undoable(log).change_list.units):
                cl = undo_change_list(session.sap_model, log, program=rr.program, version=session.version,
                                      process_id=pid, locked=ident.locked)
        finally:
            session.close()
    except _ERRORS as exc:  # returned to the model with its reason; nothing was changed
        return _failure(tool, exc)
    return ToolResult.success(tool, data={"change_list": cl, "change_list_lines": change_list_lines(cl),
                                          "status": WAITING})


def describe_edits(project: Any) -> ToolResult:
    """The edit log of the model that was read: each change list, how it ended, its copy, and whether it was undone.
    Reads only the log file beside the model."""
    tool = "describe_edits"
    try:
        rr = _read_report(tool, project)
        log = load_log(rr.model_file)
    except (EditRefused, ValueError, OSError) as exc:
        return _failure(tool, exc)
    entries = [{
        "id": e.change_list.id, "purpose": e.change_list.purpose, "undo_of": e.change_list.undo_of,
        "status": e.status, "confirmed_by": e.confirmed_by, "confirmed_time": e.confirmed_time,
        "finished_time": e.finished_time, "undone_by": e.undone_by,
        "copy_folder": e.copy_made.folder if e.copy_made is not None else None,
        "rows": change_list_lines(e.change_list)[1:1 + len(e.change_list.rows)],
    } for e in log.entries]
    return ToolResult.success(tool, data={"model_file": log.model_file, "log_file": str(log_path(rr.model_file)),
                                          "entries": entries})
