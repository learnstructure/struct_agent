"""
RC03, design story drift against the allowable story drift (``RESULTS_QUESTIONS_PLAN.md`` R2).

Clauses, verified in ASCE 7-22 (``references/standards``):
- §12.8.6.3 Eq. 12.8-16 (p. 126) and §12.8.6.5 (p. 127): the design story drift is C_d (delta_top - delta_bot) / I_e
  with the elastic displacements under the design forces (diaphragm deformation permitted to be neglected). For a
  drift ratio d = (delta_top - delta_bot) / h_sx the design drift ratio is C_d d / I_e.
- §12.9.1.2 (p. 127): in a modal response spectrum analysis the spectrum is divided by R / I_e and displacements and
  drifts are multiplied by C_d / I_e. A case whose function is the design spectrum in g and whose scale factor is SF
  (acceleration per g) gives drifts at the §12.9.1.2 scale when multiplied by g I_e / (R SF).
- §12.9.1.4.2 (p. 128): where V_t < C_s W with C_s of Eq. 12.8-7, displacements are multiplied by C_s W / V_t.
  Eq. 12.8-7 is C_s = 0.5 S1 / (R / I_e), for S1 >= 0.6 (§12.8.1.1, p. 124).
- §12.12.1 (p. 133) and Table 12.12-1 (p. 134): Delta <= Delta_a. §12.12.1.1 (p. 133): for systems solely of moment
  frames in SDC D, E, or F, Delta <= Delta_a / rho.
- Table 1.5-2 (p. 5): I_e 1.00 for Risk Category I and II (one column of Table 12.12-1), 1.25 for III, 1.50 for IV.

Cases checked: the auto seismic patterns (their elastic drifts are the drifts of §12.8.6), and the response spectrum
cases with one load along X or Y whose function is the ASCE 7-22 design spectrum by its stated type. Each is checked
in the directions it loads.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from struct_core import (
    AppliedDefault,
    ModelCheckFinding,
    NotChecked,
    ProgramLoadPattern,
    Project,
    ResultsReadReport,
    ResultsStoryDrift,
    parse_units,
)

from .. import defaults
from .common import _record_applied_default
from .results_common import (
    base_shear,
    case_results_reason,
    fmt,
    inventory_case,
    pattern_axes,
    positive,
    response_spectrum_cases,
    seismic_patterns,
    single_axis_load,
    stated_values,
)

# Table 1.5-2 (p. 5): I_e -> (Risk Category column of Table 12.12-1, text for the finding)
_IE_RISK_CATEGORY: Tuple[Tuple[float, str, str], ...] = ((1.0, "II", "I or II"), (1.25, "III", "III"), (1.5, "IV", "IV"))
_ROW_TEXT: Dict[str, str] = {
    "four_stories_or_less": "structures, other than masonry shear wall structures, four stories or less above the base",
    "masonry_cantilever_shear_wall": "masonry cantilever shear wall structures",
    "other_masonry_shear_wall": "other masonry shear wall structures",
    "all_other": "all other structures",
}
_S1_EQ_12_8_7 = 0.6  # Eq. 12.8-7 applies where S1 >= 0.6 (§12.8.1.1, p. 124)


@dataclass
class _DriftBasis:
    """What turns a drift ratio of the case into the design drift ratio: C_d d scale / I_e."""

    cd: float
    ie: float
    rc_key: str
    rc_text: str
    scale: float
    source: str          # the values' origin, for the finding
    pattern: ProgramLoadPattern


def _risk_category(ie: float) -> Optional[Tuple[str, str]]:
    for value, key, text in _IE_RISK_CATEGORY:
        if math.isclose(ie, value, rel_tol=0.0, abs_tol=1e-9):
            return key, text
    return None


def _pattern_basis(pattern: ProgramLoadPattern) -> Tuple[Optional[_DriftBasis], Optional[str]]:
    missing = [n for n, v in (("C_d", pattern.cd), ("I_e", pattern.importance_factor)) if not positive(v)]
    if missing:
        return None, f"auto seismic pattern '{pattern.name}' states no positive {' and '.join(missing)}"
    rc = _risk_category(pattern.importance_factor)
    if rc is None:
        return None, (f"I_e = {fmt(pattern.importance_factor)} of auto seismic pattern '{pattern.name}' is not a value "
                      "of ASCE 7-22 Table 1.5-2 (1.00, 1.25, 1.50), so the Risk Category is not known")
    return _DriftBasis(cd=pattern.cd, ie=pattern.importance_factor, rc_key=rc[0], rc_text=rc[1], scale=1.0,
                       source=f"auto seismic pattern '{pattern.name}'", pattern=pattern), None


def _rs_basis(project: Project, name: str) -> Tuple[Optional[_DriftBasis], Optional[str], Optional[str]]:
    """(basis, axis, None) of a response spectrum case whose drifts can be brought to the scale of §12.9.1.2 and
    §12.9.1.4.2, or (None, None, reason)."""
    rr: ResultsReadReport = project.results_read_report
    inventory = project.read_report.inventory
    load, axis, why = single_axis_load(inventory_case(inventory, name), name)
    if why is not None:
        return None, None, why
    if load.design_spectrum is not True:
        kind = ("the model does not state whether it is the ASCE 7-22 horizontal design spectrum"
                if load.design_spectrum is None else
                f"its type ({load.function_type or 'not stated'}) is not the ASCE 7-22 horizontal design spectrum in g")
        return None, None, (f"the drifts of '{name}' cannot be brought to the scale of §12.9.1.2 (spectrum divided by "
                            f"R/I_e): function '{load.function}': {kind}")
    patterns = seismic_patterns(inventory, axis)
    values = {(p.r_factor, p.importance_factor, p.cd, p.s1) for p in patterns}
    if len(values) != 1:
        return None, None, (f"no auto seismic pattern along {axis} states R, I_e, C_d, and S1 for '{name}'" if not values
                            else f"the auto seismic patterns along {axis} state different R, I_e, C_d, or S1")
    pattern = patterns[0]
    basis, why = _pattern_basis(pattern)
    if basis is None or not positive(pattern.r_factor) or not positive(load.scale_factor):
        return None, None, why or f"R of '{pattern.name}' or the scale factor of '{name}' is not positive"
    g = parse_units(rr.units).gravity_acceleration
    k = g * basis.ie / (pattern.r_factor * load.scale_factor)
    note = (f"drifts of '{name}' multiplied by g I_e / (R SF) = {fmt(g)} x {fmt(basis.ie)} / ({fmt(pattern.r_factor)} x "
            f"{fmt(load.scale_factor)}) = {fmt(k)} for the scale of §12.9.1.2")
    if pattern.s1 is None:
        return None, None, f"auto seismic pattern '{pattern.name}' states no S1, so §12.9.1.4.2 cannot be evaluated"
    factor = 1.0
    if pattern.s1 >= _S1_EQ_12_8_7:
        v_t, why_t = base_shear(rr, name, axis)
        v, why_v = base_shear(rr, pattern.name, axis)
        if v_t is None or v is None or not positive(pattern.cs_used) or not positive(v_t):
            return None, None, (f"S1 = {fmt(pattern.s1)} >= 0.6, so §12.9.1.4.2 needs W and V_t: "
                                + (why_t or why_v or f"the program reports no C_s for '{pattern.name}', so W = V / C_s "
                                   "is not known"))
        w = v / pattern.cs_used
        cs7 = 0.5 * pattern.s1 / (pattern.r_factor / basis.ie)
        v_t_scaled = v_t * k
        if v_t_scaled < cs7 * w:
            factor = cs7 * w / v_t_scaled
        note += (f"; §12.9.1.4.2: C_s (Eq. 12.8-7) W = {fmt(cs7)} x {fmt(w)} = {fmt(cs7 * w)} against V_t = "
                 f"{fmt(v_t_scaled)} at that scale, factor {fmt(factor)}")
    else:
        note += f"; S1 = {fmt(pattern.s1)} < 0.6, so Eq. 12.8-7 and the drift scaling of §12.9.1.4.2 do not apply"
    basis.scale = k * factor
    basis.source = f"auto seismic pattern '{pattern.name}' ({note})"
    return basis, axis, None


def _lower_limit(project: Project, pattern: ProgramLoadPattern, rc_key: str) -> Tuple[Optional[float], str, Optional[str]]:
    """(rho where Delta_a / rho applies, text, reason §12.12.1.1 was not evaluated)."""
    from struct_load import determine_seismic_design_category

    prefs = project.read_report.inventory.design_preferences
    sdcs = stated_values([
        ("the concrete design preferences", prefs.concrete_seismic_design_category if prefs else None),
        ("the steel design preferences", prefs.steel_seismic_design_category if prefs else None),
        (f"pattern '{pattern.name}'", pattern.seismic_design_category),
    ])
    if len(sdcs) > 1:
        return None, "", "the model states different Seismic Design Categories: " + "; ".join(
            f"{s} in {', '.join(places)}" for s, places in sdcs.items())
    if sdcs:
        (sdc, places), = sdcs.items()
        sdc_text = f"SDC {sdc} (stated in {', '.join(places)})"
    elif pattern.sds is not None and pattern.sd1 is not None:
        sdc = determine_seismic_design_category(pattern.sds, pattern.sd1, risk_category=rc_key, s1=pattern.s1)
        sdc_text = f"SDC {sdc} (§11.6 from S_DS, S_D1, and S1 of pattern '{pattern.name}')"
    else:
        return None, "", "the model states no Seismic Design Category, and no S_DS and S_D1 to determine it"
    if str(sdc).upper() not in ("D", "E", "F"):
        return None, f"{sdc_text}: §12.12.1.1 does not apply", None
    rhos = stated_values([
        ("the concrete design preferences", prefs.concrete_rho if prefs else None),
        ("the steel design preferences", prefs.steel_rho if prefs else None),
        (f"pattern '{pattern.name}'", pattern.rho),
    ])
    if len(rhos) != 1:
        return None, "", (f"{sdc_text}, and the model states {'no' if not rhos else 'different values of'} rho")
    (rho, places), = rhos.items()
    if rho <= 1.0:
        return None, f"{sdc_text}, rho = {fmt(rho)} (stated in {', '.join(places)}): Delta_a / rho = Delta_a", None
    return rho, f"{sdc_text}, rho = {fmt(rho)} (stated in {', '.join(places)})", None


def _story_label(d: ResultsStoryDrift) -> str:
    if d.story:
        return d.story
    return f"story from {fmt(d.bottom_elevation)} to {fmt(d.top_elevation)}"


def _design_ratios(drifts: List[ResultsStoryDrift], basis: _DriftBasis) -> Dict[str, float]:
    """Largest design drift ratio C_d d scale / I_e of each story (over steps and points), in story order."""
    out: Dict[str, float] = {}
    for d in drifts:
        label = _story_label(d)
        value = basis.cd * abs(d.drift_ratio) * basis.scale / basis.ie
        out[label] = max(out[label], value) if label in out else value
    return out


def _drift_rows(rr: ResultsReadReport, name: str, axis: str) -> Tuple[List[ResultsStoryDrift], Optional[str]]:
    rows = [d for d in rr.story_drifts if d.name == name and d.direction == axis]
    if rows:
        return rows, None
    for entry in rr.not_read:
        if entry.item == "story_drifts" and entry.name == name:
            return [], entry.reason()
    if any(b.name == name for b in rr.base_reactions):
        return [], f"the program reports no story drifts of '{name}' along {axis}, although its results were read"
    return [], f"no story drifts of '{name}' along {axis} were read ({case_results_reason(rr, name)})"


def _check_case(
    project: Project, name: str, axis: str, basis: _DriftBasis, row: str, row_note: str,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    rr: ResultsReadReport = project.results_read_report
    objects = [("analysis_case", name)]
    drifts, why = _drift_rows(rr, name, axis)
    if why is not None:
        return [], [NotChecked(item="RC03", objects=objects, reason=why[0].upper() + why[1:] + ".")]
    from struct_load import allowable_story_drift_ratio

    limit = allowable_story_drift_ratio(row, basis.rc_key)
    rho, lower_text, lower_why = _lower_limit(project, basis.pattern, basis.rc_key)
    not_checked = [] if lower_why is None else [NotChecked(item="RC03", objects=objects, reason=(
        f"§12.12.1.1 (Delta_a / rho for systems solely of moment frames in SDC D to F): {lower_why}."))]
    ratios = _design_ratios(drifts, basis)
    above = {s: r for s, r in ratios.items() if r > limit}
    band = {s: r for s, r in ratios.items() if rho is not None and limit / rho < r <= limit}
    tail = (f" Design drift ratio C_d d / I_e with C_d = {fmt(basis.cd)}, I_e = {fmt(basis.ie)} (Risk Category "
            f"{basis.rc_text} by the I_e of ASCE 7-22 Table 1.5-2) from {basis.source}. Allowable Delta_a / h_sx = "
            f"{fmt(limit)}: Table 12.12-1, row '{_ROW_TEXT[row]}' ({row_note}).")
    if lower_text:
        tail += f" {lower_text}."
    findings: List[ModelCheckFinding] = []
    for severity, stories, head, note in (
        ("error", above, f"exceeds Delta_a / h_sx = {fmt(limit)}", ""),
        ("warning", band, (f"lies between Delta_a / (rho h_sx) = {fmt(limit / rho) if rho else ''} and Delta_a / h_sx "
                           f"= {fmt(limit)}"),
         " The lower limit applies where the seismic force-resisting system consists only of moment frames "
         "(§12.12.1.1), which the model does not state."),
    ):
        if not stories:
            continue
        listed = ", ".join(f"{s} ({fmt(r)})" for s, r in stories.items())
        findings.append(ModelCheckFinding(
            check_id="RC03", severity=severity, objects=objects,
            clause="ASCE 7-22 §12.12.1, §12.12.1.1, Table 12.12-1",
            message=f"Design story drift ratio of case '{name}' along {axis} {head} at {listed}.{note}{tail}",
        ))
    return findings, not_checked


def _resolve_row(project: Project, row: Optional[str], applied: Optional[List[AppliedDefault]]) -> Tuple[str, str]:
    from struct_load import DRIFT_LIMIT_STRUCTURE_TYPES

    if row is None:
        _record_applied_default(project, defaults.DRIFT_LIMIT_STRUCTURE_TYPE.record(applies_to="RC03"), applied)
        return str(defaults.DRIFT_LIMIT_STRUCTURE_TYPE.value), (
            "the default drift_limit_structure_type; the model does not state the structure type")
    if row not in DRIFT_LIMIT_STRUCTURE_TYPES:
        raise ValueError(f"drift_limit_structure_type {row!r} is not a row of ASCE 7-22 Table 12.12-1; use one of "
                         f"{list(DRIFT_LIMIT_STRUCTURE_TYPES)}.")
    return row, "drift_limit_structure_type as given"


def check_rc03(
    project: Project,
    *,
    drift_limit_structure_type: Optional[str],
    defaults_applied: Optional[List[AppliedDefault]],
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC03: design story drift of the auto seismic patterns and of the response spectrum cases at the scale of
    §12.9.1.2 against Delta_a of Table 12.12-1, and against Delta_a / rho where §12.12.1.1 may apply."""
    rr: ResultsReadReport = project.results_read_report
    row, row_note = _resolve_row(project, drift_limit_structure_type, defaults_applied)
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    cases: List[Tuple[str, str, Optional[_DriftBasis], Optional[str]]] = []
    for pattern in seismic_patterns(project.read_report.inventory):
        basis, why = _pattern_basis(pattern)
        cases.extend((pattern.name, axis, basis, why) for axis in pattern_axes(pattern))
    for name in response_spectrum_cases(rr):
        basis, axis, why = _rs_basis(project, name)
        cases.append((name, axis or "", basis, why))
    if not cases:
        return [], [NotChecked(item="RC03", reason="The model has no auto seismic pattern and no response spectrum case.")]
    for name, axis, basis, why in cases:
        if basis is None:
            not_checked.append(NotChecked(item="RC03", objects=[("analysis_case", name)],
                                          reason=why[0].upper() + why[1:] + "."))
            continue
        c_findings, c_not_checked = _check_case(project, name, axis, basis, row, row_note)
        findings.extend(c_findings)
        not_checked.extend(c_not_checked)
    return findings, not_checked
