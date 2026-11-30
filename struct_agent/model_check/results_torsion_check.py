"""
RC04, torsional irregularity from the edge drifts of the auto seismic cases (``RESULTS_QUESTIONS_PLAN.md`` R2b).

Clauses, verified in ASCE 7-22 (``references/standards``):
- §12.3.2.1.1 (p. 118), Eq. 12.3-2: TIR = Delta_max / Delta_avg for each story and each accidental torsion case, with
  the story drifts at the building's edges under the equivalent lateral forces of §12.8 with accidental torsion
  (§12.8.4) and A_x = 1.0.
- Table 12.3-1 (p. 119), Type 1: torsional irregularity exists where TIR exceeds 1.2. Table 12.3-1a (p. 119): further
  requirements where TIR exceeds 1.4 (and 1.6); ASCE 7-22 has no Types 1a and 1b, only these thresholds.
- §12.8.4.2.1 (p. 126): where diaphragms are not flexible, accidental torsion is applied to all structures for the
  determination whether a horizontal irregularity exists. A pattern without eccentricity therefore does not give TIR,
  and a model whose diaphragms are not stated rigid or semirigid is not checked.

Edge drifts: the program's 'Story Max Over Avg Drifts' table (ETABS) or the drifts of the extreme column lines
computed by :mod:`.results_story_computed` (SAP2000). The largest ratio over the steps of a case is used: the steps of
an ETABS pattern with X, X+ECC, X-ECC include both signs of the eccentricity.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

from struct_core import ModelCheckFinding, NotChecked, ProgramLoadPattern, Project, ResultsReadReport

from .codes import pattern_source, seismic_gate
from .results_common import case_results_reason, fmt, pattern_axes, pattern_cases, seismic_patterns, sentence, story_label

_TIR_TYPE_1 = 1.2    # Table 12.3-1 Type 1 (p. 119)
_TIR_1_4 = 1.4       # Table 12.3-1a (p. 119)
_TIR_1_6 = 1.6       # Table 12.3-1a (p. 119)
_ECCENTRIC = ("X+ECC", "X-ECC", "Y+ECC", "Y-ECC")


def _diaphragm_reason(project: Project) -> Optional[str]:
    """None when the model states a rigid or semirigid diaphragm with assignments, else why TIR is not determined."""
    diaphragms = project.read_report.inventory.diaphragms
    if any(d.assignment_count > 0 for d in diaphragms):
        return None
    missing = ("the model defines no diaphragm" if not diaphragms else
               "the model assigns none of its diaphragms (" + ", ".join(f"'{d.name}'" for d in diaphragms)
               + ") to joints or areas")
    return (f"the model states no rigid or semirigid diaphragm ({missing}), so whether the diaphragms are flexible is "
            "not known; §12.8.4.2.1 determines the irregularity with accidental torsion where diaphragms are not "
            "flexible. To get this check, assign a rigid or semirigid diaphragm at the story levels: to the joints "
            "or floor areas of each story (ETABS diaphragm assignment; SAP2000 diaphragm constraint of the joints)")


def _ratios(rr: ResultsReadReport, case: str, axis: str) -> Tuple[Dict[str, float], Optional[str]]:
    """Largest TIR of each story (over the steps) of ``case`` along ``axis``; infinity where the average edge drift is
    not positive (twist reverses one edge)."""
    rows = [r for r in rr.max_avg_drifts if r.name == case and r.direction == axis and r.max_drift > 0.0]
    if not rows:
        for entry in rr.not_read:
            if entry.item == "max_avg_drifts" and entry.name == case:
                return {}, entry.reason()
        return {}, (f"the program reports no edge drifts of '{case}' along {axis}"
                    if any(b.name == case for b in rr.base_reactions)
                    else f"no edge drifts of '{case}' along {axis} were read ({case_results_reason(rr, case)})")
    out: Dict[str, float] = {}
    for r in rows:
        value = math.inf if r.ratio is None else r.ratio
        label = story_label(r)
        out[label] = max(out[label], value) if label in out else value
    return out, None


def _listed(stories: Dict[str, float]) -> str:
    return ", ".join(f"{s} ({'unbounded' if math.isinf(v) else fmt(v)})" for s, v in stories.items())


def _case_findings(case: str, axis: str, pattern: ProgramLoadPattern, ratios: Dict[str, float],
                   note: str) -> List[ModelCheckFinding]:
    head = (f"Torsional irregularity ratio TIR = Delta_max / Delta_avg (Eq. 12.3-2) of case '{case}' along {axis} "
            f"(auto seismic pattern '{pattern.name}', directions {', '.join(pattern.seismic_directions or [])})")
    tail = (" TIR is the largest over the steps of the case, with the eccentricity the program applied; "
            "§12.3.2.1.1 computes it with A_x = 1.0.")
    type_1 = {s: v for s, v in ratios.items() if _TIR_TYPE_1 < v <= _TIR_1_4}
    above = {s: v for s, v in ratios.items() if v > _TIR_1_4}
    findings: List[ModelCheckFinding] = []
    if type_1:
        findings.append(ModelCheckFinding(
            check_id="RC04", severity="warning", objects=[("analysis_case", case)],
            clause="ASCE 7-22 §12.3.2.1.1, Table 12.3-1 Type 1",
            message=(f"{head} exceeds 1.2 at {_listed(type_1)}: Type 1 torsional irregularity of Table 12.3-1; the "
                     f"sections of Table 12.3-1a for TIR > 1.2 apply in the Seismic Design Categories they list."
                     f"{tail}{note}")))
    if above:
        extra = (" At TIR > 1.6, §12.9.1.5 restricts the mass offset for accidental torsion in a modal response "
                 "spectrum analysis." if any(v > _TIR_1_6 for v in above.values()) else "")
        findings.append(ModelCheckFinding(
            check_id="RC04", severity="warning", objects=[("analysis_case", case)],
            clause="ASCE 7-22 §12.3.2.1.1, Table 12.3-1 Type 1, Table 12.3-1a",
            message=(f"{head} exceeds 1.4 at {_listed(above)}: Type 1 torsional irregularity with the further "
                     f"requirements of Table 12.3-1a for TIR > 1.4 (§12.8.4.2 accidental torsion, §12.5.4, "
                     f"§12.2.5.4; in both directions, §12.3.4.2.1).{extra}{tail}{note}")))
    return findings


def _check_pattern(project: Project, pattern: ProgramLoadPattern,
                   diaphragm_why: Optional[str]) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    rr: ResultsReadReport = project.results_read_report
    objects = [("load_pattern", pattern.name)]
    gate = seismic_gate([pattern_source(pattern)])
    if not gate.runs:
        return [], [NotChecked(item="RC04", objects=objects, reason=sentence(gate.reason))]
    if diaphragm_why is not None:
        return [], [NotChecked(item="RC04", objects=objects, reason=sentence(diaphragm_why))]
    if not any(d in _ECCENTRIC for d in pattern.seismic_directions or []):
        return [], [NotChecked(item="RC04", objects=objects, reason=(
            f"Auto seismic pattern '{pattern.name}' applies no accidental torsion (directions "
            f"{', '.join(pattern.seismic_directions or [])}); §12.8.4.2.1 requires accidental torsion for the "
            "determination of a horizontal irregularity."))]
    cases, why = pattern_cases(project.read_report.inventory, rr, pattern)
    if not cases:
        return [], [NotChecked(item="RC04", objects=objects, reason=sentence(why))]
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    for case in cases:
        for axis in pattern_axes(pattern):
            ratios, why = _ratios(rr, case, axis)
            if why is not None:
                not_checked.append(NotChecked(item="RC04", objects=[("analysis_case", case)], reason=sentence(why)))
                continue
            findings.extend(_case_findings(case, axis, pattern, ratios, gate.note))
    return findings, not_checked


def check_rc04(project: Project) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC04: Type 1 torsional irregularity (TIR > 1.2, and TIR > 1.4) of the linear static cases of the auto seismic
    patterns with accidental torsion (ASCE 7-22 §12.3.2.1.1, Table 12.3-1, Table 12.3-1a, §12.8.4.2.1)."""
    patterns = seismic_patterns(project.read_report.inventory)
    if not patterns:
        return [], [NotChecked(item="RC04", reason="The model has no auto seismic pattern.")]
    diaphragm_why = _diaphragm_reason(project)
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    for pattern in patterns:
        p_findings, p_not_checked = _check_pattern(project, pattern, diaphragm_why)
        findings.extend(p_findings)
        not_checked.extend(p_not_checked)
    return findings, not_checked
