"""
Read-only questions on the program's results (``RESULTS_QUESTIONS_PLAN.md`` §5, R4): ``describe_results`` topics
``case_status``, ``base_reactions``, ``modal``, ``story_drifts``, ``story_forces``, and ``design_summary``.

Every value comes from the :class:`struct_core.ResultsReadReport` that ``import_open_results`` stored on the project,
in the model's units; nothing is computed except counts, sums of the program's mass ratios, and the largest of the
program's values. Objects are named through ``ModelReadReport.format_object`` (program labels), and lists of names
are cut at ``OBJECT_LIST_LIMIT`` (``names.py``). What was not read is listed with its reason
(:meth:`struct_core.ResultsNotRead.reason`). Drifts, base reactions, periods, and design rows are reported whatever
code the model states (plan §7 Q4); only the checks are gated by code.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Sequence, Tuple

from struct_core import ModelReadReport, Project, ResultsReadReport, parse_units

from .codes import design_code_gate
from .names import kind_names_text, natural_key
from .results_common import story_label
from .results_design_check import _DESIGN_NOUNS, _QUANTITY_TEXT, _groups, _members, _what

VALID_RESULTS_TOPICS: Tuple[str, ...] = (
    "case_status",
    "base_reactions",
    "modal",
    "story_drifts",
    "story_forces",
    "design_summary",
)

_CASE_ITEMS = ("analysis_case", "combination")


def _num(value: float) -> float:
    """A program value for the answer: six significant digits (presentation only)."""
    return float(f"{value:.6g}")


def _header(project: Project, topic: str) -> Dict[str, Any]:
    rr: ResultsReadReport = project.results_read_report
    units = parse_units(rr.units)
    return {
        "topic": topic,
        "program": rr.program,
        "model_file": rr.model_file,
        "units": rr.units,
        "force_unit": str(units.force),
        "length_unit": str(units.length),
        "read_time": rr.read_time,
        "model_locked": rr.model_locked,
    }


def _not_read(rr: ResultsReadReport, items: Sequence[str]) -> List[Dict[str, str]]:
    return [{"item": e.item, "name": e.name, "reason": e.reason()} for e in rr.not_read if e.item in items]


def _frame(read_report: ModelReadReport, frame_id: str) -> str:
    return read_report.format_object("frame", frame_id)


# ── case status ────────────────────────────────────────────────────────────────────────────────────────────────────

def query_case_status(project: Project) -> Dict[str, Any]:
    """Run status of every analysis case, the combinations, and whether their results were read."""
    rr: ResultsReadReport = project.results_read_report
    not_read = {(e.item, e.name) for e in rr.not_read}
    counts: Dict[str, int] = {}
    cases = []
    for s in rr.case_status:
        counts[s.status] = counts[s.status] + 1 if s.status in counts else 1
        read = rr.model_locked and s.status == "finished" and ("analysis_case", s.name) not in not_read
        cases.append({"name": s.name, "case_type": s.case_type, "status": s.status, "results_read": read})
    combos = [{"name": c.name, "combo_type": c.combo_type, "members": list(c.members),
               "results_read": rr.model_locked and ("combination", c.name) not in not_read}
              for c in rr.combinations]
    return {
        **_header(project, "case_status"),
        "case_count": len(cases),
        "status_counts": counts,
        "cases": cases,
        "combination_count": len(combos),
        "combinations": combos,
        "read_messages": list(rr.messages),
        "not_read": _not_read(rr, ("analysis_case", "combination", "story_drifts", "story_forces", "max_avg_drifts",
                                   "concrete_design")),
    }


# ── base reactions ─────────────────────────────────────────────────────────────────────────────────────────────────

def query_base_reactions(project: Project) -> Dict[str, Any]:
    """The program's base reactions (``Results.BaseReact``) of every case and combination read, one row per step."""
    rr: ResultsReadReport = project.results_read_report
    units = parse_units(rr.units)
    rows = [{"name": b.name, "item": b.item, "step_type": b.step_type, "step_num": b.step_num,
             "FX": _num(b.fx), "FY": _num(b.fy), "FZ": _num(b.fz), "MX": _num(b.mx), "MY": _num(b.my),
             "MZ": _num(b.mz), "moment_point": [_num(c) for c in b.point]} for b in rr.base_reactions]
    return {
        **_header(project, "base_reactions"),
        "moment_unit": f"{units.force}-{units.length}",
        "axes": "program global axes; reactions on the structure at the supports",
        "row_count": len(rows),
        "rows": rows,
        "not_read": _not_read(rr, _CASE_ITEMS),
    }


# ── modal ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _modal_case_names(rr: ResultsReadReport) -> List[str]:
    return [s.name for s in rr.case_status if s.case_type == "Modal"]


def query_modal(project: Project) -> Dict[str, Any]:
    """Periods, frequencies, and participating mass ratios of every modal case read, with the running sums."""
    rr: ResultsReadReport = project.results_read_report
    inventory = project.read_report.inventory
    out = []
    for name, res in rr.modal.items():
        sums = [0.0, 0.0, 0.0]
        modes = []
        for m in res.modes:
            ratios = (m.mass_participation_x, m.mass_participation_y, m.mass_participation_z)
            sums = [s + r for s, r in zip(sums, ratios)]
            modes.append({"mode": m.mode_number, "period": _num(m.period), "frequency": _num(m.frequency),
                          "UX": _num(ratios[0]), "UY": _num(ratios[1]), "UZ": _num(ratios[2]),
                          "sum_UX": _num(sums[0]), "sum_UY": _num(sums[1]), "sum_UZ": _num(sums[2])})
        rs_cases = [c.name for c in inventory.analysis_cases if c.modal_case == name]
        out.append({"name": name, "mode_count": len(modes), "modes": modes,
                    "sum_UX": _num(sums[0]), "sum_UY": _num(sums[1]), "sum_UZ": _num(sums[2]),
                    "response_spectrum_cases": rs_cases})
    modal_names = set(_modal_case_names(rr))
    return {
        **_header(project, "modal"),
        "period_unit": "s",
        "frequency_unit": "Hz",
        "modal_cases": out,
        "not_read": [e for e in _not_read(rr, ("analysis_case",)) if e["name"] in modal_names],
    }


# ── story drifts ───────────────────────────────────────────────────────────────────────────────────────────────────

def _drift_row(read_report: ModelReadReport, d: Any) -> Dict[str, Any]:
    row: Dict[str, Any] = {"story": story_label(d), "drift_ratio": _num(d.drift_ratio)}
    if d.point_label is not None:
        row["point"] = d.point_label
    if d.drift is not None:
        row["drift"] = _num(d.drift)
    if d.column_id is not None:
        row["column"] = _frame(read_report, d.column_id)
    return row


def _edge_row(read_report: ModelReadReport, d: Any) -> Dict[str, Any]:
    row: Dict[str, Any] = {"story": story_label(d), "max_drift": _num(d.max_drift), "avg_drift": _num(d.avg_drift),
                           "ratio": None if d.ratio is None else _num(d.ratio)}
    if d.edge_columns is not None:
        row["edge_columns"] = [_frame(read_report, c) for c in d.edge_columns]
    return row


def _grouped(rows: Sequence[Any], key: Callable[[Any], Tuple[Any, ...]]) -> Dict[Tuple[Any, ...], List[Any]]:
    out: Dict[Tuple[Any, ...], List[Any]] = {}
    for row in rows:
        out.setdefault(key(row), []).append(row)
    return out


def query_story_drifts(project: Project) -> Dict[str, Any]:
    """Story drift ratios by case, direction, and step (ETABS: the program's; SAP2000: computed from the joint
    displacements), and the largest and average edge drifts of ASCE 7-22 Eq. 12.3-2."""
    rr: ResultsReadReport = project.results_read_report
    read_report = project.read_report
    drifts = []
    for (name, direction, step, source), rows in _grouped(
            rr.story_drifts, lambda d: (d.name, d.direction, d.step_type, d.source)).items():
        largest = max(rows, key=lambda d: abs(d.drift_ratio))
        drifts.append({"name": name, "direction": direction, "step_type": step, "source": source,
                       "max_drift_ratio": _num(largest.drift_ratio), "max_at": story_label(largest),
                       "stories": [_drift_row(read_report, d) for d in rows]})
    edges = []
    for (name, direction, step, num, source), rows in _grouped(
            rr.max_avg_drifts, lambda d: (d.name, d.direction, d.step_type, d.step_num, d.source)).items():
        edges.append({"name": name, "direction": direction, "step_type": step, "step_num": num, "source": source,
                      "stories": [_edge_row(read_report, d) for d in rows]})
    return {
        **_header(project, "story_drifts"),
        "drift_ratio": "story drift divided by the story height (elastic, as analysed: not multiplied by C_d / I_e)",
        "story_drifts": drifts,
        "max_over_average_drifts": edges,
        "not_read": _not_read(rr, _CASE_ITEMS + ("story_drifts", "max_avg_drifts")),
    }


# ── story forces ───────────────────────────────────────────────────────────────────────────────────────────────────

def query_story_forces(project: Project) -> Dict[str, Any]:
    """Story axial force and shears by case and step (ETABS: its 'Story Forces' table; SAP2000: computed from the
    column end forces at the top of each story)."""
    rr: ResultsReadReport = project.results_read_report
    groups = []
    for (name, step, num, source), rows in _grouped(
            rr.story_forces, lambda f: (f.name, f.step_type, f.step_num, f.source)).items():
        groups.append({"name": name, "step_type": step, "step_num": num, "source": source,
                       "stories": [{"story": story_label(f), "location": f.location, "P": _num(f.p),
                                    "VX": _num(f.vx), "VY": _num(f.vy)} for f in rows]})
    return {
        **_header(project, "story_forces"),
        "axes": "global axes; P is the vertical force carried by the story, compression positive",
        "story_forces": groups,
        "not_read": _not_read(rr, _CASE_ITEMS + ("story_forces",)),
    }


# ── design summary ─────────────────────────────────────────────────────────────────────────────────────────────────

def _quantity_unit(quantity: str, length: str) -> str:
    kind = _QUANTITY_TEXT[quantity][1]
    return {"area": f"{length}2", "area_per_length": f"{length}2/{length}", "ratio": "-"}[kind]


def _governing(read_report: ModelReadReport, members: Sequence[Any], length: str) -> List[Dict[str, Any]]:
    """The member with the largest value of each quantity the program reports."""
    best: Dict[str, Tuple[float, str, str]] = {}
    for m in members:
        for quantity, (value, combo) in m.governing.items():
            if quantity not in best or value > best[quantity][0]:
                best[quantity] = (value, combo, m.row.frame_id)
    return [{"quantity": q, "text": _QUANTITY_TEXT[q][0], "unit": _quantity_unit(q, length), "value": _num(v),
             "combination": combo, "member": _frame(read_report, fid)} for q, (v, combo, fid) in best.items()]


def _design_type_entry(read_report: ModelReadReport, design_type: str, rows: List[Any], length: str) -> Dict[str, Any]:
    members = _members(rows)
    groups = sorted(_groups(members).items(), key=lambda kv: (kv[0][0], natural_key(kv[0][2]), kv[0][3:]))
    flagged = [{"severity": severity, "section": section, "what": _what(severity, kind, text),
                "member_count": len(group),
                "members": kind_names_text(read_report, "frame", [m.row.frame_id for m in group])}
               for (severity, _dt, section, kind, text), group in groups]
    failing = {m.row.frame_id for (sev, *_rest), group in groups if sev == "error" for m in group}
    return {"design_type": _DESIGN_NOUNS[design_type][0], "member_count": len(members), "row_count": len(rows),
            "sections": sorted({r.section for r in rows}, key=natural_key),
            "members_with_errors": len(failing), "flagged": flagged,
            "governing": _governing(read_report, members, length)}


def _code_note(gate: Any) -> Any:
    """Why RC06 does not check this code, or the note its findings carry; None when there is neither."""
    if gate is None:
        return None
    if not gate.runs:
        return gate.reason
    return gate.note.strip() if gate.note.strip() else None


def query_design_summary(project: Project) -> Dict[str, Any]:
    """The program's concrete frame design summary: per design type the members with errors, a demand over capacity
    ratio above 1.0, or warnings (the groups of RC06), and the member with the largest value of each quantity."""
    rr: ResultsReadReport = project.results_read_report
    gate = design_code_gate(rr.program, rr.concrete_design_code) if rr.concrete_design_code is not None else None
    length = str(parse_units(rr.units).length)
    by_type = _grouped(rr.concrete_design, lambda r: (r.design_type,))
    entries = [_design_type_entry(project.read_report, t, by_type[(t,)], length)
               for t in ("beam", "column", "joint") if (t,) in by_type]
    return {
        **_header(project, "design_summary"),
        "concrete_design_code": rr.concrete_design_code,
        "code_checked_by_rc06": None if gate is None else gate.runs,
        "code_note": _code_note(gate),
        "values": "the largest the program reports over the locations of each member, with the design combination "
                  "it names; the program's error and warning text is quoted verbatim",
        "design_types": entries,
        "not_read": _not_read(rr, ("concrete_design",)),
    }


_RESULTS_QUERY_DISPATCH: Dict[str, Callable[[Project], Dict[str, Any]]] = {
    "case_status": query_case_status,
    "base_reactions": query_base_reactions,
    "modal": query_modal,
    "story_drifts": query_story_drifts,
    "story_forces": query_story_forces,
    "design_summary": query_design_summary,
}


def describe_results_topic(project: Project, topic: str) -> Dict[str, Any]:
    """Answer the results question ``topic`` (one of :data:`VALID_RESULTS_TOPICS`) from the project's results."""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError(f"topic must be one of {list(VALID_RESULTS_TOPICS)}, got {topic!r}.")
    key = topic.strip().lower()
    if key not in _RESULTS_QUERY_DISPATCH:
        raise ValueError(f"Unknown describe_results topic {topic!r}; expected one of {list(VALID_RESULTS_TOPICS)}.")
    if project.results_read_report is None or project.read_report is None:
        raise ValueError("describe_results needs project.results_read_report and project.read_report; "
                         "call import_open_results first.")
    return _RESULTS_QUERY_DISPATCH[key](project)
