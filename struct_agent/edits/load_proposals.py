"""
Change lists of load edits (``MODEL_EDITS_PLAN.md`` §5, E3): a load pattern added (with or without its linear static
case), the distributed loads of one pattern on selected frames, and the loads of a linear static case. They only read
the program; nothing changes until a person confirms (``session.py``).

Values are in the units of the read model (the list's units); line loads given in other units use ``force_unit`` and
``length_unit``, and a line load outside its realistic range is refused as a unit slip (``tools/units_input.py``,
``line_load``).
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

from struct_core import ChangeList, ChangeRow, EditTarget, conversion_factor, parse_units
from struct_link.backends.csi.com import CsiApiError
from struct_link.backends.csi.edits import (
    DISTRIBUTED_DIRECTIONS,
    DISTRIBUTED_TYPES,
    GLOBAL_CSYS,
    LOCAL_CSYS,
    NEW_LOAD_DIRECTIONS,
    PATTERN_TYPE_LABELS,
    case_names,
    combination_names,
    pattern_names,
)

from ..model_check.results_common import fmt
from ..tools.units_input import check_realistic
from .attach import EditRefused
from .frame_proposals import _number, expand_selection
from .kinds import read_state
from .proposals import _side_effects, now_iso

_PATTERN_KEYS = {"name", "pattern_type", "self_weight_multiplier", "add_load_case"}
_FRAME_LOAD_KEYS = {"selection", "pattern", "direction", "value", "values", "relative_distances", "force_unit",
                    "length_unit"}
_CASE_LOAD_KEYS = {"case", "loads"}
AFTER_EDIT = ("The assistant never runs the analysis or the design: after the edit, run them in the program, then read "
              "the model again.")


def _keys(given: Any, allowed: set, what: str) -> Dict[str, Any]:
    if not isinstance(given, dict):
        raise EditRefused(f"{what} must be an object with {sorted(allowed)}.")
    unknown = sorted(set(given) - allowed)
    if unknown:
        raise EditRefused(f"Unknown {what} keys {unknown}; the keys are {sorted(allowed)}.")
    return given


def _taken(name: str, names: List[str]) -> Optional[str]:
    """The existing name equal to ``name`` without regard to case (SAP2000 treats such names as equal), or None."""
    return next((n for n in names if n.casefold() == name.casefold()), None)


def _list(m: Any, rr: Any, rows: List[ChangeRow], source: str, notes: List[str], *, version: Optional[str],
          process_id: int, model_file: str, locked: bool) -> ChangeList:
    return ChangeList(
        id=f"CL-{uuid.uuid4().hex[:8]}", purpose="edit", created_time=now_iso(), program=rr.program, version=version,
        process_id=process_id, model_file=model_file, units=rr.units, model_locked=locked, rows=rows,
        side_effects=_side_effects(m, locked), source=source, notes=notes + [AFTER_EDIT],
    )


# ── load pattern ─────────────────────────────────────────────────────────────────────────────────────────────────

def _pattern_text(state: Dict[str, Any], with_case: bool) -> str:
    """The pattern of ``state``, and its linear static case when the edit adds it."""
    pattern, case = state["pattern"], state["linear_static_case"]
    if pattern is None:
        return "none"
    text = (f"type {PATTERN_TYPE_LABELS[pattern['pattern_type']]}, self weight multiplier "
            f"{fmt(pattern['self_weight_multiplier'])}")
    return text + (f"; linear static case with loads {_loads_text(case['loads'])}" if with_case else "")


def pattern_row(m: Any, request: Dict[str, Any]) -> Tuple[ChangeRow, List[str]]:
    """The row that adds a load pattern (``LoadPatterns.Add``), and its notes. Every key is required: name,
    pattern_type (a label of the closed map), self_weight_multiplier (>= 0), add_load_case."""
    req = _keys(request, _PATTERN_KEYS, "add_pattern")
    missing = sorted(_PATTERN_KEYS - set(req))
    if missing:
        raise EditRefused(f"add_pattern needs {missing}.")
    name, label, sw, add_case = req["name"], req["pattern_type"], req["self_weight_multiplier"], req["add_load_case"]
    codes = {v: k for k, v in PATTERN_TYPE_LABELS.items()}
    if not isinstance(name, str) or not name.strip():
        raise EditRefused("add_pattern 'name' must be a name.")
    if label not in codes:
        raise EditRefused(f"Load pattern type {label!r} is not one of {sorted(codes)}.")
    if not _number(sw) or sw < 0.0:
        raise EditRefused(f"self_weight_multiplier must be a finite number of zero or more; got {sw!r}.")
    if not isinstance(add_case, bool):
        raise EditRefused("add_load_case must be true or false.")
    clash = _taken(name, pattern_names(m))
    if clash is not None:
        raise EditRefused(f"The model has the load pattern {clash!r} already; a new pattern needs a new name.")
    if add_case:
        clash = _taken(name, case_names(m) + combination_names(m))
        if clash is not None:
            raise EditRefused(f"The model has a case or combination {clash!r}, so the linear static case of the new "
                              "pattern cannot take its name. Choose another name, or add the pattern without a case.")
    target = EditTarget(kind="load_pattern", name=name)
    old = read_state(m, "load_pattern", target)
    case = ({"case_type": "LinearStatic", "loads": [{"load_type": "Load", "name": name, "scale_factor": 1.0}]}
            if add_case else old["linear_static_case"])
    new = {"pattern": {"pattern_type": codes[label], "self_weight_multiplier": float(sw)}, "linear_static_case": case}
    row = ChangeRow(edit_kind="load_pattern", target=target, field="load pattern",
                    old_value=_pattern_text(old, False), new_value=_pattern_text(new, add_case), old_state=old,
                    new_state=new)
    notes = [f"LoadPatterns.Add({name!r}, {label}, self weight multiplier {fmt(float(sw))}, AddLoadCase "
             f"{add_case})" + (": the program also adds the linear static case of the same name with the load of the "
                               "pattern times 1." if add_case else "."),
             "An undo deletes the pattern" + (" and its case" if add_case else "") + ", and only while nothing else "
             "names it (case loads, auto-load definitions, all available load/definition tables, mass sources"
             + (", combinations" if add_case else "") + ")."]
    return row, notes


# ── frame distributed loads ──────────────────────────────────────────────────────────────────────────────────────

def _distributed_text(loads: List[Dict[str, Any]]) -> str:
    if not loads:
        return "none"
    return "; ".join(f"{DISTRIBUTED_TYPES[x['load_type']]} {DISTRIBUTED_DIRECTIONS[x['direction']]} "
                     + (f"{fmt(x['val1'])}" if x["val1"] == x["val2"] else f"{fmt(x['val1'])} to {fmt(x['val2'])}")
                     + f" from {fmt(x['rd1'])} to {fmt(x['rd2'])} of the length" for x in loads)


def new_distributed_load(request: Dict[str, Any], units: str, program: str) -> Dict[str, Any]:
    """The new force load of ``request`` in ``units`` (the list's units): direction (:data:`NEW_LOAD_DIRECTIONS`),
    and either value (uniform over the whole length) or values with relative_distances (one linear segment)."""
    if "direction" not in request or request["direction"] not in NEW_LOAD_DIRECTIONS:
        raise EditRefused(f"frame_loads needs 'direction', one of {list(NEW_LOAD_DIRECTIONS)}. Z and projected Z are "
                          "left out: ETABS stores them as gravity loads of the opposite sign.")
    direction = request["direction"]
    if ("value" in request) == ("values" in request):
        raise EditRefused("frame_loads needs exactly one of 'value' (uniform over the whole length) or 'values' "
                          "with 'relative_distances'.")
    if "value" in request:
        if "relative_distances" in request:
            raise EditRefused("'relative_distances' goes with 'values', not with 'value'.")
        values, rds = [request["value"]] * 2, [0.0, 1.0]
    else:
        if "relative_distances" not in request:
            raise EditRefused("'values' needs 'relative_distances', the start and end of the load (0 to 1).")
        values, rds = request["values"], request["relative_distances"]
        if not isinstance(values, list) or len(values) != 2 or not isinstance(rds, list) or len(rds) != 2:
            raise EditRefused("'values' and 'relative_distances' must each be a list of two numbers.")
        if not all(_number(r) for r in rds) or not 0.0 <= rds[0] < rds[1] <= 1.0:
            raise EditRefused(f"relative_distances must satisfy 0 <= start < end <= 1; got {rds!r}.")
    if not all(_number(v) for v in values) or values == [0, 0]:
        raise EditRefused(f"Load values must be finite numbers, not both zero; got {values!r}.")
    model = parse_units(units)
    overrides = {key[: -len("_unit")]: str(request[key]) for key in ("force_unit", "length_unit") if key in request}
    factor = conversion_factor(model.model_copy(update=overrides), model, "line_load")
    converted = [float(v) * factor for v in values]
    for v in converted:
        if v != 0.0:
            try:
                check_realistic("line_load", abs(v), units)
            except ValueError as exc:
                raise EditRefused(str(exc)) from exc
    code = next(k for k, name in DISTRIBUTED_DIRECTIONS.items() if name == direction)
    return {"load_type": 1, "csys": LOCAL_CSYS if code <= 3 else GLOBAL_CSYS[program], "direction": code,
            "rd1": float(rds[0]), "rd2": float(rds[1]), "val1": converted[0], "val2": converted[1]}


def frame_load_rows(m: Any, project: Any, rr: Any, request: Dict[str, Any]) -> Tuple[List[ChangeRow], List[str]]:
    """One row per selected frame whose distributed loads of the pattern change: the new load replaces them all."""
    req = _keys(request, _FRAME_LOAD_KEYS, "frame_loads")
    if "selection" not in req or "pattern" not in req:
        raise EditRefused("frame_loads needs 'selection' and 'pattern'.")
    pattern = req["pattern"]
    if pattern not in pattern_names(m):
        raise EditRefused(f"The model has no load pattern {pattern!r}; its patterns are {pattern_names(m)}.")
    load = new_distributed_load(req, rr.units, rr.program)
    targets, selection_note = expand_selection(m, project, rr, req["selection"])
    rows = []
    for t in targets:
        target = t.model_copy(update={"load_pattern": pattern})
        old = read_state(m, "frame_distributed_loads", target)
        new = {"loads": [load]}
        if old != new:
            rows.append(ChangeRow(
                edit_kind="frame_distributed_loads", target=target, field=f"distributed loads of pattern '{pattern}'",
                old_value=_distributed_text(old["loads"]), new_value=_distributed_text(new["loads"]),
                unit=_line_unit(rr.units), old_state=old, new_state=new))
    if not rows:
        raise EditRefused(f"All {len(targets)} selected frames hold this load of pattern {pattern!r} already.")
    notes = [selection_note,
             f"The new load replaces every distributed load of pattern {pattern!r} on each frame "
             "(SetLoadDistributed, Replace); the old loads are logged in full and an undo sets them again. Gravity "
             "acts along -Z; distances are relative to each frame's length."]
    return rows, notes


def _line_unit(units: str) -> str:
    u = parse_units(units)
    return f"{u.force}/{u.length}"


# ── static case loads ────────────────────────────────────────────────────────────────────────────────────────────

def _loads_text(loads: List[Dict[str, Any]]) -> str:
    return ", ".join(f"{x['load_type']} {x['name']} x {fmt(x['scale_factor'])}" for x in loads) or "none"


def case_load_row(m: Any, request: Dict[str, Any]) -> Tuple[ChangeRow, List[str]]:
    """The row that sets or adds pattern loads of a linear static case; its other loads are kept as read, and
    ``SetLoads`` is called with the complete list."""
    req = _keys(request, _CASE_LOAD_KEYS, "case_loads")
    if set(req) != _CASE_LOAD_KEYS or not isinstance(req["loads"], list) or not req["loads"]:
        raise EditRefused("case_loads needs 'case' and 'loads', a non-empty list of {pattern, scale_factor}.")
    case = req["case"]
    if case not in case_names(m):
        raise EditRefused(f"The model has no analysis case {case!r}.")
    target = EditTarget(kind="analysis_case", name=case)
    try:
        old = read_state(m, "static_case_loads", target)
    except CsiApiError as exc:  # not a linear static case
        raise EditRefused(str(exc)) from exc
    if not old["loads"]:
        raise EditRefused(f"Case {case!r} has no loads; a case without loads is not edited (its undo would need "
                          "SetLoads with no loads, which is not probed).")
    loads = [dict(x) for x in old["loads"]]
    patterns = pattern_names(m)
    for item in req["loads"]:
        if not isinstance(item, dict) or set(item) != {"pattern", "scale_factor"}:
            raise EditRefused(f"Each case load is {{pattern, scale_factor}}; got {item!r}.")
        if item["pattern"] not in patterns:
            raise EditRefused(f"The model has no load pattern {item['pattern']!r}.")
        if not _number(item["scale_factor"]) or item["scale_factor"] == 0:
            raise EditRefused(f"The scale factor of {item['pattern']!r} must be a finite number other than zero.")
        found = [x for x in loads if x["load_type"] == "Load" and x["name"] == item["pattern"]]
        if found:
            found[0]["scale_factor"] = float(item["scale_factor"])
        else:
            loads.append({"load_type": "Load", "name": item["pattern"], "scale_factor": float(item["scale_factor"])})
    new = {"loads": loads}
    if new == old:
        raise EditRefused(f"Case {case!r} holds these loads already; nothing to change.")
    row = ChangeRow(edit_kind="static_case_loads", target=target, field="loads", old_value=_loads_text(old["loads"]),
                    new_value=_loads_text(loads), old_state=old, new_state=new)
    return row, ["LoadCases.StaticLinear.SetLoads replaces every load of the case, so it is called with the complete "
                 "list: the loads not named keep their values. Load scale factors are unitless."]


def load_change_list(m: Any, project: Any, rr: Any, add_pattern: Optional[Dict[str, Any]],
                     frame_loads: Optional[Dict[str, Any]], case_loads: Optional[Dict[str, Any]], *,
                     version: Optional[str], process_id: int, model_file: str, locked: bool) -> ChangeList:
    """The change list of one load edit: exactly one of ``add_pattern``, ``frame_loads``, ``case_loads``. ``m`` has
    the present units of the read report (``rr.units``)."""
    given = [k for k, v in (("add_pattern", add_pattern), ("frame_loads", frame_loads), ("case_loads", case_loads))
             if v is not None]
    if len(given) != 1:
        raise EditRefused(f"Give exactly one of add_pattern, frame_loads, case_loads; got {given}.")
    if add_pattern is not None:
        row, notes = pattern_row(m, add_pattern)
        rows = [row]
    elif frame_loads is not None:
        rows, notes = frame_load_rows(m, project, rr, frame_loads)
    else:
        row, notes = case_load_row(m, case_loads)
        rows = [row]
    return _list(m, rr, rows, f"propose_load_edit: {given[0]}", notes, version=version, process_id=process_id,
                 model_file=model_file, locked=locked)

