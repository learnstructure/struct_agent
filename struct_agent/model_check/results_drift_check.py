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

Cases checked: the linear static case of each auto seismic pattern, the case whose loads are the pattern alone at
scale factor 1.0 (its elastic drifts are the drifts of §12.8.6), and the response spectrum cases with one load along X
or Y whose function is the ASCE 7-22 design spectrum by its stated type. Each is checked in the directions it loads,
only where the pattern and the function state ASCE 7-22 or no code (:mod:`.codes`). W of §12.9.1.4.2 is the weight of
the mass source of the case's modal case (CSI Analysis Reference Manual §17.21.3, p. 17-13: a response spectrum case
uses the mass source of its modal case; :func:`.results_common.modal_mass_source`): V / C_s where the program reports
the C_s it used (SAP2000) and the pattern's case uses the same mass source (an automated lateral load uses the mass of
the case that applies it, §17.21.4, p. 17-13 to 17-14), else g times the program's assembled joint masses of that mass
source, restrained joints excluded; the finding names the mass source.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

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
from .codes import function_sources, is_non_program_seismic_source, pattern_source, seismic_gate
from .results_common import (
    base_shear,
    case_mass_source,
    case_results_reason,
    fmt,
    inventory_case,
    modal_mass_source,
    pattern_axes,
    pattern_cases,
    positive,
    response_spectrum_cases,
    seismic_patterns,
    sentence,
    single_axis_load,
    stated_values,
    story_label,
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
    note: str = ""       # code note of the finding (RESULTS_QUESTIONS_PLAN.md §7 Q4)


def _risk_category(ie: float) -> Optional[Tuple[str, str]]:
    for value, key, text in _IE_RISK_CATEGORY:
        if math.isclose(ie, value, rel_tol=0.0, abs_tol=1e-9):
            return key, text
    return None


def _pattern_basis(
    pattern: ProgramLoadPattern,
    project: Optional[Project] = None,
    axis: Optional[str] = None,
) -> Tuple[Optional[_DriftBasis], Optional[str]]:
    criteria = getattr(project, "seismic_criteria", None) if project is not None else None
    axis_key = axis.lower() if axis else None
    sys_d = criteria.systems.get(axis_key) if (criteria is not None and axis_key) else None
    cd = pattern.cd
    cd_from_criteria = False
    if (
        not positive(cd)
        and sys_d is not None
        and positive(sys_d.cd)
        and is_non_program_seismic_source(criteria, f"systems.{axis_key}.cd")
    ):
        cd = float(sys_d.cd)
        cd_from_criteria = True
    ie = pattern.importance_factor
    ie_from_criteria = False
    if (
        not positive(ie)
        and criteria is not None
        and positive(criteria.importance_factor)
        and is_non_program_seismic_source(criteria, "importance_factor")
    ):
        ie = float(criteria.importance_factor)
        ie_from_criteria = True
    missing = [n for n, v in (("C_d", cd), ("I_e", ie)) if not positive(v)]
    if missing:
        return None, f"auto seismic pattern '{pattern.name}' states no positive {' and '.join(missing)}"
    rc = _risk_category(ie)
    if rc is None:
        return None, (f"I_e = {fmt(ie)} of auto seismic pattern '{pattern.name}' is not a value "
                      "of ASCE 7-22 Table 1.5-2 (1.00, 1.25, 1.50), so the Risk Category is not known")
    src_parts = [f"auto seismic pattern '{pattern.name}'"]
    if cd_from_criteria:
        src_parts.append(f"C_d from project seismic criteria (direction '{axis.lower()}')")
    if ie_from_criteria:
        src_parts.append("I_e from project seismic criteria")
    return _DriftBasis(cd=cd, ie=ie, rc_key=rc[0], rc_text=rc[1], scale=1.0,
                       source=", ".join(src_parts), pattern=pattern), None


def _weight_from_masses(project: Project, axis: str, source: str, source_text: str) -> Tuple[Optional[float], str]:
    """(W, how it was found) from the program's assembled joint masses of mass source ``source`` along ``axis``,
    restrained joints excluded, times g; or (None, reason)."""
    rr: ResultsReadReport = project.results_read_report
    rows = [r for r in rr.joint_masses if r.mass_source.upper() == source.upper()]
    if not rows:
        return None, f"the program reports no assembled joint masses of {source_text}"
    restrained = {str(s.node_id) for s in project.model.supports if (s.ux if axis == "X" else s.uy)}
    mass = sum((r.u1 if axis == "X" else r.u2) for r in rows if r.joint_id not in restrained)
    g = parse_units(rr.units).gravity_acceleration
    return g * mass, (f"W = g m = {fmt(g)} x {fmt(mass)} = {fmt(g * mass)} from the assembled joint masses along "
                      f"{axis} of {source_text} (Results.AssembledJointMass_1), restrained joints excluded")


def _seismic_weight(project: Project, pattern: ProgramLoadPattern, axis: str,
                    rs_name: str) -> Tuple[Optional[float], str]:
    """(W, how it was found) for §12.9.1.4.2 with the mass source of the modal case of ``rs_name``: V / C_s where the
    program reports the C_s it used (SAP2000) and the pattern's case uses that mass source, else the program's
    masses of that mass source; or (None, reason)."""
    inventory = project.read_report.inventory
    source, source_text = modal_mass_source(inventory, rs_name)
    if source is None:
        return None, source_text
    if not positive(pattern.cs_used):
        return _weight_from_masses(project, axis, source, source_text)
    rr: ResultsReadReport = project.results_read_report
    cases, why = pattern_cases(inventory, rr, pattern)
    if not cases:
        return None, why
    case_source, _ = case_mass_source(inventory, cases[0])
    if case_source is None or case_source.upper() != source.upper():
        # V / C_s is the weight of the mass the pattern's case uses (CSI Analysis Reference Manual §17.21.4)
        return _weight_from_masses(project, axis, source, source_text)
    v, why = base_shear(rr, cases[0], axis)
    if v is None:
        return None, why
    return v / pattern.cs_used, (f"W = V / C_s = {fmt(v)} / {fmt(pattern.cs_used)} = {fmt(v / pattern.cs_used)} from "
                                 f"the base shear of case '{cases[0]}' and the C_s the program reports for auto "
                                 f"seismic pattern '{pattern.name}'; case '{cases[0]}' uses {source_text}")


def _drift_scaling(project: Project, name: str, axis: str, pattern: ProgramLoadPattern, ie: float,
                   k: float) -> Tuple[float, str, Optional[str]]:
    """(factor of §12.9.1.4.2, text, None), or (1, '', reason) when it cannot be evaluated."""
    if pattern.s1 < _S1_EQ_12_8_7:
        return 1.0, (f"; S1 = {fmt(pattern.s1)} < 0.6, so Eq. 12.8-7 and the drift scaling of §12.9.1.4.2 do not "
                     "apply"), None
    need = f"S1 = {fmt(pattern.s1)} >= 0.6, so §12.9.1.4.2 needs "
    v_t, why = base_shear(project.results_read_report, name, axis)
    if v_t is None or not positive(v_t):
        return 1.0, "", need + f"V_t: {why or 'V_t is zero'}"
    w, w_text = _seismic_weight(project, pattern, axis, name)
    if w is None:
        return 1.0, "", need + f"W: {w_text}"
    cs7 = 0.5 * pattern.s1 / (pattern.r_factor / ie)
    v_t_scaled = v_t * k
    factor = cs7 * w / v_t_scaled if v_t_scaled < cs7 * w else 1.0
    return factor, (f"; §12.9.1.4.2: C_s (Eq. 12.8-7) W = {fmt(cs7)} x {fmt(w)} = {fmt(cs7 * w)} against V_t = "
                    f"{fmt(v_t_scaled)} at that scale, factor {fmt(factor)}; {w_text}"), None


def _rs_pattern(inventory: Any, name: str, axis: str) -> Tuple[Optional[ProgramLoadPattern], Optional[str]]:
    patterns = seismic_patterns(inventory, axis)
    values = {(p.r_factor, p.importance_factor, p.cd, p.s1) for p in patterns}
    if len(values) != 1:
        return None, (f"no auto seismic pattern along {axis} states R, I_e, C_d, and S1 for '{name}'" if not values
                      else f"the auto seismic patterns along {axis} state different R, I_e, C_d, or S1")
    return patterns[0], None


def _rs_basis(project: Project, name: str) -> Tuple[Optional[_DriftBasis], Optional[str], Optional[str]]:
    """(basis, axis, None) of a response spectrum case whose drifts can be brought to the scale of §12.9.1.2 and
    §12.9.1.4.2, or (None, None, reason)."""
    rr: ResultsReadReport = project.results_read_report
    inventory = project.read_report.inventory
    case = inventory_case(inventory, name)
    # A function of another code is not checked for that reason first (RESULTS_QUESTIONS_PLAN.md §7 Q4)
    gate = seismic_gate(function_sources(case))
    if not gate.runs:
        return None, None, gate.reason
    load, axis, why = single_axis_load(case, name)
    if why is not None:
        return None, None, why
    if load.design_spectrum is not True:
        kind = ("the model does not state whether it is the ASCE 7-22 horizontal design spectrum"
                if load.design_spectrum is None else
                f"its type ({load.function_type or 'not stated'}) is not the ASCE 7-22 horizontal design spectrum in g")
        return None, None, (f"the drifts of '{name}' cannot be brought to the scale of §12.9.1.2 (spectrum divided by "
                            f"R/I_e): function '{load.function}': {kind}")
    pattern, why = _rs_pattern(inventory, name, axis)
    if pattern is None:
        return None, None, why
    gate = seismic_gate(function_sources(case) + [pattern_source(pattern)])
    if not gate.runs:
        return None, None, gate.reason
    basis, why = _pattern_basis(pattern, project=project, axis=axis)
    if basis is None or not positive(pattern.r_factor) or not positive(load.scale_factor):
        return None, None, why or f"R of '{pattern.name}' or the scale factor of '{name}' is not positive"
    if pattern.s1 is None:
        return None, None, f"auto seismic pattern '{pattern.name}' states no S1, so §12.9.1.4.2 cannot be evaluated"
    g = parse_units(rr.units).gravity_acceleration
    k = g * basis.ie / (pattern.r_factor * load.scale_factor)
    factor, scaling, why = _drift_scaling(project, name, axis, pattern, basis.ie, k)
    if why is not None:
        return None, None, why
    basis.scale = k * factor
    basis.source = (f"auto seismic pattern '{pattern.name}' (drifts of '{name}' multiplied by g I_e / (R SF) = "
                    f"{fmt(g)} x {fmt(basis.ie)} / ({fmt(pattern.r_factor)} x {fmt(load.scale_factor)}) = {fmt(k)} for "
                    f"the scale of §12.9.1.2{scaling})")
    basis.note = gate.note
    return basis, axis, None


def _pattern_sdc(pattern: ProgramLoadPattern, rc_key: str, rho: float) -> str:
    """Derive SDC for ``pattern`` via ``struct_load.seismic_design_category`` from a validated ``SeismicCriteria``."""
    from struct_core import SeismicCriteria, SeismicSite, SeismicSystem, SeismicValueSource
    from struct_load import seismic_design_category
    from struct_load.codes.asce7_seismic import IMPORTANCE_FACTORS

    site = SeismicSite(sds=pattern.sds, sd1=pattern.sd1, s1=pattern.s1)
    sys_obj = SeismicSystem(
        system_type=None,
        r_factor=pattern.r_factor,
        omega_0=pattern.omega_0,
        cd=pattern.cd,
        redundancy_factor=rho,
    )
    tmp = SeismicCriteria.model_construct(
        site=site, risk_category=rc_key, importance_factor=IMPORTANCE_FACTORS[rc_key], systems={"x": sys_obj}, sources={}
    )
    src = SeismicValueSource(kind="program", reference=f"auto seismic pattern '{pattern.name}'")
    criteria = SeismicCriteria(
        site=site, risk_category=rc_key, importance_factor=IMPORTANCE_FACTORS[rc_key],
        systems={"x": sys_obj}, sources={p: src for p in tmp.value_paths()},
    )
    return seismic_design_category(criteria)


def _lower_limit(
    project: Project, pattern: ProgramLoadPattern, rc_key: str, axis: Optional[str] = None,
) -> Tuple[Optional[float], str, Optional[str]]:
    """(rho where Delta_a / rho applies, text, reason §12.12.1.1 was not evaluated)."""
    from struct_load import seismic_design_category

    prefs = project.read_report.inventory.design_preferences
    rhos = stated_values([
        ("the concrete design preferences", prefs.concrete_rho if prefs else None),
        ("the steel design preferences", prefs.steel_rho if prefs else None),
        (f"pattern '{pattern.name}'", pattern.rho),
    ])
    axis_key = axis.lower() if axis else None
    if (
        not rhos
        and project.seismic_criteria is not None
        and axis_key
        and axis_key in project.seismic_criteria.systems
        and is_non_program_seismic_source(project.seismic_criteria, f"systems.{axis_key}.redundancy_factor")
    ):
        sys_d = project.seismic_criteria.systems[axis_key]
        rhos = {float(sys_d.redundancy_factor): [f"project seismic criteria (direction '{axis_key}')"]}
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
    elif (
        project.seismic_criteria is not None
        and project.seismic_criteria.site is not None
        and project.seismic_criteria.site.s1 is not None
        and is_non_program_seismic_source(
            project.seismic_criteria,
            "site.sds",
            "site.sd1",
            "site.s1",
            "risk_category" if project.seismic_criteria.risk_category is not None else "importance_factor",
        )
    ):
        sdc = seismic_design_category(project.seismic_criteria)
        sdc_text = f"SDC {sdc} (§11.6 from project seismic criteria)"
    elif pattern.sds is not None and pattern.sd1 is not None and pattern.s1 is not None:
        if len(rhos) != 1:
            return None, "", (
                f"the model states no Seismic Design Category, and states {'no' if not rhos else 'different values of'} "
                "rho to construct seismic criteria (§11.6, §12.3.4)"
            )
        if not (positive(pattern.r_factor) and positive(pattern.omega_0) and positive(pattern.cd)):
            return None, "", (
                f"the model states no Seismic Design Category, and pattern '{pattern.name}' does not state "
                "R, Omega_0, and C_d to construct seismic criteria (§11.6)"
            )
        (rho_val, _), = rhos.items()
        sdc = _pattern_sdc(pattern, rc_key, rho_val)
        sdc_text = f"SDC {sdc} (§11.6 from S_DS, S_D1, and S1 of pattern '{pattern.name}')"
    else:
        return None, "", "the model states no Seismic Design Category, and no S_DS, S_D1, and S1 to determine it (§11.6)"
    if str(sdc).upper() not in ("D", "E", "F"):
        return None, f"{sdc_text}: §12.12.1.1 does not apply", None
    if len(rhos) != 1:
        return None, "", (f"{sdc_text}, and the model states {'no' if not rhos else 'different values of'} rho")
    (rho, places), = rhos.items()
    if rho <= 1.0:
        return None, f"{sdc_text}, rho = {fmt(rho)} (stated in {', '.join(places)}): Delta_a / rho = Delta_a", None
    return rho, f"{sdc_text}, rho = {fmt(rho)} (stated in {', '.join(places)})", None


def _design_ratios(drifts: List[ResultsStoryDrift], basis: _DriftBasis) -> Dict[str, float]:
    """Largest design drift ratio C_d d scale / I_e of each story (over steps and points), in story order."""
    out: Dict[str, float] = {}
    for d in drifts:
        label = story_label(d)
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
) -> Tuple[List[ModelCheckFinding], List[NotChecked], bool]:
    """(findings, not checked, whether the case was compared with Delta_a)."""
    rr: ResultsReadReport = project.results_read_report
    objects = [("analysis_case", name)]
    drifts, why = _drift_rows(rr, name, axis)
    if why is not None:
        return [], [NotChecked(item="RC03", objects=objects, reason=sentence(why))], False
    from struct_load import allowable_story_drift_ratio
    from struct_load.codes.asce7_seismic import MOMENT_FRAME_SYSTEMS

    limit = allowable_story_drift_ratio(row, basis.rc_key)
    rho, lower_text, lower_why = _lower_limit(project, basis.pattern, basis.rc_key, axis=axis)
    criteria = project.seismic_criteria
    axis_key = axis.lower() if axis else None
    sys_d = (
        criteria.systems.get(axis_key)
        if (criteria is not None and axis_key and is_non_program_seismic_source(criteria, f"systems.{axis_key}.system_type"))
        else None
    )
    known_frame_type = sys_d.system_type if sys_d is not None else None
    if known_frame_type is not None and known_frame_type not in MOMENT_FRAME_SYSTEMS:
        rho = None  # §12.12.1.1 applies solely to moment frames
    is_moment_frame = known_frame_type is not None and known_frame_type in MOMENT_FRAME_SYSTEMS
    not_checked = [] if lower_why is None else [NotChecked(item="RC03", objects=objects, reason=(
        f"§12.12.1.1 (Delta_a / rho for systems solely of moment frames in SDC D to F): {lower_why}."))]
    ratios = _design_ratios(drifts, basis)
    eff_limit = (limit / rho) if (is_moment_frame and rho is not None) else limit
    above = {s: r for s, r in ratios.items() if r > eff_limit}
    band = {s: r for s, r in ratios.items() if (not is_moment_frame and rho is not None and limit / rho < r <= limit)}
    tail = (f" Design drift ratio C_d d / I_e with C_d = {fmt(basis.cd)}, I_e = {fmt(basis.ie)} (Risk Category "
            f"{basis.rc_text} by the I_e of ASCE 7-22 Table 1.5-2) from {basis.source}. Allowable Delta_a / h_sx = "
            f"{fmt(limit)}: Table 12.12-1, row '{_ROW_TEXT[row]}' ({row_note}).")
    if lower_text:
        tail += f" {lower_text}."
    err_head = (
        f"exceeds Delta_a / (rho h_sx) = {fmt(eff_limit)} (§12.12.1.1)"
        if (is_moment_frame and rho is not None)
        else f"exceeds Delta_a / h_sx = {fmt(limit)}"
    )
    findings: List[ModelCheckFinding] = []
    for severity, stories, head, note in (
        ("error", above, err_head, ""),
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
            message=f"Design story drift ratio of case '{name}' along {axis} {head} at {listed}.{note}{tail}{basis.note}",
        ))
    return findings, not_checked, True


def _resolve_row(row: Optional[str]) -> Tuple[str, str, bool]:
    """(row of Table 12.12-1, its note, whether it is the default)."""
    from struct_load import DRIFT_LIMIT_STRUCTURE_TYPES

    if row is None:
        return str(defaults.DRIFT_LIMIT_STRUCTURE_TYPE.value), (
            "the default drift_limit_structure_type; the model does not state the structure type"), True
    if row not in DRIFT_LIMIT_STRUCTURE_TYPES:
        raise ValueError(f"drift_limit_structure_type {row!r} is not a row of ASCE 7-22 Table 12.12-1; use one of "
                         f"{list(DRIFT_LIMIT_STRUCTURE_TYPES)}.")
    return row, "drift_limit_structure_type as given", False


def _pattern_entries(
    project: Project, pattern: ProgramLoadPattern,
) -> Tuple[List[Tuple[str, str, Optional[_DriftBasis], Optional[str]]], List[NotChecked]]:
    """(case, axis, basis, reason) of each linear static case of ``pattern`` and direction, or why none is checked."""
    objects = [("load_pattern", pattern.name)]
    gate = seismic_gate([pattern_source(pattern)])
    if not gate.runs:
        return [], [NotChecked(item="RC03", objects=objects, reason=sentence(gate.reason))]
    names, why = pattern_cases(project.read_report.inventory, project.results_read_report, pattern)
    if not names:
        return [], [NotChecked(item="RC03", objects=objects, reason=sentence(why))]
    entries = [(name, axis, None, None) for name in names for axis in pattern_axes(pattern)]
    out: List[Tuple[str, str, Optional[_DriftBasis], Optional[str]]] = []
    for name, axis, _, _ in entries:
        basis, why = _pattern_basis(pattern, project=project, axis=axis)
        if basis is not None:
            basis.note = gate.note
        out.append((name, axis, basis, why))
    return out, []


def check_rc03(
    project: Project,
    *,
    drift_limit_structure_type: Optional[str],
    defaults_applied: Optional[List[AppliedDefault]],
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC03: design story drift of the auto seismic patterns and of the response spectrum cases at the scale of
    §12.9.1.2 against Delta_a of Table 12.12-1, and against Delta_a / rho where §12.12.1.1 may apply."""
    rr: ResultsReadReport = project.results_read_report
    row, row_note, row_is_default = _resolve_row(drift_limit_structure_type)
    checked = False  # the default is applied only where a case is compared with Delta_a
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    cases: List[Tuple[str, str, Optional[_DriftBasis], Optional[str]]] = []
    for pattern in seismic_patterns(project.read_report.inventory):
        p_cases, p_not_checked = _pattern_entries(project, pattern)
        cases.extend(p_cases)
        not_checked.extend(p_not_checked)
    for name in response_spectrum_cases(rr):
        basis, axis, why = _rs_basis(project, name)
        cases.append((name, axis or "", basis, why))
    if not cases and not not_checked:
        return [], [NotChecked(item="RC03", reason="The model has no auto seismic pattern and no response spectrum case.")]
    for name, axis, basis, why in cases:
        if basis is None:
            not_checked.append(NotChecked(item="RC03", objects=[("analysis_case", name)],
                                          reason=sentence(why)))
            continue
        c_findings, c_not_checked, c_checked = _check_case(project, name, axis, basis, row, row_note)
        findings.extend(c_findings)
        not_checked.extend(c_not_checked)
        checked = checked or c_checked
    if checked and row_is_default:
        _record_applied_default(project, defaults.DRIFT_LIMIT_STRUCTURE_TYPE.record(applies_to="RC03"),
                                defaults_applied)
    return findings, not_checked
