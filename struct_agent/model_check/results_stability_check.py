"""
RC05, stability coefficient of the auto seismic cases (``RESULTS_QUESTIONS_PLAN.md`` R2b).

Clauses, verified in ASCE 7-22 (``references/standards``):
- §12.8.7 (pp. 126-127), Eq. 12.8-18: theta = (P_x / h_sx) / (V_x / Delta_xe) = P_x (Delta_xe / h_sx) / V_x, with P_x
  the total vertical design load at and above level x per §12.8.6.1 (no individual load factor need exceed 1.0). The
  story stiffness is computed at the location required for the design story drift per §12.8.6.5. Eq. 12.8-19:
  theta_max = 0.5 / (beta C_d) <= 0.25, beta permitted to be taken as 1.0 and not less than 1.25 / Omega_0, theta_max
  need not be taken less than 0.1 (``struct_load.max_stability_coefficient``). Where theta > theta_max the structure
  is potentially unstable and shall be redesigned; where 0.10 < theta <= theta_max the P-delta effect is determined by
  rational analysis or by the factor 1 / (1 - theta). Where P-delta is included in the analysis, theta may be divided
  by (1 + theta) before checking Eq. 12.8-19.
- §12.8.6.1 (p. 126): "Expected gravity loads shall be taken as no less than 1.0D + 0.5L, L shall be taken as 0.8L0
  for live loads that exceed 100 lb/ft2 (4.79 kN/m2) and 0.4L0 for all other live loads, and L0 is the unreduced
  design live load (see Table 4-1)." P_x is therefore 1.0 D + 0.5 x 0.8 L0 = 0.4 L0 for live loads above
  100 psf and 1.0 D + 0.5 x 0.4 L0 = 0.2 L0 for the others (as ``tools.frame_stability.gravity_story_load`` reads it).
- §12.8.6.5 (p. 127): the design story drift at the centers of mass; for SDC C to F with Type 1 horizontal
  irregularity, at the edges.

Pattern types (plan §7 Q3, approved 29 November 2026): Dead and Super Dead count as D, Live and Reducible Live as
L_0, Roof Live is left out; each pattern and its factor is reported. The live factor comes from the stated uniform
area loads of each live pattern; a live pattern with other loads, dropped loads, or both intensities is not judged.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from struct_core import (
    AppliedDefault,
    ModelCheckFinding,
    NotChecked,
    ProgramLoadPattern,
    Project,
    ResultsReadReport,
)

from .. import defaults
from .codes import pattern_source, seismic_gate
from .common import _record_applied_default
from .results_common import fmt, inventory_case, pattern_axes, pattern_cases, positive, seismic_patterns, sentence
from .results_stability_inputs import gravity_patterns, story_drift_ratios, story_px

_THETA_P_DELTA = 0.10


def _resolve_beta(beta: Optional[float]) -> Tuple[float, str, bool]:
    """(beta, its note, whether it is the default)."""
    if beta is None:
        return float(defaults.BETA_STABILITY.value), "the default beta_stability", True
    if not positive(beta):
        raise ValueError(f"beta_stability must be positive (ASCE 7-22 §12.8.7 Eq. 12.8-19), got {beta!r}.")
    return float(beta), "beta_stability as given", False


def _theta_max(pattern: ProgramLoadPattern, beta: float, beta_note: str) -> Tuple[Optional[float], str, List[str]]:
    """(theta_max, its text, reasons of the parts not checked); theta_max None when it cannot be determined."""
    from struct_load import max_stability_coefficient

    if not positive(pattern.cd):
        return None, "", [f"auto seismic pattern '{pattern.name}' states no positive C_d for theta_max (Eq. 12.8-19)"]
    reasons: List[str] = []
    if pattern.omega_0 is None:
        reasons.append(f"beta >= 1.25 / Omega_0 (§12.8.7): auto seismic pattern '{pattern.name}' states no Omega_0")
    elif beta < 1.25 / pattern.omega_0:
        return None, "", [f"beta = {fmt(beta)} ({beta_note}) is less than 1.25 / Omega_0 = {fmt(1.25 / pattern.omega_0)} "
                          f"of auto seismic pattern '{pattern.name}', which §12.8.7 does not allow; give a larger "
                          "beta_stability"]
    value = max_stability_coefficient(pattern.cd, beta)
    text = (f"theta_max = 0.5 / (beta C_d) = 0.5 / ({fmt(beta)} x {fmt(pattern.cd)}) <= 0.25, not less than 0.1: "
            f"{fmt(value)} (Eq. 12.8-19; beta = {fmt(beta)}, {beta_note}; C_d of auto seismic pattern "
            f"'{pattern.name}')")
    return value, text, reasons


def _p_delta_text(project: Project, case: str) -> Tuple[bool, str]:
    """(theta may be divided by 1 + theta, statement of the P-delta of ``case``)."""
    ac = inventory_case(project.read_report.inventory, case)
    init = f" (initial condition '{ac.initial_condition}')" if ac is not None and ac.initial_condition else ""
    if ac is None or ac.p_delta is None:
        return False, (f" The model does not state whether case '{case}' includes P-delta{init}, so theta is not "
                       "divided by (1 + theta).")
    if ac.p_delta:
        return True, (f" The program ran case '{case}' with P-delta{init}, so theta from its results is divided by "
                      "(1 + theta) before Eq. 12.8-19 (§12.8.7).")
    return False, f" The program ran case '{case}' without P-delta{init}."


def _case_findings(
    project: Project, case: str, axis: str, pattern: ProgramLoadPattern, px: Dict[str, float], px_text: str,
    theta_max: float, theta_text: str, note: str,
) -> Tuple[List[ModelCheckFinding], List[NotChecked], bool]:
    """(findings, not checked, whether theta of a story was compared with theta_max)."""
    ratios, drift_text, why = story_drift_ratios(project, case, axis)
    if why is not None:
        return [], [NotChecked(item="RC05", objects=[("analysis_case", case)], reason=sentence(why))], False
    divided, pd_text = _p_delta_text(project, case)
    thetas: Dict[str, float] = {}
    missing: List[str] = []
    for story, pairs in ratios.items():
        if story not in px:
            missing.append(story)
            continue
        values = [px[story] * ratio / abs(v) for ratio, v in pairs if v != 0.0]
        if values:
            theta = max(values)
            thetas[story] = theta / (1.0 + theta) if divided else theta
    not_checked = [NotChecked(item="RC05", objects=[("analysis_case", case)], reason=(
        f"Stability coefficient of {', '.join(missing)}: P_x of the gravity cases is not known there."))] if missing else []
    tail = (f" theta = P_x (Delta_xe / h_sx) / V_x (Eq. 12.8-18) with V_x of case '{case}' (auto seismic pattern "
            f"'{pattern.name}'), Delta_xe {drift_text}, and P_x = {px_text}. {theta_text}.{pd_text}{note}")
    above = {s: t for s, t in thetas.items() if t > theta_max}
    band = {s: t for s, t in thetas.items() if _THETA_P_DELTA < t <= theta_max}
    findings: List[ModelCheckFinding] = []
    for severity, stories, head in (
        ("error", above, (f"exceeds theta_max = {fmt(theta_max)}: the structure is potentially unstable and shall be "
                          "redesigned (§12.8.7)")),
        ("info", band, (f"exceeds 0.10 (and not theta_max = {fmt(theta_max)}): the P-delta effect on displacements "
                        "and member forces must be included, by rational analysis or by the factor 1 / (1 - theta) "
                        "(§12.8.7)")),
    ):
        if stories:
            listed = ", ".join(f"{s} ({fmt(t)})" for s, t in stories.items())
            findings.append(ModelCheckFinding(
                check_id="RC05", severity=severity, objects=[("analysis_case", case)],
                clause="ASCE 7-22 §12.8.7, Eqs. 12.8-18 and 12.8-19",
                message=f"Stability coefficient of case '{case}' along {axis} at {listed} {head}.{tail}"))
    return findings, not_checked, bool(thetas)


def _check_pattern(
    project: Project, pattern: ProgramLoadPattern, beta: float, beta_note: str, gravity: Any,
) -> Tuple[List[ModelCheckFinding], List[NotChecked], bool]:
    """(findings, not checked, whether a case of the pattern was compared with theta_max)."""
    rr: ResultsReadReport = project.results_read_report
    objects = [("load_pattern", pattern.name)]
    gate = seismic_gate([pattern_source(pattern)])
    if not gate.runs:
        return [], [NotChecked(item="RC05", objects=objects, reason=sentence(gate.reason))], False
    theta_max, theta_text, reasons = _theta_max(pattern, beta, beta_note)
    not_checked = [NotChecked(item="RC05", objects=objects, reason=sentence(r)) for r in reasons]
    if theta_max is None:
        return [], not_checked, False
    terms, gravity_text, why = gravity
    if why is not None:
        return [], not_checked + [NotChecked(item="RC05", objects=objects, reason=sentence(why))], False
    px, px_text, why = story_px(rr, terms, gravity_text)
    if why is not None:
        return [], not_checked + [NotChecked(item="RC05", objects=objects, reason=sentence(why))], False
    cases, why = pattern_cases(project.read_report.inventory, rr, pattern)
    if not cases:
        return [], not_checked + [NotChecked(item="RC05", objects=objects, reason=sentence(why))], False
    findings: List[ModelCheckFinding] = []
    checked = False
    for case in cases:
        for axis in pattern_axes(pattern):
            c_findings, c_not_checked, c_checked = _case_findings(project, case, axis, pattern, px, px_text,
                                                                  theta_max, theta_text, gate.note)
            findings.extend(c_findings)
            not_checked.extend(c_not_checked)
            checked = checked or c_checked
    return findings, not_checked, checked


def check_rc05(
    project: Project, *, beta_stability: Optional[float], defaults_applied: Optional[List[AppliedDefault]],
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC05: stability coefficient theta of each story under the linear static cases of the auto seismic patterns
    against theta_max (error) and 0.10 (info) (ASCE 7-22 §12.8.7, Eqs. 12.8-18 and 12.8-19)."""
    patterns = seismic_patterns(project.read_report.inventory)
    if not patterns:
        return [], [NotChecked(item="RC05", reason="The model has no auto seismic pattern.")]
    beta, beta_note, beta_is_default = _resolve_beta(beta_stability)
    gravity = gravity_patterns(project)
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    checked = False  # the default is applied only where a case is compared with theta_max
    for pattern in patterns:
        p_findings, p_not_checked, p_checked = _check_pattern(project, pattern, beta, beta_note, gravity)
        findings.extend(p_findings)
        not_checked.extend(p_not_checked)
        checked = checked or p_checked
    if checked and beta_is_default:
        _record_applied_default(project, defaults.BETA_STABILITY.record(applies_to="RC05"), defaults_applied)
    return findings, not_checked
