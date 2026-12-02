"""
Apply a confirmed change list to the open model (``MODEL_EDITS_PLAN.md`` §4.2 to §4.5). Called only by
``EditSession.apply`` for a list a person confirmed.

Order: attach to the list's process; in the list's units, check the model file and lock, and that every object still
holds the list's old state (and, for a fix, that V_t and V are unchanged); log the entry; save and copy; unlock;
apply each row and read it back exactly; on a failed row restore the rows already applied; log the outcome. Saving
after the edit stays the engineer's action.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Tuple

from struct_core import ChangeList, ChangeRow, EditCopy, EditLog, EditLogEntry, RowOutcome
from struct_link.backends.csi.com import CSI_CALL_ERRORS, CsiApiError
from struct_link.backends.csi.edits import (
    case_status,
    copy_model_files,
    model_identity,
    present_units,
    save_preconditions,
    save_to_own_name,
    unlock,
)

from .attach import EditRefused
from .kinds import deletion_users, read_state, write_state
from .log import load_log, same_file, write_log
from .proposals import check_fix_basis, now_iso


def check_model(m: Any, cl: ChangeList) -> Path:
    """The model file, after checking that the open model is the list's (file and lock state), that every object
    holds the list's old state (MODEL_EDITS_PLAN.md §2 Rule 2), and that nothing names an item a row deletes
    (§4.5)."""
    ident = model_identity(m)
    if not same_file(ident.model_file, cl.model_file):
        raise EditRefused(f"The open model is {ident.model_file}, not {cl.model_file} of change list {cl.id}.")
    if ident.locked != cl.model_locked:
        raise EditRefused(f"The model is {'locked' if ident.locked else 'unlocked'} now, not as when change list "
                          f"{cl.id} was made; propose the edit again.")
    for row in cl.rows:
        now = read_state(m, row.edit_kind, row.target)
        if now != row.old_state:
            raise EditRefused(f"{row.target.kind.replace('_', ' ')} '{row.target.name}' changed after change list "
                              f"{cl.id} was made (now {now}, in the list {row.old_state}); propose the edit again.")
        users = deletion_users(m, cl.program, row.edit_kind, row.target, row.new_state)
        if users:
            raise EditRefused(f"{row.target.kind.replace('_', ' ')} '{row.target.name}' is not deleted: "
                              f"{'; '.join(users)} name it now.")
        if row.fix is not None:
            check_fix_basis(m, row.fix, ident.locked)
    return ident.model_file


def make_copy(m: Any, cl: ChangeList, model_file: Path) -> EditCopy:
    """Save the model to its own name and copy its files (MODEL_EDITS_PLAN.md §4.2). The file name, folder, and lock
    must be the same after the save."""
    if not same_file(save_preconditions(m), model_file):
        raise EditRefused(f"The program names another model file than {model_file}.")
    before = model_identity(m)
    save_to_own_name(m)
    after = model_identity(m)
    if (after.name, after.folder, after.locked) != (before.name, before.folder, before.locked):
        raise CsiApiError(f"File.Save() changed the open model's name, folder, or lock: {before} -> {after}.")
    folder = Path(str(cl.side_effects.copy_folder))
    return EditCopy(folder=str(folder), files=copy_model_files(model_file, folder))


def _apply_row(m: Any, program: str, row: ChangeRow, index: int) -> RowOutcome:
    write_state(m, program, row.edit_kind, row.target, row.new_state)
    back = read_state(m, row.edit_kind, row.target)
    if back != row.new_state:
        return RowOutcome(index=index, status="failed", read_back=back,
                          message=f"read back {back}, which is not the state written {row.new_state}")
    return RowOutcome(index=index, status="applied", read_back=back)


def _restore(m: Any, program: str, row: ChangeRow, outcome: RowOutcome) -> RowOutcome:
    """Write the row's old state back and check it (MODEL_EDITS_PLAN.md §9 Q8)."""
    try:
        write_state(m, program, row.edit_kind, row.target, row.old_state)
        back = read_state(m, row.edit_kind, row.target)
    except CSI_CALL_ERRORS as exc:  # a return code, or a COM error (the program busy or showing a dialog)
        return outcome.model_copy(update={"status": "failed", "message": f"{outcome.message}; restore failed: {exc}"})
    if back != row.old_state:
        return outcome.model_copy(update={"status": "failed", "read_back": back,
                                          "message": f"{outcome.message}; restore read back {back}"})
    return outcome.model_copy(update={"status": "restored", "read_back": back})


def apply_rows(m: Any, cl: ChangeList) -> List[RowOutcome]:
    """Apply every row in order; when one fails, restore it and the rows before it, so that the list is applied
    completely or not at all."""
    outcomes: List[RowOutcome] = []
    for index, row in enumerate(cl.rows):
        try:
            outcome = _apply_row(m, cl.program, row, index)
        except CSI_CALL_ERRORS as exc:  # in the write or the read-back; the row may be half applied
            outcome = RowOutcome(index=index, status="failed", message=str(exc))
        outcomes.append(outcome)
        if outcome.status == "failed":
            for k in range(len(outcomes) - 1, -1, -1):
                outcomes[k] = _restore(m, cl.program, cl.rows[k], outcomes[k].model_copy(
                    update={"message": outcomes[k].message or f"row {index} failed"}))
            outcomes += [RowOutcome(index=k, status="not_applied") for k in range(index + 1, len(cl.rows))]
            break
    return outcomes


def _finish(m: Any, log: EditLog, entry: EditLogEntry, cl: ChangeList) -> None:
    entry.locked_after = bool(model_identity(m).locked)
    entry.case_status_after = case_status(m)
    statuses = {o.status for o in entry.rows}
    entry.status = "applied" if statuses == {"applied"} else (
        "rolled_back" if statuses <= {"restored", "not_applied"} else "failed")
    entry.finished_time = now_iso()
    if cl.purpose == "undo" and entry.status == "applied":
        for other in log.entries:
            if other.change_list.id == cl.undo_of:
                other.undone_by = cl.id


def _log_and_apply(m: Any, cl: ChangeList, confirmed_by: str, confirmed_time: str,
                   started: List[Tuple[EditLog, EditLogEntry]]) -> EditLogEntry:
    """Check, log, copy, unlock, and apply ``cl`` in the present units of the list; ``started`` receives the log and
    its entry once the entry is written."""
    model_file = check_model(m, cl)
    if cl.side_effects.save_and_copy:
        try:  # refused before anything is logged or saved (MODEL_EDITS_PLAN.md §4.2 preconditions)
            save_preconditions(m)
        except CsiApiError as exc:
            raise EditRefused(str(exc)) from exc
    log = load_log(model_file)
    entry = EditLogEntry(change_list=cl, confirmed_by=confirmed_by, confirmed_time=confirmed_time,
                         status="in_progress", locked_before=cl.model_locked, case_status_before=case_status(m))
    log.entries.append(entry)
    entry = log.entries[-1]
    write_log(log)
    started.append((log, entry))
    try:
        if cl.side_effects.save_and_copy:
            entry.copy_made = make_copy(m, cl, model_file)
            write_log(log)
        if cl.side_effects.unlock:
            unlock(m)
            entry.messages.append(f"Unlocked: the results of {len(cl.side_effects.results_deleted)} cases were "
                                  "deleted by the program.")
        entry.rows = apply_rows(m, cl)
        _finish(m, log, entry, cl)
    except (*CSI_CALL_ERRORS, EditRefused, OSError) as exc:
        entry.status = "failed"
        entry.finished_time = now_iso()
        entry.messages.append(f"Stopped: {exc}")
    finally:
        write_log(log)
    return entry


def apply_change_list(session: Any, cl: ChangeList, confirmed_by: str, confirmed_time: str) -> EditLogEntry:
    """Apply ``cl`` through ``session`` (attached to ``cl.process_id`` by the caller), with the save and copy that
    the list states. Returns the logged entry; a refusal before anything changed raises :class:`EditRefused`, and a
    program error before the entry is logged propagates (nothing was changed)."""
    m = session.sap_model
    started: List[Tuple[EditLog, EditLogEntry]] = []
    try:
        with present_units(m, cl.units):
            return _log_and_apply(m, cl, confirmed_by, confirmed_time, started)
    except CSI_CALL_ERRORS as exc:  # only the restore of the engineer's units raises here once the entry is logged
        if not started:
            raise
        log, entry = started[0]
        entry.messages.append(f"The program's present units were not set back to the engineer's units: {exc}")
        write_log(log)
        return entry
