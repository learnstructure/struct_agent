"""
Deterministic model check MC08 (ASCE 7-22 §2.3.1, §2.3.6, and §12.4.2 load combination coverage and factors).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from struct_core import AppliedDefault, DroppedItem, ModelCheckFinding, ModelReadReport, NotChecked, Project
from struct_link.backends.csi.mapping import load_type_from_csi
from struct_load.codes.asce7_combinations import generate_asce7_combinations

from .. import defaults
from .codes import is_non_program_seismic_source, is_user_seismic_source, model_seismic_gate
from .common import (
    _ZERO_TOL,
    _dropped_by_kinds,
    _element_is_concrete,
    _element_is_steel,
    _format_dropped_sample,
    _is_rsa_analysis_case,
    _record_applied_default,
)


def _is_linear_add_combo(combo_type: str) -> bool:
    return combo_type.strip().upper().replace("_", " ") == "LINEAR ADD"


def _expand_linear_combinations(inv_combos: Sequence[Any]) -> List[Tuple[str, Dict[str, float]]]:
    """Expand Linear Add ProgramCombinations (resolving nested Linear Add combo references) into pattern factors."""
    by_name = {c.name: c for c in inv_combos}

    def _resolve(name: str, visiting: Set[str]) -> Dict[str, float]:
        if name in visiting or name not in by_name:
            return {}
        visiting.add(name)
        out: Dict[str, float] = {}
        for term in by_name[name].terms:
            cname = str(term.case_name)
            sf = float(term.scale_factor)
            if abs(sf) <= _ZERO_TOL:
                continue
            sub = by_name[cname] if cname in by_name else None
            if sub is not None and _is_linear_add_combo(sub.combo_type):
                for sub_case, sub_sf in _resolve(cname, visiting).items():
                    prev = out[sub_case] if sub_case in out else 0.0
                    out[sub_case] = prev + sf * sub_sf
            else:
                prev = out[cname] if cname in out else 0.0
                out[cname] = prev + sf
        visiting.remove(name)
        return {k: v for k, v in out.items() if abs(v) > _ZERO_TOL}

    expanded: List[Tuple[str, Dict[str, float]]] = []
    for combo in inv_combos:
        if _is_linear_add_combo(combo.combo_type):
            expanded.append((combo.name, _resolve(combo.name, set())))
    return expanded


@dataclass(frozen=True)
class _SeismicParamResolution:
    sds: Optional[float]
    sds_source: str
    sds_from_prefs: bool
    sds_entries: List[Tuple[str, float]]
    rho: Optional[float]
    rho_source: str
    rho_from_prefs: bool
    rho_entries: List[Tuple[str, float]]
    sdc: Optional[str]


def _active_design_pref_materials(project: Project) -> Tuple[bool, bool]:
    """Return ``(use_concrete, use_steel)`` design preferences applicable to the model's elements."""
    model = project.model
    has_concrete = any(_element_is_concrete(model, el) for el in getattr(model, "elements", []) or []) or any(
        _element_is_concrete(model, sh) for sh in getattr(model, "shell_elements", []) or []
    )
    has_steel = any(_element_is_steel(model, el) for el in getattr(model, "elements", []) or []) or any(
        _element_is_steel(model, sh) for sh in getattr(model, "shell_elements", []) or []
    )
    if not has_concrete and not has_steel:
        return True, True
    return has_concrete, has_steel


def _group_distinct_param_values(entries: Sequence[Tuple[str, float]]) -> List[Tuple[float, List[str]]]:
    """Group ``(source, value)`` pairs by value within 1e-4, preserving source order."""
    groups: List[Tuple[float, List[str]]] = []
    for src, val in entries:
        matched = False
        for gval, gsources in groups:
            if abs(val - gval) <= 1e-4:
                if src not in gsources:
                    gsources.append(src)
                matched = True
                break
        if not matched:
            groups.append((val, [src]))
    return groups


def _collect_seismic_definition_params(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[Tuple[str, float]], List[Tuple[str, float]], Optional[str]]:
    criteria = getattr(project, "seismic_criteria", None)
    sds_entries: List[Tuple[str, float]] = []
    rho_entries: List[Tuple[str, float]] = []
    sdc: Optional[str] = None
    if criteria is not None:
        rc_or_ie_path = "risk_category" if criteria.risk_category is not None else "importance_factor"
        if (
            criteria.site is not None
            and criteria.site.s1 is not None
            and is_user_seismic_source(criteria, "site.sds", "site.sd1", "site.s1")
            and is_non_program_seismic_source(criteria, rc_or_ie_path)
        ):
            from struct_load import seismic_design_category

            sdc = seismic_design_category(criteria)
        if criteria.site is not None and is_user_seismic_source(criteria, "site.sds"):
            sds_entries.append(("model seismic criteria", float(criteria.site.sds)))
        for direction, sys_d in criteria.systems.items():
            if is_user_seismic_source(criteria, f"systems.{direction}.redundancy_factor"):
                rho_entries.append((f"model seismic criteria ({direction})", float(sys_d.redundancy_factor)))

    for lp in read_report.inventory.load_patterns:
        if lp.sds is not None:
            sds_entries.append((f"load pattern '{lp.name}'", float(lp.sds)))
        if lp.rho is not None:
            rho_entries.append((f"load pattern '{lp.name}'", float(lp.rho)))
        if sdc is None and lp.seismic_design_category:
            sdc = str(lp.seismic_design_category)

    seen_ac_names: Set[str] = set()
    for ac in read_report.inventory.analysis_cases:
        seen_ac_names.add(ac.name)
        if ac.sds is not None:
            sds_entries.append((f"analysis case '{ac.name}'", float(ac.sds)))

    for ac in getattr(project.model, "analysis_cases", []) or []:
        ac_id = str(getattr(ac, "id", ""))
        ac_sds = getattr(ac, "sds", None)
        if ac_sds is not None and ac_id and ac_id not in seen_ac_names:
            sds_entries.append((f"analysis case '{ac_id}'", float(ac_sds)))
    return sds_entries, rho_entries, sdc


def _collect_design_pref_seismic_params(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[Tuple[str, float]], List[Tuple[str, float]]]:
    pref_sds_entries: List[Tuple[str, float]] = []
    pref_rho_entries: List[Tuple[str, float]] = []
    prefs = read_report.inventory.design_preferences
    if prefs is None:
        return pref_sds_entries, pref_rho_entries

    use_concrete, use_steel = _active_design_pref_materials(project)
    if use_concrete:
        conc_src = f"concrete design preferences ({prefs.concrete_code})" if prefs.concrete_code else "concrete design preferences"
        if prefs.concrete_sds is not None:
            pref_sds_entries.append((conc_src, float(prefs.concrete_sds)))
        if prefs.concrete_rho is not None:
            pref_rho_entries.append((conc_src, float(prefs.concrete_rho)))
    if use_steel:
        steel_src = f"steel design preferences ({prefs.steel_code})" if prefs.steel_code else "steel design preferences"
        if prefs.steel_sds is not None:
            pref_sds_entries.append((steel_src, float(prefs.steel_sds)))
        if prefs.steel_rho is not None:
            pref_rho_entries.append((steel_src, float(prefs.steel_rho)))
    return pref_sds_entries, pref_rho_entries


def _extract_seismic_params(project: Project, read_report: ModelReadReport) -> _SeismicParamResolution:
    """Read stated S_DS, rho, and SDC from seismic definitions first, then design preferences."""
    seismic_sds_entries, seismic_rho_entries, sdc = _collect_seismic_definition_params(project, read_report)
    pref_sds_entries, pref_rho_entries = _collect_design_pref_seismic_params(project, read_report)

    if seismic_sds_entries:
        sds_source, sds = seismic_sds_entries[0]
        sds_from_prefs = False
    elif pref_sds_entries:
        sds_source, sds = pref_sds_entries[0]
        sds_from_prefs = True
    else:
        sds, sds_source, sds_from_prefs = None, "", False

    if seismic_rho_entries:
        rho_source, rho = seismic_rho_entries[0]
        rho_from_prefs = False
    elif pref_rho_entries:
        rho_source, rho = pref_rho_entries[0]
        rho_from_prefs = True
    else:
        rho, rho_source, rho_from_prefs = None, "", False

    return _SeismicParamResolution(
        sds=sds,
        sds_source=sds_source,
        sds_from_prefs=sds_from_prefs,
        sds_entries=seismic_sds_entries + pref_sds_entries,
        rho=rho,
        rho_source=rho_source,
        rho_from_prefs=rho_from_prefs,
        rho_entries=seismic_rho_entries + pref_rho_entries,
        sdc=sdc,
    )


def _design_prefs_auto_combos_state(read_report: ModelReadReport) -> Tuple[Optional[bool], str]:
    """Return ``(explicit_state, description)`` for CSI automatic design combination preferences (never assumed)."""
    prefs = read_report.inventory.design_preferences
    if prefs is None:
        return None, ""
    conc_auto = prefs.concrete_auto_combinations
    steel_auto = prefs.steel_auto_combinations
    enabled_parts: List[str] = []
    if conc_auto is True:
        enabled_parts.append(f"concrete ({prefs.concrete_code})" if prefs.concrete_code else "concrete")
    if steel_auto is True:
        enabled_parts.append(f"steel ({prefs.steel_code})" if prefs.steel_code else "steel")
    if enabled_parts:
        return True, " and ".join(enabled_parts)

    disabled_parts: List[str] = []
    if conc_auto is False:
        disabled_parts.append(f"concrete ({prefs.concrete_code})" if prefs.concrete_code else "concrete")
    if steel_auto is False:
        disabled_parts.append(f"steel ({prefs.steel_code})" if prefs.steel_code else "steel")
    if disabled_parts:
        return False, " and ".join(disabled_parts)
    return None, ""


def _resolve_mc08_tolerance(
    project: Project,
    combination_factor_tolerance: Optional[float],
    defaults_applied: Optional[List[AppliedDefault]],
) -> float:
    if combination_factor_tolerance is None:
        tol = float(defaults.COMBINATION_FACTOR_TOLERANCE.value)
        rec = defaults.COMBINATION_FACTOR_TOLERANCE.record(applies_to="MC08")
        _record_applied_default(project, rec, defaults_applied)
        return tol
    if (
        isinstance(combination_factor_tolerance, bool)
        or not isinstance(combination_factor_tolerance, (int, float))
        or not math.isfinite(float(combination_factor_tolerance))
        or float(combination_factor_tolerance) <= 0.0
    ):
        raise ValueError("combination_factor_tolerance for MC08 must be a finite positive number.")
    return float(combination_factor_tolerance)


def _check_mc08_no_combinations(
    read_report: ModelReadReport,
    dropped: Sequence[DroppedItem],
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    dropped_combos = _dropped_by_kinds(dropped, ("combination",))
    if dropped_combos:
        sample = _format_dropped_sample(dropped_combos)
        return (
            [],
            [
                NotChecked(
                    item="MC08",
                    reason=f"Load combinations were dropped on import and were not checked ({sample}).",
                )
            ],
        )
    auto_state, pref_desc = _design_prefs_auto_combos_state(read_report)
    if auto_state is True:
        msg = (
            f"No load combinations are defined in the model yet; {read_report.program} design preferences "
            f"({pref_desc}) create automatic code design combinations at design time."
        )
        sev = "info"
    elif auto_state is False:
        msg = (
            f"No load combinations are defined in the model and automatic design combinations are off in "
            f"{read_report.program} design preferences ({pref_desc})."
        )
        sev = "warning"
    else:
        msg = (
            "No load combinations are defined in the model; the program can create code combinations at "
            "design time, and the file does not state whether that option is on."
        )
        sev = "warning"
    return (
        [
            ModelCheckFinding(
                check_id="MC08",
                severity=sev,  # type: ignore[arg-type]
                objects=[],
                clause="ASCE 7-22 §2.3.1, §2.3.6",
                message=msg,
            )
        ],
        [],
    )


def _classify_mc08_patterns(inv_patterns: Sequence[Any]) -> Dict[str, List[str]]:
    buckets: Dict[str, List[str]] = {
        "dead": [],
        "live": [],
        "roof_live": [],
        "snow": [],
        "wind": [],
        "seismic": [],
        "unrecognized": [],
    }
    for lp in inv_patterns:
        if lp.program_type is None or not str(lp.program_type).strip():
            buckets["unrecognized"].append(lp.name)
            continue
        mapped, recognized = load_type_from_csi(lp.program_type)
        if not recognized:
            buckets["unrecognized"].append(lp.name)
        elif mapped in ("dead", "super_dead"):
            buckets["dead"].append(lp.name)
        elif mapped in ("live", "storage_live"):
            buckets["live"].append(lp.name)
        elif mapped in ("roof_live", "snow", "wind", "seismic"):
            buckets[mapped].append(lp.name)
    return buckets


def _select_mc08_seismic_ids(
    seismic_pat_names: Sequence[str],
    inv_cases: Sequence[Any],
    actual_linear: Sequence[Tuple[str, Dict[str, float]]],
) -> Tuple[List[str], List[str], List[str], Set[str]]:
    rsa_case_names = [ac.name for ac in inv_cases if _is_rsa_analysis_case(ac)]
    rsa_set = set(rsa_case_names)
    actual_case_refs = {cname for _n, vec in actual_linear for cname in vec}
    referenced_rsa = [rc for rc in rsa_case_names if rc in actual_case_refs]
    if seismic_pat_names and (
        any(sp in actual_case_refs for sp in seismic_pat_names) or not rsa_case_names
    ):
        primary_seismic_ids = list(seismic_pat_names)
        extra_rsa_ids = referenced_rsa
    else:
        primary_seismic_ids = list(rsa_case_names)
        extra_rsa_ids = []
    seismic_ids = list(dict.fromkeys(primary_seismic_ids + extra_rsa_ids))
    return primary_seismic_ids, extra_rsa_ids, seismic_ids, rsa_set


def _report_mc08_param_conflict_notes(seismic_params: _SeismicParamResolution) -> List[ModelCheckFinding]:
    """Report differing or preference-derived S_DS / rho values."""
    findings: List[ModelCheckFinding] = []
    stated_sds = seismic_params.sds
    stated_rho = seismic_params.rho

    # ASCE 7-22 §12.4.2.2 (p. 122; PDF p. 183): E_v = 0.2 * S_DS * D uses the S_DS from which seismic loads
    # are computed; report any mismatch against design preferences separately as a warning.
    sds_groups = _group_distinct_param_values(seismic_params.sds_entries)
    if len(sds_groups) > 1 and stated_sds is not None:
        summary = "; ".join(f"{val:g} ({', '.join(srcs)})" for val, srcs in sds_groups)
        findings.append(
            ModelCheckFinding(
                check_id="MC08",
                severity="warning",
                objects=[],
                clause="ASCE 7-22 §12.4.2.2",
                message=(
                    f"Model states differing S_DS values: {summary}. Combination factor checks use "
                    f"S_DS = {stated_sds:g} from {seismic_params.sds_source} (the value the seismic loads "
                    "are computed from)."
                ),
            )
        )
    rho_groups = _group_distinct_param_values(seismic_params.rho_entries)
    if len(rho_groups) > 1 and stated_rho is not None:
        summary = "; ".join(f"{val:g} ({', '.join(srcs)})" for val, srcs in rho_groups)
        findings.append(
            ModelCheckFinding(
                check_id="MC08",
                severity="warning",
                objects=[],
                clause="ASCE 7-22 §12.4.2",
                message=(
                    f"Model states differing rho values: {summary}. Combination factor checks use "
                    f"rho = {stated_rho:g} from {seismic_params.rho_source}."
                ),
            )
        )
    if seismic_params.sds_from_prefs and stated_sds is not None:
        findings.append(
            ModelCheckFinding(
                check_id="MC08",
                severity="info",
                objects=[],
                clause="ASCE 7-22 §2.3.6, §12.4.2.2",
                message=(
                    f"Seismic definitions do not state S_DS; MC08 uses S_DS = {stated_sds:g} from "
                    f"{seismic_params.sds_source}."
                ),
            )
        )
    if seismic_params.rho_from_prefs and stated_rho is not None:
        findings.append(
            ModelCheckFinding(
                check_id="MC08",
                severity="info",
                objects=[],
                clause="ASCE 7-22 §2.3.6, §12.4.2",
                message=(
                    f"Seismic definitions do not state rho; MC08 uses rho = {stated_rho:g} from "
                    f"{seismic_params.rho_source}."
                ),
            )
        )
    return findings


def _report_mc08_seismic_param_notes(
    seismic_params: _SeismicParamResolution,
    *,
    check_dead_in_seismic: bool,
    check_seismic_factor: bool,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    findings = _report_mc08_param_conflict_notes(seismic_params)
    not_checked: List[NotChecked] = []
    if not check_dead_in_seismic:
        not_checked.append(
            NotChecked(
                item="MC08 (vertical seismic effect Ev / S_DS)",
                reason=(
                    "Design spectral acceleration S_DS is not stated in the model; Dead load factors in ASCE 7-22 "
                    "§2.3.6 seismic combinations (1.2 + 0.2*S_DS and 0.9 - 0.2*S_DS) were compared by structure "
                    "and sign only."
                ),
            )
        )
    if not check_seismic_factor:
        not_checked.append(
            NotChecked(
                item="MC08 (redundancy factor rho)",
                reason=(
                    "Redundancy factor rho is not stated in the model; seismic load factors in ASCE 7-22 "
                    "§2.3.6 / §12.4.2 were compared by structure and sign only."
                ),
            )
        )
    return findings, not_checked


def _build_mc08_expected_combinations(
    buckets: Dict[str, List[str]],
    primary_seismic_ids: Sequence[str],
    extra_rsa_ids: Sequence[str],
    actual_linear: Sequence[Tuple[str, Dict[str, float]]],
    seismic_params: _SeismicParamResolution,
) -> List[Any]:
    dead_names = buckets["dead"]
    live_names = buckets["live"]
    roof_live_names = buckets["roof_live"]
    snow_names = buckets["snow"]
    wind_names = buckets["wind"]

    lr_opt = roof_live_names[0] if roof_live_names else None
    s_opt = snow_names[0] if snow_names else None
    w_x = wind_names[0] if len(wind_names) >= 1 else None
    w_y = wind_names[1] if len(wind_names) >= 2 else None
    s_x = primary_seismic_ids[0] if len(primary_seismic_ids) >= 1 else None
    s_y = primary_seismic_ids[1] if len(primary_seismic_ids) >= 2 else None
    orthogonal_seismic = bool(s_x and s_y and any(s_x in vec and s_y in vec for _n, vec in actual_linear))
    rho_arg = seismic_params.rho if seismic_params.rho is not None else 1.0
    vse_arg = "omit" if (seismic_params.sds is None and (seismic_params.sdc or "").upper() != "B") else None

    expected_combos = generate_asce7_combinations(
        dead_case_id=dead_names,
        live_case_id=live_names or None,
        wind_case_id=w_x,
        wind_y_case_id=w_y,
        roof_live_case_id=lr_opt,
        snow_case_id=s_opt,
        seismic_case_id=s_x,
        seismic_y_case_id=s_y,
        orthogonal_combinations=orthogonal_seismic,
        design_method="LRFD",
        sds=seismic_params.sds,
        rho=rho_arg,
        seismic_design_category=seismic_params.sdc,
        vertical_seismic_effect=vse_arg,
    )
    if extra_rsa_ids:
        rx = extra_rsa_ids[0]
        ry = extra_rsa_ids[1] if len(extra_rsa_ids) >= 2 else None
        orth_rsa = bool(rx and ry and any(rx in vec and ry in vec for _n, vec in actual_linear))
        rsa_expected = generate_asce7_combinations(
            dead_case_id=dead_names,
            live_case_id=live_names or None,
            snow_case_id=s_opt,
            seismic_case_id=rx,
            seismic_y_case_id=ry,
            orthogonal_combinations=orth_rsa,
            design_method="LRFD",
            sds=seismic_params.sds,
            rho=rho_arg,
            seismic_design_category=seismic_params.sdc,
            vertical_seismic_effect=vse_arg,
        )
        rsa_id_subset = set(extra_rsa_ids)
        for rc in rsa_expected:
            if any(str(f.load_case_id) in rsa_id_subset for f in rc.factors):
                expected_combos.append(rc)
    return expected_combos


def _mc08_structure_and_signs_match(
    actual_vec: Dict[str, float],
    exp_vec: Dict[str, float],
    rsa_set: Set[str],
) -> bool:
    if set(actual_vec.keys()) != set(exp_vec.keys()):
        return False
    for cid, ef in exp_vec.items():
        if cid in rsa_set:
            continue
        if (actual_vec[cid] > 0.0) != (ef > 0.0):
            return False
    return True


def _mc08_factors_match(
    actual_vec: Dict[str, float],
    exp_vec: Dict[str, float],
    *,
    tol: float,
    is_seismic_comb: bool,
    allow_reduced_live: bool,
    check_dead_in_seismic: bool,
    check_seismic_factor: bool,
    dead_set: Set[str],
    live_set: Set[str],
    seismic_id_set: Set[str],
    rsa_set: Set[str],
) -> bool:
    for cid, ef in exp_vec.items():
        af = actual_vec[cid]
        if is_seismic_comb and cid in dead_set:
            if check_dead_in_seismic:
                if abs(af - ef) > tol:
                    return False
            elif ef > 1.05:
                if af < 1.2 - tol:
                    return False
            elif af <= 0.0 or af > 0.9 + tol:
                return False
        elif is_seismic_comb and cid in seismic_id_set:
            if check_seismic_factor:
                cmp_val = abs(af) - abs(ef) if cid in rsa_set else af - ef
                if abs(cmp_val) > tol:
                    return False
        elif allow_reduced_live and cid in live_set and abs(ef - 1.0) <= 1e-6:
            if abs(af - 1.0) > tol and abs(af - 0.5) > tol:
                return False
        elif abs(af - ef) > tol:
            return False
    return True


def _evaluate_mc08_expected_combo(
    exp: Any,
    exp_vec: Dict[str, float],
    actual_linear: Sequence[Tuple[str, Dict[str, float]]],
    *,
    tol: float,
    rsa_set: Set[str],
    dead_set: Set[str],
    live_set: Set[str],
    seismic_id_set: Set[str],
    check_dead_in_seismic: bool,
    check_seismic_factor: bool,
    seismic_note: str,
    report_missing: bool,
) -> Optional[ModelCheckFinding]:
    def _fmt_vec(vec: Dict[str, float]) -> str:
        """'1.3 DEAD + 1 LIve - 1 EQx': the factored terms as an expression."""
        parts: List[str] = []
        for k, v in vec.items():
            sign = "-" if v < 0 else "+"
            parts.append(f"{v:g} {k}" if not parts else f"{sign} {abs(v):g} {k}")
        return " ".join(parts)

    is_seismic_comb = any(cid in seismic_id_set for cid in exp_vec)
    has_live_one = any(cid in live_set and abs(exp_vec[cid] - 1.0) <= 1e-6 for cid in exp_vec)
    allow_reduced_live = has_live_one and (
        is_seismic_comb or any(cid not in dead_set and cid not in live_set for cid in exp_vec)
    )
    struct_hits = [
        (cname, avec) for cname, avec in actual_linear if _mc08_structure_and_signs_match(avec, exp_vec, rsa_set)
    ]
    exact_hit = any(
        _mc08_factors_match(
            avec,
            exp_vec,
            tol=tol,
            is_seismic_comb=is_seismic_comb,
            allow_reduced_live=allow_reduced_live,
            check_dead_in_seismic=check_dead_in_seismic,
            check_seismic_factor=check_seismic_factor,
            dead_set=dead_set,
            live_set=live_set,
            seismic_id_set=seismic_id_set,
            rsa_set=rsa_set,
        )
        for _cn, avec in struct_hits
    )
    if exact_hit:
        return None
    note = seismic_note if is_seismic_comb else ""
    if struct_hits:
        cname, avec = struct_hits[0]
        return ModelCheckFinding(
            check_id="MC08",
            severity="warning",
            objects=[("combination", cname)],
            clause="ASCE 7-22 §2.3.1, §2.3.6, §12.4.2",
            message=(
                f"Combination '{cname}' matches the load types and signs of ASCE 7-22 combination "
                f"'{exp.name}' but differs in load factors (tolerance {tol:g}): found {_fmt_vec(avec)}; "
                f"expected {_fmt_vec(exp_vec)}.{note}"
            ),
        )
    if not report_missing:
        return None  # the read did not see every combination (check_mc08 lists it as not checked)
    return ModelCheckFinding(
        check_id="MC08",
        severity="warning",
        objects=[],
        clause="ASCE 7-22 §2.3.1, §2.3.6, §12.4.2",
        message=f"Missing ASCE 7-22 combination '{exp.name}' ({_fmt_vec(exp_vec)}) in program combinations.{note}",
    )


def _compare_mc08_combinations(
    expected_combos: Sequence[Any],
    actual_linear: Sequence[Tuple[str, Dict[str, float]]],
    *,
    tol: float,
    rsa_set: Set[str],
    dead_set: Set[str],
    live_set: Set[str],
    seismic_id_set: Set[str],
    check_dead_in_seismic: bool,
    check_seismic_factor: bool,
    seismic_note: str,
    report_missing: bool,
) -> List[ModelCheckFinding]:
    findings: List[ModelCheckFinding] = []
    seen_rsa_norm: Set[Tuple[Tuple[str, float], ...]] = set()
    for exp in expected_combos:
        exp_vec = {str(f.load_case_id): float(f.factor) for f in exp.factors if abs(float(f.factor)) > _ZERO_TOL}
        if not exp_vec:
            continue
        if any(cid in rsa_set for cid in exp_vec):
            norm_key = tuple(sorted((k, abs(v) if k in rsa_set else v) for k, v in exp_vec.items()))
            if norm_key in seen_rsa_norm:
                continue
            seen_rsa_norm.add(norm_key)
        finding = _evaluate_mc08_expected_combo(
            exp,
            exp_vec,
            actual_linear,
            tol=tol,
            rsa_set=rsa_set,
            dead_set=dead_set,
            live_set=live_set,
            seismic_id_set=seismic_id_set,
            check_dead_in_seismic=check_dead_in_seismic,
            check_seismic_factor=check_seismic_factor,
            seismic_note=seismic_note,
            report_missing=report_missing,
        )
        if finding is not None:
            findings.append(finding)
    return findings


def _gate_mc08_seismic(
    read_report: ModelReadReport, buckets: Dict[str, List[str]], not_checked: List[NotChecked],
) -> Tuple[Any, List[Any]]:
    """The code gate of the seismic combinations (RESULTS_QUESTIONS_PLAN.md §7 Q4) and the analysis cases MC08 uses:
    where a stated seismic code is not ASCE 7-22, the seismic patterns and response spectrum cases are left out (the
    other combinations are still checked) and the reason is listed."""
    gate = model_seismic_gate(read_report.inventory)
    inv_cases = list(read_report.inventory.analysis_cases)
    if gate.runs:
        return gate, inv_cases
    if buckets["seismic"] or any(_is_rsa_analysis_case(ac) for ac in inv_cases):
        not_checked.append(NotChecked(item="MC08 (seismic combinations)", reason=(
            gate.reason[0].upper() + gate.reason[1:] + ". The combinations without seismic load were checked.")))
    buckets["seismic"] = []
    return gate, [ac for ac in inv_cases if not _is_rsa_analysis_case(ac)]


def _combinations_not_seen(inv_combos: Sequence[Any], dropped: Sequence[DroppedItem]) -> List[DroppedItem]:
    """Dropped combination items that name no combination of the inventory: combinations the read did not see (the
    generated combinations of an ETABS .e2k read). A missing combination is then not reported (rule 8 of
    MODEL_CHECK_PLAN.md §2)."""
    inv_names = {c.name for c in inv_combos}
    return [d for d in _dropped_by_kinds(dropped, ("combination",)) if not set(d.object_ids) & inv_names]


def _missing_not_checked(unseen: Sequence[DroppedItem]) -> NotChecked:
    return NotChecked(item="MC08 (missing combinations)", reason=(
        "The read could not see every combination of the model, so whether ASCE 7-22 combinations are missing was "
        f"not checked; the combinations it read were checked ({_format_dropped_sample(unseen)}: {unseen[0].reason})"))


def check_mc08(
    project: Project,
    read_report: ModelReadReport,
    *,
    combination_factor_tolerance: Optional[float] = None,
    defaults_applied: Optional[List[AppliedDefault]] = None,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC08 — ASCE 7-22 load combinations check from ``read_report.inventory``.
    """
    # ASCE 7-22 §2.3.1 (p. 7; PDF p. 68), §2.3.6 (p. 8; PDF p. 69), §12.4.2 (pp. 121-122; PDF pp. 182-183).
    tol = _resolve_mc08_tolerance(project, combination_factor_tolerance, defaults_applied)
    dropped = read_report.dropped_items
    dropped_lp = _dropped_by_kinds(dropped, ("load_pattern",))
    if dropped_lp:
        sample = _format_dropped_sample(dropped_lp)
        return [], [NotChecked(item="MC08", reason=f"Load pattern(s) were dropped on import, so load combination coverage cannot be verified ({sample}).")]

    inv_patterns = read_report.inventory.load_patterns
    inv_combos = read_report.inventory.combinations
    if not inv_patterns:
        return [], []
    if not inv_combos:
        return _check_mc08_no_combinations(read_report, dropped)

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    unseen = _combinations_not_seen(inv_combos, dropped)
    buckets = _classify_mc08_patterns(inv_patterns)
    if buckets["unrecognized"]:
        not_checked.append(
            NotChecked(
                item="MC08 (unrecognized load patterns)",
                objects=[("load_pattern", name) for name in buckets["unrecognized"]],
                reason=(
                    "The load patterns have unrecognized program types and were not included in the expected "
                    "ASCE 7-22 combinations."
                ),
            )
        )
    if not buckets["dead"]:
        not_checked.append(NotChecked(item="MC08", reason="No recognized dead load pattern exists in inventory to evaluate ASCE 7-22 combinations."))
        return findings, not_checked

    actual_linear = _expand_linear_combinations(inv_combos)
    gate, inv_cases = _gate_mc08_seismic(read_report, buckets, not_checked)
    primary_seismic_ids, extra_rsa_ids, seismic_ids, rsa_set = _select_mc08_seismic_ids(
        buckets["seismic"], inv_cases, actual_linear
    )
    seismic_params = _extract_seismic_params(project, read_report)
    check_dead_in_seismic = seismic_params.sds is not None
    check_seismic_factor = seismic_params.rho is not None
    if seismic_ids:
        note_findings, note_nc = _report_mc08_seismic_param_notes(
            seismic_params, check_dead_in_seismic=check_dead_in_seismic, check_seismic_factor=check_seismic_factor
        )
        findings.extend(note_findings)
        not_checked.extend(note_nc)

    expected_combos = _build_mc08_expected_combinations(
        buckets, primary_seismic_ids, extra_rsa_ids, actual_linear, seismic_params
    )
    findings.extend(
        _compare_mc08_combinations(
            expected_combos,
            actual_linear,
            tol=tol,
            rsa_set=rsa_set,
            dead_set=set(buckets["dead"]),
            live_set=set(buckets["live"]),
            seismic_id_set=set(seismic_ids),
            check_dead_in_seismic=check_dead_in_seismic,
            check_seismic_factor=check_seismic_factor,
            seismic_note=gate.note,
            report_missing=not unseen,
        )
    )
    if unseen:
        not_checked.append(_missing_not_checked(unseen))
    return findings, not_checked
