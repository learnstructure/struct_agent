"""
Results checks on the program's analysis and design results (``RESULTS_QUESTIONS_PLAN.md`` R2, R2b, and R3): RC01
modal mass participation, RC02 response spectrum base shear against the ELF base shear, RC03 design story drift
(:mod:`.results_drift_check`), RC04 torsional irregularity (:mod:`.results_torsion_check`), RC05 stability
coefficient (:mod:`.results_stability_check`), and RC06 the program's concrete frame design
(:mod:`.results_design_check`), with a registry and :func:`run_results_checks`. Each check runs only on
values of a supported code (:mod:`.codes`), and finds the results of an auto seismic pattern through its linear static
case (:func:`.results_common.pattern_cases`).

The checks read the program's results (``project.results_read_report``, from ``import_open_results``) and the
seismic values the model states (``project.read_report.inventory``). A check that needs a value the model or the
results do not give lists it as "not checked" with the reason; no value is assumed (Rule 3 of the plan).

Clauses, verified in ASCE 7-22 (``references/standards``):
- §12.9.1.1 (p. 127): the modes shall give 100% of the mass, or by the exception at least 90% in each orthogonal
  horizontal direction of response considered.
- §12.9.1.4 (p. 128): V is calculated in each direction with the calculated fundamental period T and §12.8;
  §12.9.1.4.1: where T exceeds C_u T_a, C_u T_a is used in lieu of T, and where V_t < V the forces are multiplied
  by V / V_t.
- Table 12.8-1 (C_u) and Eq. 12.8-8 (T_a = C_t h_n^x, C_t and x of Table 12.8-2 in the foot-based form) (p. 125).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from struct_core import (
    AppliedDefault,
    ModelCheckFinding,
    ModelCheckReport,
    NotChecked,
    ProgramLoadPattern,
    ProgramResponseSpectrumLoad,
    Project,
    ResultsReadReport,
    SuggestedFix,
    conversion_factor,
    frame_stories,
    parse_units,
)

from .codes import function_sources, pattern_source, seismic_gate
from .results_common import (
    base_shear,
    case_results_reason,
    fmt,
    inventory_case,
    load_axis,
    pattern_cases,
    response_spectrum_cases,
    seismic_patterns,
    sentence,
    single_axis_load,
)

ResultsCheckFn = Callable[..., Tuple[List[ModelCheckFinding], List[NotChecked]]]


@dataclass(frozen=True)
class ResultsCheckSpec:
    """Registry metadata and entry point of one results check."""

    check_id: str
    title: str
    basis: str
    func: ResultsCheckFn


def _case_object(name: str) -> Tuple[str, str]:
    return ("analysis_case", name)


# ── RC01 ───────────────────────────────────────────────────────────────────────────────────────────────────────────

_MASS_RATIO_EXCEPTION = 0.90  # ASCE 7-22 §12.9.1.1 Exception (p. 127)


def check_rc01(project: Project) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC01: summed modal mass participation of the modal case of each response spectrum case, in each horizontal
    direction the case loads, below 90% (ASCE 7-22 §12.9.1.1 and its exception, p. 127)."""
    rr: ResultsReadReport = project.results_read_report
    inventory = project.read_report.inventory
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    rs_names = response_spectrum_cases(rr)
    if not rs_names:
        return [], [NotChecked(item="RC01", reason="The model has no response spectrum case.")]
    for name in rs_names:
        case = inventory_case(inventory, name)
        # A function of another code is not checked for that reason first (RESULTS_QUESTIONS_PLAN.md §7 Q4)
        gate = seismic_gate(function_sources(case))
        if not gate.runs:
            not_checked.append(NotChecked(item="RC01", objects=[_case_object(name)], reason=sentence(gate.reason)))
            continue
        if case is None or case.modal_case is None or case.rs_loads is None:
            not_checked.append(NotChecked(item="RC01", objects=[_case_object(name)], reason=(
                f"The model does not state the {'modal case' if case is None or case.modal_case is None else 'loads'} "
                f"of response spectrum case '{name}'.")))
            continue
        axes = sorted({ax for ax in (load_axis(ld) for ld in case.rs_loads) if ax is not None})
        if not axes:
            not_checked.append(NotChecked(item="RC01", objects=[_case_object(name)], reason=(
                f"Response spectrum case '{name}' has no load along global X or Y.")))
            continue
        modal = rr.modal[case.modal_case] if case.modal_case in rr.modal else None
        if modal is None:
            not_checked.append(NotChecked(item="RC01", objects=[_case_object(name), _case_object(case.modal_case)],
                                          reason=f"Modal results not read: {case_results_reason(rr, case.modal_case)}"))
            continue
        sums = {"X": sum(m.mass_participation_x for m in modal.modes),
                "Y": sum(m.mass_participation_y for m in modal.modes)}
        low = [ax for ax in axes if sums[ax] < _MASS_RATIO_EXCEPTION]
        if low:
            sums_text = ", ".join(f"U{ax} = {sums[ax]:.3f}" for ax in axes)
            findings.append(ModelCheckFinding(
                check_id="RC01", severity="warning",
                objects=[_case_object(name), _case_object(case.modal_case)],
                clause="ASCE 7-22 §12.9.1.1",
                message=(f"Response spectrum case '{name}' uses modal case '{case.modal_case}' with "
                         f"{len(modal.modes)} mode{'' if len(modal.modes) == 1 else 's'}, whose summed mass "
                         f"participation is {sums_text}: below 0.90 in "
                         f"{' and '.join(low)}. §12.9.1.1 requires 100% of the mass, or by its exception at least 90% "
                         f"in each horizontal direction considered; add modes to the modal case.{gate.note}"),
            ))
    return findings, not_checked


# ── RC02 ───────────────────────────────────────────────────────────────────────────────────────────────────────────

# V_t below this fraction of V is the round-off of a case whose modes carry no mass along the axis (SAP2000 27.1.0
# gives V_t = 1.5e-29 kN against V = 2919 kN for a one-mode case whose mode moves along the other axis)
_ZERO_BASE_SHEAR = 1e-9


def _structural_height(project: Project) -> Optional[float]:
    """h_n from the lowest to the highest story level between which columns span (struct_core ``frame_stories``),
    in the model's length unit; None when the model has no such stories."""
    stories = frame_stories(project.model)
    if not stories:
        return None
    return max(s.top for s in stories) - min(s.bottom for s in stories)


def period_basis(project: Project, pattern: ProgramLoadPattern) -> Tuple[str, bool, Optional[str]]:
    """(text, user period above C_u T_a, reason the C_u T_a comparison was not made) for the period of ``pattern``."""
    used = f" (the program reports T used = {fmt(pattern.period_used)} s)" if pattern.period_used is not None else ""
    option = pattern.period_option
    if option == "approximate":
        return f"V uses the approximate period T_a = C_t h_n^x (Eq. 12.8-8){used}.", False, None
    if option == "program_calculated":
        return (f"V uses the program calculated period, which the program limits to C_u T_a (§12.8.2, as the ETABS "
                f"Lateral Loads Manual §2.18.1 states){used}.", False, None)
    if option is None:
        return "The pattern states no period option.", False, "the pattern states no period option"
    if pattern.user_period is None:
        return "V uses a user period that the pattern does not state.", False, "the pattern states no user period"
    text = f"V uses the user period T = {fmt(pattern.user_period)} s{used}"
    missing = [n for n, v in (("C_t", pattern.period_ct), ("x", pattern.period_x), ("S_D1", pattern.sd1)) if v is None]
    h_n = _structural_height(project)
    if missing or h_n is None:
        why = (f"the pattern states no {', '.join(missing)}" if missing
               else "the model has no story levels for the structural height h_n")
        return text + f"; C_u T_a is not checked: {why}.", False, why
    units = project.metadata.units if project.metadata.units is not None else project.model.units
    h_ft = h_n * conversion_factor(parse_units(units), "kip, ft", "length")
    from struct_load import get_cu_coefficient

    t_a = pattern.period_ct * h_ft ** pattern.period_x
    cu = get_cu_coefficient(pattern.sd1)
    limit = cu * t_a
    text += (f"; C_u T_a = {fmt(cu)} x {fmt(t_a)} = {fmt(limit)} s (Table 12.8-1 with S_D1 = {fmt(pattern.sd1)}; "
             f"Eq. 12.8-8 with C_t = {fmt(pattern.period_ct)}, x = {fmt(pattern.period_x)}, h_n = {fmt(h_ft)} ft)")
    if pattern.user_period > limit:
        return (text + ". The user period exceeds C_u T_a, so V does not follow §12.9.1.4.1, which uses C_u T_a "
                "in lieu of T, and the comparison of V_t with this V is not that of §12.9.1.4.1.", True, None)
    return text + ".", False, None


def _rc02_finding(
    name: str, case_name: str, pattern: ProgramLoadPattern, load: ProgramResponseSpectrumLoad, axis: str,
    v_t: float, v: float, basis: str, units: str, note: str,
) -> ModelCheckFinding:
    force = parse_units(units).force
    suggested: Optional[SuggestedFix] = None
    if v_t <= _ZERO_BASE_SHEAR * v:
        ratio, fix = "", (f" The modes of '{name}' carry no base shear along {axis}, so no scale factor brings "
                          "V_t to V (§12.9.1.4.1); check its modal case and load direction.")
    else:
        factor = v / v_t
        ratio = f" (V/V_t = {fmt(factor)})"
        fix = (f" §12.9.1.4.1 requires the forces of '{name}' to be multiplied by V/V_t = {fmt(factor)}, for "
               f"example the scale factor {fmt(load.scale_factor)} times {fmt(factor)} = "
               f"{fmt(load.scale_factor * factor)}." if v_t < v else "")
        if v_t < v:
            # The fix as data, read by the edit tools (MODEL_EDITS_PLAN.md §3; update_rule.md rule 13)
            suggested = SuggestedFix(
                fix_kind="rsa_scale_factor", case=name, direction=load.direction, function=load.function,
                axis=axis, scale_factor=load.scale_factor, reference_case=case_name, v=v, v_t=v_t, factor=factor,
                units=units,
            )
    return ModelCheckFinding(
        check_id="RC02", severity="warning", objects=[_case_object(name), _case_object(case_name)],
        clause="ASCE 7-22 §12.9.1.4, §12.9.1.4.1",
        message=(f"Base shear of response spectrum case '{name}' along {axis}: V_t = {fmt(v_t)} {force}; base shear "
                 f"of case '{case_name}' (auto seismic pattern '{pattern.name}'): V = {fmt(v)} {force}{ratio}.{fix} "
                 f"{basis}{note}"),
        fix=suggested,
    )


def _rc02_pattern(
    project: Project, name: str, load: ProgramResponseSpectrumLoad, axis: str, v_t: float,
    pattern: ProgramLoadPattern,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC02 of response spectrum case ``name`` against the linear static case(s) of ``pattern``."""
    rr: ResultsReadReport = project.results_read_report
    inventory = project.read_report.inventory
    objects = [_case_object(name), ("load_pattern", pattern.name)]
    gate = seismic_gate(function_sources(inventory_case(inventory, name)) + [pattern_source(pattern)])
    if not gate.runs:
        return [], [NotChecked(item="RC02", objects=objects, reason=sentence(gate.reason))]
    cases, why = pattern_cases(inventory, rr, pattern)
    if not cases:
        return [], [NotChecked(item="RC02", objects=objects, reason=sentence(why))]
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    basis, above_cap, cap_why = period_basis(project, pattern)
    if cap_why is not None and pattern.period_option == "user":
        not_checked.append(NotChecked(item="RC02", objects=[("load_pattern", pattern.name)], reason=(
            f"User period of auto seismic pattern '{pattern.name}' against C_u T_a (§12.9.1.4.1): {cap_why}.")))
    for case_name in cases:
        v, why = base_shear(rr, case_name, axis)
        if v is None:
            not_checked.append(NotChecked(item="RC02", objects=[_case_object(name), _case_object(case_name)],
                                          reason=f"V not read: {why}"))
            continue
        if v_t >= v and not above_cap:
            continue
        findings.append(_rc02_finding(name, case_name, pattern, load, axis, v_t, v, basis, rr.units, gate.note))
    return findings, not_checked


def check_rc02(project: Project) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """RC02: base shear V_t of each response spectrum case below the base shear V of the linear static case of the
    auto seismic pattern in the same direction (ASCE 7-22 §12.9.1.4 and §12.9.1.4.1, p. 128)."""
    rr: ResultsReadReport = project.results_read_report
    inventory = project.read_report.inventory
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    rs_names = response_spectrum_cases(rr)
    if not rs_names:
        return [], [NotChecked(item="RC02", reason="The model has no response spectrum case.")]
    for name in rs_names:
        # A function of another code is not checked for that reason first (RESULTS_QUESTIONS_PLAN.md §7 Q4)
        gate = seismic_gate(function_sources(inventory_case(inventory, name)))
        if not gate.runs:
            not_checked.append(NotChecked(item="RC02", objects=[_case_object(name)], reason=sentence(gate.reason)))
            continue
        load, axis, why = single_axis_load(inventory_case(inventory, name), name)
        if why is not None:
            not_checked.append(NotChecked(item="RC02", objects=[_case_object(name)], reason=sentence(why)))
            continue
        patterns = seismic_patterns(inventory, axis)
        if not patterns:
            not_checked.append(NotChecked(item="RC02", objects=[_case_object(name)], reason=(
                f"The model has no auto seismic pattern along {axis} for the ELF base shear V of case '{name}'.")))
            continue
        v_t, why = base_shear(rr, name, axis)
        if v_t is None:
            not_checked.append(NotChecked(item="RC02", objects=[_case_object(name)], reason=f"V_t not read: {why}"))
            continue
        for pattern in patterns:
            p_findings, p_not_checked = _rc02_pattern(project, name, load, axis, v_t, pattern)
            findings.extend(p_findings)
            not_checked.extend(p_not_checked)
    return findings, not_checked


# ── registry and runner ────────────────────────────────────────────────────────────────────────────────────────────

def _registry() -> Dict[str, ResultsCheckSpec]:
    from .results_design_check import check_rc06
    from .results_drift_check import check_rc03
    from .results_stability_check import check_rc05
    from .results_torsion_check import check_rc04

    return {
        "RC01": ResultsCheckSpec("RC01", "Modal mass participation", "ASCE 7-22 §12.9.1.1", check_rc01),
        "RC02": ResultsCheckSpec("RC02", "Response spectrum base shear against the ELF base shear",
                                 "ASCE 7-22 §12.9.1.4, §12.9.1.4.1", check_rc02),
        "RC03": ResultsCheckSpec("RC03", "Design story drift",
                                 "ASCE 7-22 §12.8.6, §12.9.1.2, §12.9.1.4.2, §12.12.1, §12.12.1.1, Table 12.12-1",
                                 check_rc03),
        "RC04": ResultsCheckSpec("RC04", "Torsional irregularity from the edge drifts",
                                 "ASCE 7-22 §12.3.2.1.1, Table 12.3-1, Table 12.3-1a, §12.8.4.2.1", check_rc04),
        "RC05": ResultsCheckSpec("RC05", "Stability coefficient", "ASCE 7-22 §12.8.6.1, §12.8.7", check_rc05),
        "RC06": ResultsCheckSpec("RC06", "Concrete frame design results of the program",
                                 "the program's concrete design code (ACI 318-19 or 318-25)", check_rc06),
    }


RESULTS_CHECK_IDS = ("RC01", "RC02", "RC03", "RC04", "RC05", "RC06")


def run_results_checks(
    project: Project,
    checks: Optional[Sequence[str]] = None,
    *,
    drift_limit_structure_type: Optional[str] = None,
    beta_stability: Optional[float] = None,
    defaults_applied: Optional[List[AppliedDefault]] = None,
) -> ModelCheckReport:
    """
    Run the results checks RC01-RC06 (or the listed IDs) on a project read by ``import_open_results``.

    ``drift_limit_structure_type`` is the row of ASCE 7-22 Table 12.12-1 for RC03 (struct_load
    ``DRIFT_LIMIT_STRUCTURE_TYPES``); None applies ``defaults.DRIFT_LIMIT_STRUCTURE_TYPE``. ``beta_stability`` is
    beta of ASCE 7-22 Eq. 12.8-19 for RC05; None applies ``defaults.BETA_STABILITY``. An applied default is recorded
    in ``defaults_applied`` and on the project. On an unlocked model every check is "not checked".
    """
    rr = getattr(project, "results_read_report", None)
    if rr is None or project.read_report is None:
        raise ValueError("run_results_checks needs project.results_read_report and project.read_report; "
                         "call import_open_results first.")
    registry = _registry()
    selected = list(RESULTS_CHECK_IDS) if checks is None else [str(c).strip().upper() for c in checks]
    unknown = [c for c in selected if c not in registry]
    if unknown:
        raise ValueError(f"Unknown results check ID(s): {unknown}. Available checks: {list(RESULTS_CHECK_IDS)}.")
    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    applied: List[AppliedDefault] = []
    for cid in selected:
        if not rr.model_locked:
            not_checked.append(NotChecked(item=cid, reason=(
                "The results were not read: the model is unlocked, and CSI documents current results only for a "
                "locked model.")))
            continue
        kwargs: Dict[str, Any] = {}
        if cid == "RC03":
            kwargs = {"drift_limit_structure_type": drift_limit_structure_type, "defaults_applied": applied}
        elif cid == "RC05":
            kwargs = {"beta_stability": beta_stability, "defaults_applied": applied}
        c_findings, c_not_checked = registry[cid].func(project, **kwargs)
        findings.extend(c_findings)
        not_checked.extend(c_not_checked)
    if defaults_applied is not None:
        defaults_applied.extend(applied)
    return ModelCheckReport(read_report=project.read_report, findings=findings, not_checked=not_checked,
                            defaults_applied=applied)
