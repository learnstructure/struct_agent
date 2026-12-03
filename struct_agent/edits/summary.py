"""
Plain-text forms of change lists and log entries, for the host (the GUI dialog, the command-line prompt) and for the
language model's report. Built from the structured data; nothing reads these texts back.
"""

from __future__ import annotations

from typing import List

from struct_core import ChangeList, EditLogEntry, EditTarget


def _value(value: object) -> str:
    return repr(value) if isinstance(value, float) else str(value)


def target_label(target: EditTarget) -> str:
    """Program object label for display: SAP2000 name, or ETABS label, story, and unique name."""
    where = target.name if target.label is None else f"{target.label} at {target.story} (unique name {target.name})"
    return f"{target.kind.replace('_', ' ')} {where}"


def change_list_lines(cl: ChangeList) -> List[str]:
    """The change list as the engineer reads it: the rows (object, old value, new value), then the side effects."""
    head = "Undo" if cl.purpose == "undo" else "Edit"
    lines = [f"{head} {cl.id} of {cl.program} model {cl.model_file} (values in {cl.units}):"]
    for row in cl.rows:
        unit = f" {row.unit}" if row.unit else ""
        lines.append(f"- {target_label(row.target)}: {row.field}: {_value(row.old_value)}{unit} -> "
                     f"{_value(row.new_value)}{unit}")
    fx = cl.side_effects
    if fx.save_and_copy:
        lines.append(f"- First the model is saved to its own file (as Ctrl+S does) and its {len(fx.copy_files)} files "
                     f"({fx.copy_bytes} bytes) are copied to {fx.copy_folder}.")
    if fx.unlock:
        lines.append(f"- The model is locked: it is unlocked first, and the program deletes the results of all "
                     f"{len(fx.results_deleted)} cases that have results ({', '.join(fx.results_deleted)}).")
    lines += [f"- {note}" for note in cl.notes]
    lines += [f"- Default applied: {d.name} = {d.value} ({d.source})" for d in cl.defaults_applied]
    return lines


def entry_lines(entry: EditLogEntry) -> List[str]:
    """What happened when a confirmed change list was applied."""
    cl = entry.change_list
    lines = [f"Change list {cl.id} ({cl.purpose}), confirmed through the {entry.confirmed_by}: {entry.status}."]
    if entry.copy_made is not None:
        lines.append(f"- Copy: {len(entry.copy_made.files)} files in {entry.copy_made.folder}.")
    for outcome in entry.rows:
        row = cl.rows[outcome.index]
        tail = f" ({outcome.message})" if outcome.message else ""
        lines.append(f"- Row {outcome.index} {row.target.name} {row.field}: {outcome.status}{tail}")
    lines += [f"- {m}" for m in entry.messages]
    if entry.locked_after is not None:
        lines.append(f"- The model is {'locked' if entry.locked_after else 'unlocked'}; it is not saved after the edit "
                     "(save it in the program).")
    return lines
