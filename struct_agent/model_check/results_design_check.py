"""
RC06, the program's concrete frame design results (``RESULTS_QUESTIONS_PLAN.md`` R3).

The program designs; RC06 reports what its design summary states (``ResultsReadReport.concrete_design``, read by
``struct_link.backends.csi.results_design``). It runs only on a design to ACI 318-19 or ACI 318-25, the code the program
states it used (``DesignConcrete.GetCode``; :func:`.codes.design_code_gate`, plan §7 Q4).

- Error: a member with error text, or with a demand over capacity ratio above 1.0 where the program reports one: the
  column PMM ratio of the check option (CSI Concrete Frame Design Manual ACI 318-19, §3.4.2.3, p. 3-15 to 3-16: the
  capacity ratio OL / OC, above 1 where the load point lies outside the interaction volume), and the joint shear
  ratios (joint shear over joint shear capacity, API documentation of ``GetSummaryResultsJoint``).
- Warning: a member with warning text and no error.

The beam/column capacity ratio is reported but not judged at 1.0: the API documentation of ``GetSummaryResultsJoint``
defines it as the column capacities over the beam capacities, and the design manual (§3.6.4, p. 3-59) as the beam
capacities over the column capacities. The program's own error and warning text speaks for it.

The clause of a finding is the program's design code as the program states it; RC06 adds no ACI provision. The error
and warning text is the program's message: it is quoted verbatim and never parsed (rule 13 of
``.agents/rules/update_rule.md``). Members are grouped by design type, section, and the exact text (or the ratio),
and each group names at most ``OBJECT_LIST_LIMIT`` members with their numbers; the finding's objects hold them all.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from struct_core import ModelCheckFinding, NotChecked, Project, ResultsConcreteDesign, ResultsReadReport, parse_units

from .codes import design_code_gate
from .names import OBJECT_LIST_LIMIT, natural_key
from .results_common import fmt, sentence

# Ratios of demand over capacity (above 1.0: the member fails)
DEMAND_CAPACITY_RATIOS: Tuple[str, ...] = ("pmm_ratio", "joint_shear_ratio_major", "joint_shear_ratio_minor")

# Quantity -> (text, unit kind: 'area' [L2], 'area_per_length' [L2/L], 'ratio' [-])
_QUANTITY_TEXT: Dict[str, Tuple[str, str]] = {
    "top_flexure_area": ("top flexural steel", "area"),
    "bottom_flexure_area": ("bottom flexural steel", "area"),
    "shear_area_major": ("major shear steel", "area_per_length"),
    "torsion_longitudinal_area": ("torsion longitudinal steel", "area"),
    "torsion_transverse_area": ("torsion transverse steel", "area_per_length"),
    "pmm_area": ("PMM steel", "area"),
    "pmm_ratio": ("PMM ratio", "ratio"),
    "shear_area_minor": ("minor shear steel", "area_per_length"),
    "joint_shear_ratio_major": ("joint shear ratio (major)", "ratio"),
    "joint_shear_ratio_minor": ("joint shear ratio (minor)", "ratio"),
    "beam_column_capacity_ratio_major": ("beam/column capacity ratio (major)", "ratio"),
    "beam_column_capacity_ratio_minor": ("beam/column capacity ratio (minor)", "ratio"),
}
_DESIGN_NOUNS: Dict[str, Tuple[str, str]] = {"beam": ("beam", "beams"), "column": ("column", "columns"),
                                             "joint": ("beam-column joint", "beam-column joints")}


@dataclass
class _Member:
    """The rows of one frame in one design summary, with the largest value of each quantity."""

    row: ResultsConcreteDesign
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    governing: Dict[str, Tuple[float, str]] = field(default_factory=dict)  # quantity -> (value, combination)

    def failed_ratios(self) -> List[str]:
        return [q for q in DEMAND_CAPACITY_RATIOS if q in self.governing and self.governing[q][0] > 1.0]


def _members(rows: List[ResultsConcreteDesign]) -> List[_Member]:
    out: Dict[Tuple[str, str], _Member] = {}
    for row in rows:
        member = out.setdefault((row.design_type, row.frame_id), _Member(row=row))
        for text, bucket in ((row.error_text, member.errors), (row.warning_text, member.warnings)):
            if text.strip() and text not in bucket:
                bucket.append(text)
        for v in row.values:
            if v.quantity not in member.governing or v.value > member.governing[v.quantity][0]:
                member.governing[v.quantity] = (v.value, v.combination)
    return list(out.values())


def _numbers(member: _Member, units: str) -> str:
    length = parse_units(units).length
    unit = {"area": f" {length}2", "area_per_length": f" {length}2/{length}", "ratio": ""}
    parts = []
    for quantity, (value, combo) in member.governing.items():
        text, kind = _QUANTITY_TEXT[quantity]
        parts.append(f"{text} {fmt(value)}{unit[kind]} ({combo or 'no combination named'})")
    return "; ".join(parts)


def _listed(members: List[_Member], units: str) -> str:
    ordered = sorted(members, key=lambda m: natural_key(m.row.label.program_name()))
    shown = [f"{m.row.label.program_name()} ({_numbers(m, units)})" for m in ordered[:OBJECT_LIST_LIMIT]]
    rest = len(ordered) - OBJECT_LIST_LIMIT
    return "; ".join(shown) + (f"; and {rest} more" if rest > 0 else "")


def _finding(rr: ResultsReadReport, severity: str, design_type: str, section: str, what: str,
             members: List[_Member], note: str) -> ModelCheckFinding:
    nouns = _DESIGN_NOUNS[design_type]
    count = f"1 {nouns[0]}" if len(members) == 1 else f"{len(members)} {nouns[1]}"
    message = (f"{rr.program} concrete {nouns[0]} design to {rr.concrete_design_code} {what} for {count} of section "
               f"'{section}': {_listed(members, rr.units)}. Values are the largest the program reports over the "
               f"locations of each member, with the design combination it names (model units).{note}")
    return ModelCheckFinding(
        check_id="RC06", severity=severity, objects=[("frame", m.row.frame_id) for m in members],
        clause=f"{rr.concrete_design_code} ({rr.program} concrete frame design)", message=message)


_GroupKey = Tuple[str, str, str, str, str]  # severity, design type, section, 'text' or 'ratio', the text or quantity


def _groups(members: List[_Member]) -> Dict[_GroupKey, List[_Member]]:
    """Members by group key. A member with an error gives no warning."""
    groups: Dict[_GroupKey, List[_Member]] = {}
    for m in members:
        failed = m.failed_ratios()
        keys = [("error", "text", t) for t in m.errors] + [("error", "ratio", q) for q in failed]
        if not keys:
            keys = [("warning", "text", t) for t in m.warnings]
        for severity, kind, text in keys:
            groups.setdefault((severity, m.row.design_type, m.row.section, kind, text), []).append(m)
    return groups


def _what(severity: str, kind: str, text: str) -> str:
    if kind == "ratio":
        return f"reports a {_QUANTITY_TEXT[text][0]} above 1.0"
    return f"reports the {'error' if severity == 'error' else 'warning'} \"{text}\""


def check_rc06(project: Project) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC06: members of the program's concrete frame design with errors, a demand over capacity ratio above 1.0, or
    warnings, grouped by design type, section, and the program's text."""
    rr: ResultsReadReport = project.results_read_report
    not_checked = [NotChecked(item="RC06", reason=sentence(e.reason())) for e in rr.not_read
                   if e.item == "concrete_design"]
    if rr.concrete_design_code is None:
        return [], not_checked or [NotChecked(item="RC06", reason="The concrete frame design results were not read.")]
    gate = design_code_gate(rr.program, rr.concrete_design_code)
    if not gate.runs:
        return [], [NotChecked(item="RC06", reason=sentence(gate.reason))]
    if not rr.concrete_design:
        return [], not_checked + [NotChecked(item="RC06", reason=(
            f"The {rr.program} concrete frame design results hold no concrete beam, column, or joint."))]
    groups = _groups(_members(rr.concrete_design))
    order = {"error": 0, "warning": 1}
    ranked = sorted(groups.items(), key=lambda kv: (order[kv[0][0]], kv[0][1], natural_key(kv[0][2]), kv[0][3:]))
    findings = [_finding(rr, severity, design_type, section, _what(severity, kind, text), members, gate.note)
                for (severity, design_type, section, kind, text), members in ranked]
    return findings, not_checked
