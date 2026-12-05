"""
Select objects of the model open in SAP2000 or ETABS (``struct_gui`` IMPLEMENTATION_PLAN.md Phase A, item 5; decision
D6), so that the engineer sees the objects of a finding in the program. The tool changes only the program's
selection (``struct_link.backends.csi.selection``): not the model, its lock, or its results.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import object_kind_nouns
from struct_link.backends.csi.selection import SELECTABLE_KINDS
from struct_link.backends.csi.selection import select_objects as select_program_objects

from ..edits.attach import EditRefused, attach
from ..model_check.names import name_list_text, program_names
from .base import AgentError, ToolResult
from .model_edit import _ERRORS, _read_report, _same_model


def program_object_name(rr: Any, kind: str, obj_id: str) -> str:
    """The program's own name of object ``obj_id`` (a struct_core ID of the read model): the SAP2000 name, or the
    ETABS unique name, as the read report records them."""
    labels = rr.object_labels[kind] if kind in rr.object_labels else {}
    if obj_id not in labels:
        raise ValueError(f"The read model has no {object_kind_nouns(kind)[0]} {obj_id}; read the open model again.")
    label = labels[obj_id]
    if rr.program == "ETABS":
        if label.unique_name is None:
            raise ValueError(f"The read states no ETABS unique name for {rr.describe_object(kind, obj_id)}; read the "
                             "open model again (import_open_model).")
        return label.unique_name
    return label.label


def _objects(objects: Any) -> List[Tuple[str, str]]:
    if not isinstance(objects, (list, tuple)) or not objects:
        raise ValueError("objects must be a non-empty list of {kind, id}.")
    pairs: List[Tuple[str, str]] = []
    for obj in objects:
        if not isinstance(obj, dict) or set(obj) != {"kind", "id"}:
            raise ValueError(f"Each object is {{kind, id}} (e.g. a finding's raw_objects), not {obj!r}.")
        pairs.append((str(obj["kind"]), str(obj["id"])))
    return pairs


def _summary(rr: Any, pid: int, by_kind: Dict[str, List[str]], other: Sequence[Tuple[str, str]]) -> str:
    parts = [name_list_text(program_names(rr, kind, ids), object_kind_nouns(kind)) for kind, ids in by_kind.items()]
    text = f"Selected in {rr.program} (process {pid}): {'; '.join(parts)}."
    if other:
        text += " Not objects that can be selected: " + "; ".join(rr.describe_object(k, i) for k, i in other) + "."
    return text


def select_objects(project: Any, objects: List[Dict[str, Any]], process_id: Optional[int] = None) -> ToolResult:
    """
    Clear the selection of the program that holds the read model and select the given objects there (joints, frames,
    and areas; objects of other kinds are listed as not selectable). Changes only the selection.

    Parameters
    ----------
    objects : list of dict
        ``{kind, id}`` per object, with the IDs of the read model, as a finding's ``raw_objects`` give them (e.g.
        ``{"kind": "frame", "id": "B12"}``).
    process_id : int, optional
        Process ID of SAP2000.exe or ETABS.exe, when several instances run.
    """
    tool = "select_objects"
    try:
        rr = _read_report(tool, project)
        pairs = _objects(objects)
        by_kind: Dict[str, List[str]] = {}
        names: Dict[str, List[str]] = {}
        for kind, oid in pairs:
            if kind in SELECTABLE_KINDS:
                by_kind.setdefault(kind, []).append(oid)
                names.setdefault(kind, []).append(program_object_name(rr, kind, oid))
        other = [(k, i) for k, i in pairs if k not in SELECTABLE_KINDS]
        if not by_kind:
            raise ValueError(f"None of the objects is of a kind that can be selected ({', '.join(SELECTABLE_KINDS)}); "
                             f"nothing was selected ({'; '.join(rr.describe_object(k, i) for k, i in other)}).")
        session, pid = attach(rr.program, process_id)
        try:
            _same_model(session, rr)
            selected = select_program_objects(session.sap_model, names, rr.program)
        finally:
            session.close()
    except _ERRORS as exc:  # returned with its reason; nothing but the selection was changed
        kind = "selection_refused" if isinstance(exc, (ValueError, EditRefused)) else "csi_attach_or_read_failure"
        return ToolResult.failure(tool, AgentError(error_type=kind, message=str(exc)))
    return ToolResult.success(tool, data={
        "program": rr.program, "process_id": pid, "selected": selected,
        "not_selectable": [{"kind": k, "id": i, "object": rr.describe_object(k, i)} for k, i in other],
        "summary": _summary(rr, pid, by_kind, other)})
