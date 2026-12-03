"""
Change lists (``MODEL_EDITS_PLAN.md`` §4.1): from the structured fix of a finding (E1: the RC02 scale factor) and from
the edit log (undo). They only read the program; nothing is changed until a person confirms (``session.py``).
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any, Dict, List, Optional

from struct_core import (
    ChangeList,
    ChangeRow,
    EditLog,
    EditLogEntry,
    EditSideEffects,
    EditTarget,
    ModelCheckFinding,
    SuggestedFix,
    parse_units,
)
from struct_link.backends.csi.edits import base_shear, case_status, cases_with_results

from ..defaults import SCALE_FACTOR_SIGNIFICANT_FIGURES
from ..model_check.results_common import fmt
from .attach import EditRefused
from .kinds import deletion_users, read_state


def round_up(value: float, figures: int) -> float:
    """``value`` (positive) rounded up to ``figures`` significant figures, exactly in decimal."""
    if value <= 0.0 or figures < 1:
        raise ValueError(f"round_up needs a positive value and at least one figure, got {value!r}, {figures!r}.")
    d = Decimal(value)
    step = Decimal(1).scaleb(d.adjusted() - (figures - 1))
    return float(d.quantize(step, rounding=ROUND_CEILING))


def now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def _side_effects(m: Any, locked: bool) -> EditSideEffects:
    """The lock side effect; the save and copy are set when the list is registered (``EditSession.register``)."""
    return EditSideEffects(save_and_copy=False, unlock=locked,
                           results_deleted=cases_with_results(case_status(m)) if locked else [])


def check_fix_basis(m: Any, fix: SuggestedFix, locked: bool) -> None:
    """The results the fix comes from are still the program's: the model is locked, and V_t and V read through the
    API now equal the finding's numbers (a change of the case on a locked model deletes its results, §8 P3a)."""
    if not locked:
        raise EditRefused("The model is unlocked, so it has no results: run the analysis, read the results again "
                          "(import_open_results), and check them (check_results).")
    status = case_status(m)
    for name in (fix.case, fix.reference_case):
        state = status[name] if name in status else "not in the model"
        if state != "finished":
            raise EditRefused(f"Case '{name}' has no finished results now ({state}); read the results again.")
    now = {"V_t": base_shear(m, fix.case, fix.axis), "V": base_shear(m, fix.reference_case, fix.axis)}
    then = {"V_t": fix.v_t, "V": fix.v}
    if now != then:
        raise EditRefused(f"The results changed since they were read (V_t, V now {fmt(now['V_t'])}, {fmt(now['V'])}; "
                          f"in the finding {fmt(fix.v_t)}, {fmt(fix.v)}); read the results again.")


def _rsa_row(m: Any, fix: SuggestedFix, figures: int) -> ChangeRow:
    target = EditTarget(kind="analysis_case", name=fix.case)
    state = read_state(m, "rsa_scale_factor", target)
    loads = state["loads"]
    if len(loads) != 1:
        raise EditRefused(f"Response spectrum case '{fix.case}' has {len(loads)} loads now; RC02 and its fix apply "
                          "to a case with one load.")
    load = loads[0]
    if load["direction"].upper() != fix.direction.upper() or load["function"] != fix.function:
        raise EditRefused(f"The load of case '{fix.case}' is now {load['direction']} with function "
                          f"'{load['function']}', not {fix.direction} with '{fix.function}' as in the finding.")
    old_sf = float(load["scale_factor"])
    new_sf = round_up(old_sf * fix.factor, figures)
    new_state = copy.deepcopy(state)
    new_state["loads"][0]["scale_factor"] = new_sf
    return ChangeRow(
        edit_kind="rsa_scale_factor", target=target,
        field=f"scale factor of load {load['direction']} (function '{fix.function}')", old_value=old_sf,
        new_value=new_sf, unit=f"{parse_units(fix.units).length}/s²", old_state=state, new_state=new_state, fix=fix,
    )


def _rsa_notes(row: ChangeRow, fix: SuggestedFix, figures: int) -> List[str]:
    force = parse_units(fix.units).force
    exact = float(row.old_value) * fix.factor
    return [
        f"ASCE 7-22 §12.9.1.4.1: V_t = {fmt(fix.v_t)} {force} (case '{fix.case}') is below V = {fmt(fix.v)} {force} "
        f"(case '{fix.reference_case}') along {fix.axis}, so the forces of '{fix.case}' are multiplied by "
        f"V/V_t = {fmt(fix.factor)}. V_t and V were read again through the program and equal the finding's numbers.",
        f"New scale factor {fmt(float(row.old_value))} x {fmt(fix.factor)} = {exact!r}, rounded up to {figures} "
        f"significant figures: {row.new_value!r} {row.unit}.",
        f"The program's displayed drifts of case '{fix.case}' will include the new scale factor. RC03 is not "
        "affected: it divides out the case's scale factor (k = g I_e / (R SF)) and applies §12.9.1.4.2 itself.",
        "The assistant never runs the analysis: after the edit, run it in the program, then read and check the "
        "results again (import_open_results, check_results).",
    ]


def rsa_fix_change_list(m: Any, finding: ModelCheckFinding, *, program: str, version: Optional[str],
                        process_id: int, model_file: str, locked: bool) -> ChangeList:
    """The change list of an RC02 finding's fix: the case's scale factor times V/V_t, rounded up to the approved
    number of significant figures (MODEL_EDITS_PLAN.md §9 Q5). ``m`` has the present units of the fix."""
    fix = finding.fix
    if fix is None or fix.fix_kind != "rsa_scale_factor":
        raise EditRefused(f"Finding {finding.check_id} states no scale factor fix.")
    check_fix_basis(m, fix, locked)
    figures = int(SCALE_FACTOR_SIGNIFICANT_FIGURES.value)
    row = _rsa_row(m, fix, figures)
    return ChangeList(
        id=f"CL-{uuid.uuid4().hex[:8]}", purpose="edit", created_time=now_iso(), program=program, version=version,
        process_id=process_id, model_file=model_file, units=fix.units, model_locked=locked, rows=[row],
        side_effects=_side_effects(m, locked), source=f"{finding.check_id} finding: {finding.message}",
        notes=_rsa_notes(row, fix, figures),
        defaults_applied=[SCALE_FACTOR_SIGNIFICANT_FIGURES.record(applies_to=fix.case)],
    )


def latest_undoable(log: EditLog) -> EditLogEntry:
    """The latest applied edit (not an undo) that is not undone."""
    for entry in reversed(log.entries):
        if entry.change_list.purpose == "edit" and entry.status == "applied" and entry.undone_by is None:
            return entry
    raise EditRefused(f"The edit log of {log.model_file} has no applied edit to undo.")


# Limits of the undo of each kind that has one (MODEL_EDITS_PLAN.md §4.5), stated in the undo's change list
UNDO_LIMITS = {
    "load_pattern": "An added load pattern (and the linear static case added with it) is undone by deleting it "
                    "(LoadCases.Delete, LoadPatterns.Delete). Nothing names it now: case loads, auto-load "
                    "definitions, every available database display table with a load-pattern field, mass sources, "
                    "and, for the case, combinations were read.",
    "combination": "An added combination is undone by deleting it (RespCombo.Delete). Nothing names it now: the other "
                   "combinations and the design combinations were read.",
    "frame_distributed_loads": "Replaced distributed loads are undone by setting the logged loads of the pattern "
                               "again: the values are exact, but the program's internal load GUIDs change.",
}


def _limit(row: ChangeRow) -> Optional[str]:
    """The key of :data:`UNDO_LIMITS` of an undo row, or None: a combination row has one only when it deletes."""
    if row.edit_kind == "combination":
        return "combination" if row.new_state["combination"] is None else None
    return row.edit_kind if row.edit_kind in UNDO_LIMITS else None


def undo_change_list(m: Any, log: EditLog, *, program: str, version: Optional[str], process_id: int,
                     locked: bool) -> ChangeList:
    """The change list that restores the latest applied edit. Each object must still hold the value read back after
    the edit; otherwise it was changed since (by the engineer or a plugin) and nothing is proposed. An added pattern,
    case, or combination is deleted only while nothing else names it. ``m`` has the present units of the edit."""
    entry = latest_undoable(log)
    edit = entry.change_list
    rows: List[ChangeRow] = []
    for outcome in reversed(entry.rows):
        row = edit.rows[outcome.index]
        now: Dict[str, Any] = read_state(m, row.edit_kind, row.target)
        if now != outcome.read_back:
            raise EditRefused(f"{row.target.kind.replace('_', ' ')} '{row.target.name}' changed after edit {edit.id}: "
                              f"its {row.field} state is now {now}, after the edit it was {outcome.read_back}. The "
                              "undo would overwrite that change, so it is not proposed.")
        users = deletion_users(m, program, row.edit_kind, row.target, row.old_state)
        if users:
            raise EditRefused(f"The undo of edit {edit.id} would delete {row.target.kind.replace('_', ' ')} "
                              f"'{row.target.name}', but {'; '.join(users)} name it now. Remove those first, or keep "
                              "the item; the undo is not proposed.")
        rows.append(row.model_copy(update={"old_value": row.new_value, "new_value": row.old_value,
                                           "old_state": now, "new_state": row.old_state, "fix": None}))
    return ChangeList(
        id=f"CL-{uuid.uuid4().hex[:8]}", purpose="undo", undo_of=edit.id, created_time=now_iso(), program=program,
        version=version, process_id=process_id, model_file=log.model_file, units=edit.units, model_locked=locked,
        rows=rows, side_effects=_side_effects(m, locked),
        source=f"undo of change list {edit.id} (applied {entry.finished_time})",
        notes=[f"Restores the values of change list {edit.id} as they were before it; each object was checked to "
               "hold the value read back after that edit."]
        + [UNDO_LIMITS[k] for k in dict.fromkeys(_limit(r) for r in rows) if k is not None],
    )
