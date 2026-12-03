"""
The edits part of the model check report (``MODEL_EDITS_PLAN.md`` §7, E4): the edit log of the model, each entry with
its change list rows, status, copy folder, and undo state. ``report.py`` renders it in Markdown and HTML.

Rows are built directly from structured data (:class:`struct_core.EditLog`); nothing parses text back into data.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Sequence

from struct_core import EditLog, EditLogEntry

from ..edits.log import log_path
from ..edits.summary import _value, target_label


def _undo_state(entry: EditLogEntry) -> str:
    cl = entry.change_list
    if cl.purpose == "undo":
        return f"Undoes {cl.undo_of}"
    if entry.undone_by is not None:
        return f"Undone by {entry.undone_by}"
    if entry.status == "applied":
        return "Active (not undone)"
    return "Not applied"


def _entry_view(index: int, entry: EditLogEntry, format_defaults: Callable[[Sequence[Any]], List[Dict[str, str]]]) -> Dict[str, Any]:
    cl = entry.change_list
    status = entry.status.replace("_", " ")
    purpose = "edit" if cl.purpose == "edit" else f"undo of {cl.undo_of}"
    copy_text = (f"{entry.copy_made.folder} ({len(entry.copy_made.files)} files)"
                 if entry.copy_made is not None else "None")
    before = "locked" if entry.locked_before else "unlocked"
    lock_text = before if entry.locked_after is None else f"{before} -> {'locked' if entry.locked_after else 'unlocked'}"
    if cl.side_effects.unlock:
        lock_text += f" ({len(cl.side_effects.results_deleted)} cases' results deleted)"
    meta = [
        ("Purpose", purpose),
        ("Status", status),
        ("Undo State", _undo_state(entry)),
        ("Confirmed", f"{entry.confirmed_by} at {entry.confirmed_time}"),
        ("Finished", entry.finished_time if entry.finished_time else "Not finished"),
        ("Units", cl.units),
    ]
    if cl.source:
        meta.append(("Source", cl.source))
    meta.extend([("Copy Folder", copy_text), ("Lock", lock_text)])
    outcomes = {o.index: o for o in entry.rows}
    rows = []
    for r_idx, row in enumerate(cl.rows):
        unit = f" {row.unit}" if row.unit else ""
        if r_idx in outcomes:
            o = outcomes[r_idx]
            row_status = o.status.replace("_", " ") + (f" ({o.message})" if o.message else "")
        else:
            row_status = "not recorded"
        rows.append({
            "index": r_idx + 1,
            "object": target_label(row.target),
            "field": row.field,
            "old_value": f"{_value(row.old_value)}{unit}",
            "new_value": f"{_value(row.new_value)}{unit}",
            "status": row_status,
        })
    return {
        "id": cl.id,
        "heading": f"{index}. {cl.id} ({purpose}) - {status}",
        "metadata": meta,
        "rows": rows,
        "messages": list(entry.messages),
        "defaults_applied": format_defaults(cl.defaults_applied),
    }


def edits_view(log: EditLog, format_defaults: Callable[[Sequence[Any]], List[Dict[str, str]]]) -> Dict[str, Any]:
    """Structured view of ``log`` for Markdown and HTML rendering."""
    counts = {
        "total": len(log.entries),
        "edits": sum(1 for e in log.entries if e.change_list.purpose == "edit"),
        "undos": sum(1 for e in log.entries if e.change_list.purpose == "undo"),
        "applied": sum(1 for e in log.entries if e.status == "applied"),
        "undone": sum(1 for e in log.entries if e.undone_by is not None),
        "rolled_back": sum(1 for e in log.entries if e.status == "rolled_back"),
        "failed": sum(1 for e in log.entries if e.status == "failed"),
    }
    metadata = [
        ("Model File", log.model_file),
        ("Log File", str(log_path(Path(log.model_file)))),
        ("Entries", f"{counts['total']} ({counts['edits']} edit{'s' if counts['edits'] != 1 else ''}, "
                    f"{counts['undos']} undo{'s' if counts['undos'] != 1 else ''})"),
    ]
    entries = [_entry_view(i, entry, format_defaults) for i, entry in enumerate(log.entries, start=1)]
    return {"metadata": metadata, "counts": counts, "entries": entries}
