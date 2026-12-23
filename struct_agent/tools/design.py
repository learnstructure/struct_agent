"""
Design tools.

These wrap ``aci318`` through its struct_core adapter. The agent does not
perform ACI 318 calculations itself.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import defaults
from ..validation.design import validate_design
from .base import AgentError, ToolResult
from .design_bars import bar_coating_setting
from .design_beams import beam_support_moment_setting
from .design_deflection import (
    DEFLECTION_COLUMNS,
    DEFLECTION_LEVEL_COLUMNS,
    deflection_entry,
    deflection_settings,
    deflection_summary,
)
from .model_state import is_current
from ..unit_text import unit_label
from .units_input import check_realistic


class _ServiceKeys(dict):
    """Pattern to result keys, with the synthetic spectral patterns identified explicitly."""

    def __init__(self, model: Any, referenced_rsa_ids: tuple[str, ...]):
        super().__init__()
        self.model = model
        self.referenced_rsa_ids = tuple(referenced_rsa_ids)
        self.spectral: set[str] = set()
        self.dynamic: set[str] = set()

    def matches_run(self, pattern: Any, source: Any) -> bool:
        if self[pattern] not in self.dynamic:
            return source.run_kind == "static" and source.result_type == "case"
        return (
            source.run_kind == "dynamic"
            and source.result_type == "rsa"
            and source.paired_case_id is None
            and str(source.stored_case_id) == str(self[pattern])
        )


def service_result_keys(project: Any, referenced_rsa_ids: tuple[str, ...] = ()) -> _ServiceKeys:
    """Build the complete ASD model from static pattern results and stored RSA case results (C32).

    Static patterns (D, L, F, W, S, Lr) always read their own static pattern results. Partition weight is mass
    only. When ``referenced_rsa_ids`` is non-empty, static ELF seismic patterns are excluded and the named
    stored ``ResponseSpectrumAnalysis`` cases supply the spectral directions.
    """
    from struct_core import LoadPattern
    from struct_load import pattern_carries_loads

    rsa_ids = tuple(dict.fromkeys(str(cid) for cid in referenced_rsa_ids))
    rsa = bool(rsa_ids)
    model = project.model.model_copy(deep=True)
    model.load_combinations = []
    model.analysis_cases = []
    model.load_patterns = [lc for lc in model.load_patterns if pattern_carries_loads(lc)
                        and lc.load_type != "partition" and not (rsa and lc.load_type == "seismic")]
    keys = _ServiceKeys(model, rsa_ids)
    for lc in model.load_patterns:
        keys[lc.id] = lc.id
    if rsa:
        ac_by_id = {
            str(ac.id): ac for ac in (getattr(project.model, "analysis_cases", None) or [])
            if getattr(ac, "type", None) == "response_spectrum"
        }
        expanded: list[str] = []
        for cid in rsa_ids:
            if cid not in expanded:
                expanded.append(cid)
            ac = ac_by_id.get(cid)
            if ac is None:
                raise ValueError(f"Referenced response spectrum case {cid!r} is not defined in model.analysis_cases.")
            pair_id = getattr(ac, "paired_case_id", None)
            if pair_id is not None and str(pair_id) not in expanded:
                expanded.append(str(pair_id))
        seen_dirs: set[str] = set()
        for cid in expanded:
            ac = ac_by_id.get(cid)
            if ac is None:
                raise ValueError(f"Referenced response spectrum case {cid!r} is not defined in model.analysis_cases.")
            direction = ac.direction
            if direction in seen_dirs:
                continue
            seen_dirs.add(direction)
            placeholder = f"EQ_{direction.upper()}_RSA"
            if placeholder in keys:
                raise ValueError(f"RSA direction {direction} conflicts with pattern {placeholder}.")
            model.load_patterns.append(LoadPattern(id=placeholder, load_type="seismic", direction=direction))
            keys[placeholder] = cid
            keys.spectral.add(placeholder)
            keys.dynamic.add(cid)
    return keys


def _missing_sources(project: Any, keys: _ServiceKeys) -> list[str]:
    from .model_state import model_fingerprints

    fingerprints = model_fingerprints(project)
    missing = set()
    for pattern, key in keys.items():
        source = project.analysis_results.get(key)
        if (source is None or not keys.matches_run(pattern, source)
                or not is_current(project, source, fingerprints)):
            missing.add(str(key))
    return sorted(missing)


def _service_results(project: Any, keys: _ServiceKeys) -> tuple[list, set[str]]:
    """Service-level results for the footing bearing check (ACI 318-25 R13.2.6.1): the ASCE 7-22 §2.4 (ASD)
    combinations superposed from the stored load-pattern results under ``keys`` (``service_result_keys``). A
    response-spectrum direction (sign-less, with its support reactions) enters as +-0.7|E| on each reaction component
    independently: one result adds it to every component, a second subtracts it from the vertical reaction (the least
    axial load with the largest moment). Return the results and the keys actually superposed
    after _missing_sources has verified the full set."""
    from struct_core.analysis_result.superposition import superpose_results
    from struct_load import LoadGenerator

    model = keys.model
    criteria = project.seismic_criteria
    if criteria is not None:
        for d, sys_obj in criteria.systems.items():
            if sys_obj.redundancy_factor is None:
                raise ValueError(
                    f"redundancy_factor (rho) for direction '{d}' on Project.seismic_criteria is missing "
                    "(ASCE 7-22 §12.3.4)."
                )
    sources = {cid: project.analysis_results[key] for cid, key in keys.items()}
    from .analysis import _dead_and_live_ids
    dead_ids, _ = _dead_and_live_ids(model)
    if not dead_ids:
        return [], set()
    gen_kwargs: dict[str, Any] = {"design_method": "ASD"}
    from .loads import _has_eccentric_seismic_cases

    if _has_eccentric_seismic_cases(model):
        gen_kwargs["include_eccentric_seismic"] = True
    service_proj = project.model_copy(update={"model": model})
    combinations = LoadGenerator(units=project.units).generate_combinations(
        service_proj, **gen_kwargs)
    results = []
    used = set()
    for combination in combinations:
        factors = {f.case_id: f.factor for f in combination.factors}
        spectral_ids = [c for c in factors if c in keys.spectral]
        if any(factors[c] < 0 for c in spectral_ids):
            continue
        used.update(str(keys[c]) for c in factors)
        sup = superpose_results(case_results=sources, factors=factors, output_case_id=combination.id,
                                spectral_case_ids=spectral_ids)
        results.append(sup)
        if spectral_ids:
            vert = "fz" if getattr(getattr(project, "model", None), "dimension", "") == "3D" or any(abs(n.z) > 1e-9 for n in project.model.nodes) else "fy"
            results.append(_least_axial(sup, sources, factors, spectral_ids, vert))
    return results, used


def _least_axial(combined: Any, sources: dict, factors: dict, spectral_ids: list, vertical: str) -> Any:
    """``combined`` (gravity +|E| on every component) with the vertical reaction G - |0.7 E| instead."""
    out = combined.model_copy(deep=True)
    out.analysis_case_id = f"{combined.analysis_case_id}_least_axial"
    for nid, nr in out.node_results.items():
        if nr.reaction is None:
            continue
        static = sum(f * getattr(_reaction(sources[c], nid), vertical, 0.0)
                     for c, f in factors.items() if c not in spectral_ids and _reaction(sources[c], nid) is not None)
        peak = sum(abs(f * getattr(_reaction(sources[c], nid), vertical, 0.0))
                   for c, f in factors.items() if c in spectral_ids and _reaction(sources[c], nid) is not None)
        setattr(nr.reaction, vertical, static - peak if static >= 0.0 else static + peak)
    return out


def _reaction(result: Any, node_id: Any) -> Any:
    nr = result.node_results.get(node_id) or result.node_results.get(str(node_id))
    return getattr(nr, "reaction", None)


def _repeat_spectrum(model: Any, rsa_ids: tuple[str, ...]) -> str:
    cases = {str(case.id): case for case in model.analysis_cases if case.type == "response_spectrum"}
    calls = []
    covered = set()
    for cid in rsa_ids:
        if cid in covered:
            continue
        case = cases[cid]
        if case.paired_case_id is None:
            calls.append(f"run_response_spectrum(analysis_case_id={cid!r})")
            continue
        pair = str(case.paired_case_id)
        x, y = (cid, pair) if case.direction == "x" else (pair, cid)
        calls.append(f"run_response_spectrum(analysis_case_id={x!r}, paired_case_id={y!r})")
        covered.update((x, y))
    return " and ".join(calls)


def run_design(
    project: Any,
    *,
    design_case_id: str,
    design_code: str = defaults.DESIGN_CODE,
    combination_ids: Optional[List[str]] = None,
    allowable_bearing_pressure: Optional[float] = None,
    footing_cover: Optional[float] = None,
    soil_depth: Optional[float] = None,
    soil_unit_weight: Optional[float] = None,
) -> ToolResult:
    """
    Design all eligible LRFD strength combinations unless the project or call selects a subset.
    Per-call IDs take precedence. Missing or stale sources block the entire run.

    Members are designed with the materials and cover of their sections. Isolated footings under the supported
    columns are sized and designed: stable and within ``allowable_bearing_pressure`` (the net allowable soil
    pressure under service loads, strictly in the model pressure unit; default 150 kPa, marked preliminary) under
    the service-level reactions (ASCE 7-22 §2.4 combinations), and strong enough for the factored ones, with
    ``footing_cover`` (model length unit; default 3 in). The vertical load includes the footing's own weight and
    ``soil_depth`` (model length unit; default 0.5 m) of soil of ``soil_unit_weight`` (model weight density unit;
    default 18 kN/m^3) above it. The defaults used are reported and recorded on the design result. Footings count
    toward the governing demand/capacity ratio.

    Beam deflections are checked with the first-order results of the gravity load patterns (ACI 318-25 §24.2) and the
    settings of ``Project.design_preferences`` (``set_deflection_preferences``); a setting that is not stated takes its
    reported default. The beam moments at the supports are those at the joint centers or at the faces of the supports
    (ACI 318-25 §9.4.2.1), as ``set_beam_support_moment`` states, with a reported default.

    The result is stored on the project under ``design_case_id`` and
    :func:`validate_design` is run immediately so the agent never sees
    an unvalidated design.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "run_design",
            AgentError(
                error_type="missing_input",
                message="No Project supplied to run_design.",
            ),
        )

    from .design_selection import check_selected_design

    check = check_selected_design(project, combination_ids)
    if check.error is not None:
        return ToolResult.failure("run_design", check.error)
    res = check.envelope
    recorded_combo_ids = list(check.combination_ids)
    analysis_basis = {"stiffness_basis": check.stiffness_basis, "moment_magnified": res.moment_magnified}
    basis_warnings = list(check.stiffness_warnings)
    if check.unreferenced_rsa_case_ids:
        basis_warnings.append(
            "Design combinations omit current response spectrum cases: "
            + ", ".join(check.unreferenced_rsa_case_ids)
        )

    try:
        from aci318.adapters import BeamDeflectionInputs, design_from_core  # local import
    except Exception as exc:  # pragma: no cover - environment guard
        return ToolResult.failure(
            "run_design",
            AgentError(
                error_type="dependency_error",
                message=f"aci318 adapters are unavailable: {exc}",
                possible_causes=["aci318 is not installed in the active environment"],
            ),
        )

    # Foundation inputs: the given values, else the defaults (recorded)
    units = project.units
    applied = []
    try:
        check_realistic("allowable_bearing_pressure", allowable_bearing_pressure, units)
        check_realistic("footing_cover", footing_cover, units)
        check_realistic("soil_depth", soil_depth, units)
        check_realistic("soil_unit_weight", soil_unit_weight, units)
    except ValueError as exc:
        return ToolResult.failure("run_design", AgentError(error_type="invalid_input", message=str(exc)))
    if allowable_bearing_pressure is None:
        allowable_bearing_pressure = defaults.ALLOWABLE_BEARING_PRESSURE.in_units(units)
        applied.append(defaults.ALLOWABLE_BEARING_PRESSURE.record(model_units=units))
    if footing_cover is None:
        footing_cover = defaults.FOOTING_COVER.in_units(units)
        applied.append(defaults.FOOTING_COVER.record(model_units=units))
    if soil_depth is None:
        soil_depth = defaults.SOIL_DEPTH.in_units(units)
        applied.append(defaults.SOIL_DEPTH.record(model_units=units))
    if soil_unit_weight is None:
        soil_unit_weight = defaults.SOIL_UNIT_WEIGHT.in_units(units)
        applied.append(defaults.SOIL_UNIT_WEIGHT.record(model_units=units))
    service, used, missing, reason = _footing_service(project, check.referenced_rsa_case_ids)
    deflection, deflection_defaults = deflection_settings(project)
    support_moment, support_moment_defaults = beam_support_moment_setting(project)
    coating, coating_defaults = bar_coating_setting(project)

    try:
        design_res, detail_res = design_from_core(
            project,
            analysis_result=res,
            design_code=design_code,
            allowable_bearing_pressure=allowable_bearing_pressure if service else None,
            footing_cover=footing_cover if service else None,
            service_analysis_results=service or None,
            soil_depth=soil_depth if service else None,
            soil_unit_weight=soil_unit_weight if service else None,
            deflection_inputs=BeamDeflectionInputs(case_results=check.service_cases, **deflection),
            beam_support_moment=support_moment,
            bar_coating=coating,
        )
    except Exception as exc:
        return ToolResult.failure(
            "run_design",
            AgentError(
                error_type="design_failure",
                message=f"aci318 design_from_core raised: {exc}",
                possible_causes=[
                    "A section lacks its concrete (f'c), rebar materials or cover: set them with modify_project",
                    "Analysis result has no element internal forces",
                    "Section schema is missing required dimensions",
                ],
            ),
        )

    from struct_core import AnalysisStamp
    from .model_state import design_fingerprint
    fp = design_fingerprint(project)
    design_res.design_combination_ids = recorded_combo_ids
    design_res.selection_source = check.selection_source
    design_res.unreferenced_rsa_case_ids = list(check.unreferenced_rsa_case_ids)
    all_stamp_keys = sorted(used.union(check.source_keys))
    for result in (design_res, detail_res):
        result.model_fingerprint = fp
        result.source_analysis_stamps = {
            key: AnalysisStamp.model_validate(project.analysis_results[key], from_attributes=True)
            for key in all_stamp_keys
        }

    if design_res.inputs is not None:
        model_defaults = list(getattr(project, "defaults_applied", None) or [])
        foundation_defaults = applied if service else []
        seen_defaults = set()
        merged_defaults = []
        for d in model_defaults + foundation_defaults + support_moment_defaults + coating_defaults + deflection_defaults:
            key = (d.name, d.applies_to)
            if key not in seen_defaults:
                seen_defaults.add(key)
                merged_defaults.append(d)
        design_res.inputs.defaults_applied = merged_defaults
    from struct_core import FoundationCheckSummary

    if reason is not None:
        design_res.notes.append(reason)
    stats = _footing_summary(design_res)
    summary = FoundationCheckSummary(
        status="checked" if service else "skipped" if reason else "not_applicable",
        service_source_keys=sorted(used), missing_source_keys=missing, reason=reason,
        n_footings=stats["n_footings"], governing_footing=stats.get("governing_footing"),
        governing_footing_dcr=stats.get("governing_footing_dcr"),
    )
    design_res.foundations = summary
    project.design_results[design_case_id] = design_res
    project.detailing_results[design_case_id] = detail_res
    foundations = {"designed": bool(service), "not_checked": reason is not None, **summary.model_dump()}
    if service:
        foundations.update(
            allowable_bearing_pressure=allowable_bearing_pressure, pressure_unit=unit_label(units, "pressure"),
            footing_cover=footing_cover, soil_depth=soil_depth, soil_unit_weight=soil_unit_weight,
            weight_density_unit=unit_label(units, "weight_density"),
            defaults_applied=[d.model_dump() for d in applied], **stats,
        )

    validation = validate_design(design_res, detail_res)
    if not validation.ok:
        return ToolResult.failure(
            "run_design",
            AgentError(
                error_type="design_failure",
                message="Design completed but produced no element results.",
                possible_causes=validation.error.possible_causes if validation.error else [],
            ),
            data={"design_case_id": design_case_id},
        )

    return ToolResult.success(
        "run_design",
        data={
            "design_case_id": design_case_id,
            "design_code": design_code,
            "selection_source": check.selection_source,
            "unreferenced_rsa_case_ids": list(check.unreferenced_rsa_case_ids),
            "design_combination_ids": recorded_combo_ids,
            **governing_frame_summary(design_res),
            "n_element_results": len(design_res.element_results),
            "n_detailing_results": len(detail_res.element_results),
            "foundations": foundations,
            "beam_support_moment": {"option": support_moment,
                                    "defaults_applied": [d.model_dump() for d in support_moment_defaults]},
            "bar_coating": {"option": coating, "defaults_applied": [d.model_dump() for d in coating_defaults]},
            "deflection": deflection_summary(design_res, deflection, deflection_defaults),
            "analysis_basis": analysis_basis,
            **({"warnings": basis_warnings} if basis_warnings else {}),
        },
        next_suggested_stage="DESIGN_COMPLETE",
    )


def _footing_service(project: Any, referenced_rsa_ids: tuple[str, ...] = ()) -> tuple[list, set[str], list[str], Optional[str]]:
    """Withhold the whole bearing check on any gap. ACI 318-25 R13.2.6.1 and §13.3.1.1
    (pp. 208, 211–212), ASCE 7-22 §§2.4.1 and 2.4.5 (pp. 8–9)."""
    if not project.model.supports:
        return [], set(), [], None
    try:
        keys = service_result_keys(project, referenced_rsa_ids)
        reason = _footings_not_checked(keys.model)
        missing = _missing_sources(project, keys)
        if missing:
            calls = []
            if set(missing) - keys.dynamic:
                calls.append("run_analysis")
            dyn_missing = tuple(sorted(keys.dynamic.intersection(missing)))
            if dyn_missing:
                calls.append(_repeat_spectrum(project.model, dyn_missing))
            gap = f"Missing or stale service results {', '.join(missing)}. Repeat {' and '.join(calls)}."
            reason = f"{reason} {gap}" if reason else f"Footings not checked: {gap}"
        if reason:
            return [], set(), missing, reason
        service, used = _service_results(project, keys)
    except ValueError as exc:
        return [], set(), [], f"Footings not checked: {exc}"
    if not service:
        return [], set(), [], "Footings not checked: ASCE 7-22 §2.4 requires a loaded dead pattern."
    return service, used, [], None


def _footings_not_checked(model: Any) -> Optional[str]:
    from struct_load import check_generated_combination_types

    try:
        check_generated_combination_types(model)
    except ValueError as exc:
        return f"Footings not checked: {exc}"
    return None


def _footing_summary(design_res: Any) -> dict[str, Any]:
    """Number of footings, the governing one, and the checks that fail (with their structured fields)."""
    footings = {eid: r for eid, r in design_res.element_results.items() if getattr(r, "member_type", None) == "footing"}
    if not footings:
        return {"n_footings": 0}
    gov_id, gov = max(footings.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
    failing = []
    for eid, r in footings.items():
        checks = [("footing_flexure", "flexure", r.flexure), ("footing_shear", "shear", r.shear)] + [
            (c.limit_state, c.description, c) for c in (r.code_checks or [])
        ]
        for limit_state, name, chk in checks:
            if chk is not None and float(getattr(chk, "dcr", 0.0) or 0.0) > 1.0:
                msgs = [m for m in (getattr(chk, "messages", None) or []) if m][:2]
                chk_remedy = getattr(chk, "remedy", None)
                if chk_remedy is None and limit_state == r.governing_limit_state:
                    chk_remedy = getattr(r, "remedy", None)
                failing.append({
                    "footing": str(eid),
                    "check": name,
                    "limit_state": limit_state,
                    "dcr": round(float(chk.dcr), 3),
                    "remedy": chk_remedy.model_dump() if chk_remedy is not None else None,
                    "messages": msgs,
                })
    return {"n_footings": len(footings), "governing_footing": str(gov_id),
            "governing_footing_dcr": round(float(gov.governing_dcr or 0.0), 3), "failing_footing_checks": failing[:10]}


def _remedy_dict(remedy: Any) -> Optional[dict[str, Any]]:
    return None if remedy is None else remedy.model_dump()


def _member_governing(r: Any) -> tuple[Optional[str], Optional[dict[str, Any]]]:
    """Read (governing_limit_state, remedy_dict) strictly from the member result's structured fields."""
    return getattr(r, "governing_limit_state", None), _remedy_dict(getattr(r, "remedy", None))


def governing_frame_summary(design_res: Any) -> dict[str, Any]:
    """Governing demand-capacity summary of the structure: beams, columns, and frame-level checks; a footing that
    fails governs too (``foundation_governing_dcr`` reports the footings in any case), and ``passed`` requires every
    footing to pass. Reads stable ``limit_state`` and ``remedy`` from the structured result fields."""
    frame = {
        eid: r for eid, r in design_res.element_results.items()
        if getattr(r, "member_type", None) in ("beam", "column")
    }
    footings = [
        float(r.governing_dcr or 0.0) for r in design_res.element_results.values()
        if getattr(r, "member_type", None) == "footing"
    ]
    torsion_report = getattr(design_res, "torsion_report", None)
    procedural_findings = [
        {"clause": f.clause, "status": f.status, "message": f.message}
        for f in (getattr(torsion_report, "findings", None) or [])
        if getattr(f, "status", None) != "pass"
    ]
    notes = list(getattr(design_res, "notes", None) or [])
    system_checks_raw = list(getattr(design_res, "system_checks", None) or [])
    failing_system_checks = [
        {
            "clause": c.clause,
            "limit_state": getattr(c, "limit_state", None),
            "description": c.description,
            "dcr": round(float(c.dcr), 4) if c.dcr is not None else None,
            "remedy": _remedy_dict(getattr(c, "remedy", None)),
            "messages": list(c.messages or []),
        }
        for c in system_checks_raw if not getattr(c, "passed", True)
    ]
    summary: dict[str, Any] = {
        "governing_dcr": None,
        "passed": False,
        "governing_member_id": None,
        "governing_member_type": None,
        "governing_limit_state": None,
        "governing_remedy": None,
        "dcr_flexure": None,
        "dcr_shear": None,
        "foundation_governing_dcr": max(footings) if footings else None,
        "procedural_findings": procedural_findings,
        "failing_system_checks": failing_system_checks,
        "not_checked": [n.model_dump(exclude_defaults=True) for n in design_res.not_checked],
        "notes": notes,
    }
    if not frame and not footings:
        return summary

    all_elem_passed = all(getattr(r, "passed", True) for r in design_res.element_results.values())
    system_checks = list(getattr(design_res, "system_checks", None) or [])
    all_sys_passed = all(getattr(c, "passed", True) for c in system_checks)
    torsion_ok = not bool(getattr(torsion_report, "has_failing_findings", False))
    footing_ok = (max(footings) <= 1.0) if footings else True

    footing_results = {eid: r for eid, r in design_res.element_results.items()
                       if getattr(r, "member_type", None) == "footing"}

    if not frame:
        ftg_id, ftg = max(footing_results.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
        state, remedy = _member_governing(ftg)
        passed = footing_ok and all_elem_passed and all_sys_passed and torsion_ok
        summary.update(
            governing_dcr=float(ftg.governing_dcr or 0.0),
            passed=passed,
            governing_member_id=str(ftg_id),
            governing_member_type="footing",
            governing_limit_state=state,
            governing_remedy=None if passed else remedy,
        )
        return summary

    gov_id, gov = max(frame.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
    dcr_flex = float(gov.flexure.dcr) if gov.flexure is not None else 0.0
    dcr_shear = float(gov.shear.dcr) if gov.shear is not None else 0.0
    state, remedy = _member_governing(gov)
    governing = float(gov.governing_dcr or 0.0)
    member_id, member_type = str(gov_id), gov.member_type
    # Frame-level checks (joints, slenderness limits, story drift, stability) may govern
    dcr_system_checks = [c for c in system_checks if c.dcr is not None]
    if dcr_system_checks:
        worst = max(dcr_system_checks, key=lambda c: float(c.dcr))
        if float(worst.dcr) > governing:
            governing = float(worst.dcr)
            state = getattr(worst, "limit_state", None)
            remedy = _remedy_dict(getattr(worst, "remedy", None))
            member_id, member_type = None, "frame"
    # A footing is sized to pass, so its ratio is near 1.0 by construction and says nothing about the frame; it
    # governs only when it fails (no isolated footing within the sizer's range is stable, within the allowable
    # pressure, and strong enough), which then makes the design non-compliant
    if footing_results:
        ftg_id, ftg = max(footing_results.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
        if float(ftg.governing_dcr or 0.0) > max(governing, 1.0):
            governing = float(ftg.governing_dcr)
            state, remedy = _member_governing(ftg)
            member_id, member_type = str(ftg_id), "footing"
    passed = governing <= 1.0 and footing_ok and all_elem_passed and all_sys_passed and torsion_ok
    if not passed and remedy is None:
        remedy = _remedy_dict(getattr(design_res, "governing_remedy", None))
    d_units = getattr(design_res, "units", None)
    summary.update(
        governing_dcr=governing,
        passed=passed,
        governing_member_id=member_id,
        governing_member_type=member_type,
        governing_limit_state=state,
        governing_remedy=None if passed else remedy,
        dcr_flexure=dcr_flex,
        dcr_shear=dcr_shear,
        n_system_checks=len(system_checks),
        units=d_units.short_label if hasattr(d_units, "short_label") else str(d_units) if d_units else None,
    )
    return summary


# One row per location and face, so that 50 beams stay within the size limit of a tool result
FLEXURE_COLUMNS = ("location", "face", "joint_distance", "required_steel_area", "provided_steel_area", "mu", "phi_mn", "dcr",
                   "passed")


def _beam_flexure_rows(entries: Any) -> list[list[Any]]:
    """Top and bottom steel of a beam at its start, in its span and at its end (``FLEXURE_COLUMNS``), in the units of
    the design result."""
    return [
        [e.location, e.face, None if e.joint_distance is None else round(e.joint_distance, 2),
         round(e.required_steel_area, 3), round(e.provided_steel_area, 3), round(e.mu, 1), round(e.phi_mn, 1),
         round(e.dcr, 3), e.passed]
        for e in entries
    ]


# The checks of the anchorage of the bars of a member
BAR_LENGTH_LIMIT_STATES = ("development", "lap_splice")
BAR_LENGTH_COLUMNS = ("limit_state", "required", "available", "dcr", "passed", "failing_check")


def _bar_length_rows(checks: Any) -> list[list[Any]]:
    """The development and lap splice checks of a member (``BAR_LENGTH_COLUMNS``), in the units of the design result. Only
    a check that fails has its description and clause, so that 50 members stay within the size limit of a tool result."""
    return [[c.limit_state, round(c.demand, 2), round(c.capacity, 2), round(c.dcr, 3), c.passed,
             None if c.passed else f"{c.description} ({c.clause})"]
            for c in checks if c.limit_state in BAR_LENGTH_LIMIT_STATES]


# One row per bar group and place; a hook has its tail and bend, a lap splice its class and its lower end
ANCHORAGE_COLUMNS = ("mark", "location", "kind", "required_length", "available_length", "ratio", "clause", "factors",
                     "tail_length", "bend_diameter", "splice_class", "splice_start")


def _anchorage_rows(entries: Any) -> list[list[Any]]:
    """The anchorage of the bars of a member (``ANCHORAGE_COLUMNS``), in the units of the detailing result."""
    return [[None if value is None else round(value, 3) if isinstance(value, float) else value
             for value in (getattr(e, name) for name in ANCHORAGE_COLUMNS)] for e in entries]


def _beam_bar_rows(layout: Any) -> list[dict[str, Any]]:
    """Longitudinal bars of a beam with their positions from its start node, in the units of the detailing result."""
    return [
        {"mark": b.mark, "face": face, "bar_size": b.size, "quantity": b.count, "start": b.start, "end": b.end,
         "through_start": b.through_start, "through_end": b.through_end,
         **{name: value for name, value in (("start_cutoff", b.start_cutoff), ("end_cutoff", b.end_cutoff)) if value}}
        for face, layers in (("top", layout.top_layers), ("bottom", layout.bottom_layers))
        for layer in layers for b in layer.bars if b.start is not None
    ]


def inspect_design_results(
    project: Any,
    design_case_id: str,
    element_ids: Optional[List[str]] = None,
    stories: Optional[List[str]] = None,
    member_types: Optional[List[str]] = None,
    max_items: Optional[int] = None,
) -> ToolResult:
    """Return a structured summary of a design case for the agent: the governing summary of the whole design and at
    most ``max_items`` members (default ``defaults.INSPECTOR_MAX_ITEMS``), largest governing DCR first, selected by
    ``element_ids``, ``stories``, and ``member_types`` (``result_filters``). The ``filter`` record counts the members
    left out, and the failing ones among them. A beam also has its ``flexure`` rows, top and bottom steel at its start,
    in its span and at its end, and the ``deflection`` of its span. ``beam_support_moment`` is the option the design used
    for the moments of the beams at their supports, and ``bar_coating`` the coating of the bars. ``bar_lengths`` are the
    development and lap splice checks of a member, required and available length."""
    if project is None or not getattr(project, "design_results", None):
        return ToolResult.failure(
            "inspect_design_results",
            AgentError(
                error_type="missing_result",
                message="No design results attached to the project.",
                possible_causes=["run_design was never called"],
            ),
        )

    design_res = project.design_results.get(design_case_id)
    if design_res is None:
        available = list(project.design_results.keys())
        return ToolResult.failure(
            "inspect_design_results",
            AgentError(
                error_type="unknown_case",
                message=f"Design case {design_case_id!r} not found.",
                possible_causes=[f"Available cases: {available}"],
            ),
        )

    from struct_core import conversion_factor

    units = project.units
    to_model = conversion_factor("kip, in", units, "length") if units is not None else None
    elements: dict[str, Any] = {}
    for elem_id, elem_des in design_res.element_results.items():
        entry = {
            "member_type": getattr(elem_des, "member_type", None),
            "governing_dcr": float(getattr(elem_des, "governing_dcr", 0.0) or 0.0),
            "governing_limit_state": getattr(elem_des, "governing_limit_state", None),
            "remedy": _remedy_dict(getattr(elem_des, "remedy", None)),
            "passed": bool(getattr(elem_des, "passed", False)),
        }
        if elem_des.beam_flexure:
            entry["flexure"] = _beam_flexure_rows(elem_des.beam_flexure)
        if elem_des.deflection is not None:
            entry["deflection"] = deflection_entry(elem_des.deflection)
        bar_lengths = _bar_length_rows(elem_des.code_checks)
        if bar_lengths:
            entry["bar_lengths"] = bar_lengths
        # Footings are sized by run_design: their plan dimensions and thickness, model length unit
        dims = [getattr(elem_des, name, None) for name in ("_length_in", "_width_in", "_thickness_in")]
        if entry["member_type"] == "footing" and to_model is not None and all(d is not None for d in dims):
            entry.update(length=round(dims[0] * to_model, 4), width=round(dims[1] * to_model, 4),
                         thickness=round(dims[2] * to_model, 4), length_unit=str(units.length))
        elements[str(elem_id)] = entry

    from .result_filters import filter_refusal, member_index, select_members

    index = member_index(project, list(elements), {eid: e["member_type"] for eid, e in elements.items()})
    refusal = filter_refusal("inspect_design_results", index, element_ids, stories, max_items)
    if refusal is not None:
        return ToolResult.failure("inspect_design_results", refusal)
    order = sorted(elements, key=lambda eid: -elements[eid]["governing_dcr"])
    kept, record = select_members(index, order, element_ids, stories, member_types, max_items,
                                  order_rule="largest governing_dcr first",
                                  failing={eid: not e["passed"] for eid, e in elements.items()})
    return ToolResult.success(
        "inspect_design_results",
        data={
            "design_case_id": design_case_id,
            "design_code": getattr(design_res, "design_code", None),
            "beam_support_moment": None if design_res.inputs is None else design_res.inputs.beam_support_moment,
            "bar_coating": None if design_res.inputs is None else design_res.inputs.bar_coating,
            **governing_frame_summary(design_res),
            "flexure_columns": list(FLEXURE_COLUMNS),
            "bar_length_columns": list(BAR_LENGTH_COLUMNS),
            "deflection_columns": {"limits": list(DEFLECTION_COLUMNS), "levels": list(DEFLECTION_LEVEL_COLUMNS)},
            "elements": {eid: {**elements[eid], "story": index[eid][1]} for eid in kept},
            "filter": record,
        },
    )


def inspect_detailing_results(
    project: Any,
    design_case_id: str,
    element_ids: Optional[List[str]] = None,
    stories: Optional[List[str]] = None,
    member_types: Optional[List[str]] = None,
    max_items: Optional[int] = None,
) -> ToolResult:
    """Return a structured summary of detailing results for the agent: the project totals (reinforcement weight,
    schedule lines, weight by bar size) and the bar schedule of at most ``max_items`` members (default
    ``defaults.INSPECTOR_MAX_ITEMS``), selected by ``element_ids``, ``stories``, and ``member_types``
    (``result_filters``), largest governing DCR of the same design case first. The project schedule is the members'
    schedules put together (aci318 builds it so), so the members' lines carry all of it; the ``filter`` record counts
    the members left out. A beam also has its ``beam_bars``: the longitudinal bars of both faces with their positions. ``anchorage`` lists the required and
    the available length of each bar group at each place (``ANCHORAGE_COLUMNS``) for the members named in ``element_ids``:
    the lists of 50 members do not fit in one tool result. The bars of a column in its footing are listed with the
    footing."""
    if project is None or not getattr(project, "detailing_results", None):
        return ToolResult.failure(
            "inspect_detailing_results",
            AgentError(
                error_type="missing_result",
                message="No detailing results attached to the project.",
                possible_causes=["run_design was never called"],
            ),
        )

    target_case_id = design_case_id
    detail_res = project.detailing_results.get(target_case_id)
    if detail_res is None:
        available = list(project.detailing_results.keys())
        return ToolResult.failure(
            "inspect_detailing_results",
            AgentError(
                error_type="unknown_case",
                message=f"Detailing case {target_case_id!r} not found.",
                possible_causes=[f"Available cases: {available}"],
            ),
        )

    agg_schedule = detail_res.aggregate_schedule
    total_weight = agg_schedule.total_weight if agg_schedule is not None else 0.0
    weight_by_bar_size: Dict[int, float] = {}
    for item in agg_schedule.items if agg_schedule is not None else []:
        weight_by_bar_size[item.bar_size] = round(weight_by_bar_size.get(item.bar_size, 0.0) + item.weight, 2)

    elements: Dict[str, Any] = {}
    for elem_id, elem_det in detail_res.element_results.items():
        sched = elem_det.bar_schedule
        elements[str(elem_id)] = {
            "member_type": elem_det.member_type,
            "total_weight": sched.total_weight,
            "items": [{"mark": i.mark, "bar_size": i.bar_size, "quantity": i.quantity, "cut_length": i.cut_length,
                       "total_length": i.total_length, "weight": i.weight, "shape_code": i.shape_code,
                       "location": i.location} for i in sched.items],
        }
        beam_bars = _beam_bar_rows(elem_det.bar_layout)
        if beam_bars:
            elements[str(elem_id)]["beam_bars"] = beam_bars
        if elem_det.anchorage and element_ids is not None:
            elements[str(elem_id)]["anchorage"] = _anchorage_rows(elem_det.anchorage)

    from .result_filters import filter_refusal, member_index, select_members

    index = member_index(project, list(elements), {eid: e["member_type"] for eid, e in elements.items()})
    refusal = filter_refusal("inspect_detailing_results", index, element_ids, stories, max_items)
    if refusal is not None:
        return ToolResult.failure("inspect_detailing_results", refusal)
    design_res = project.design_results.get(target_case_id)
    if design_res is not None:
        dcr = {str(k): r.governing_dcr for k, r in design_res.element_results.items()}
        order = sorted(elements, key=lambda eid: -dcr[eid] if eid in dcr else 0.0)  # a member without a design last
        order_rule = f"largest governing_dcr of design case '{target_case_id}' first"
    else:
        order, order_rule = list(elements), f"detailing order (no design case '{target_case_id}' to rank by DCR)"
    kept, record = select_members(index, order, element_ids, stories, member_types, max_items, order_rule)

    det_units = getattr(detail_res, "units", None)
    bar_system = getattr(detail_res, "bar_system", "US")
    length_unit = getattr(det_units, "length", "in") if det_units else "in"
    weight_unit = getattr(det_units, "force", "lbf") if det_units else "lbf"

    return ToolResult.success(
        "inspect_detailing_results",
        data={
            "design_case_id": target_case_id,
            "units": det_units.short_label if hasattr(det_units, "short_label") else str(det_units) if det_units else None,
            "bar_system": bar_system,
            "length_unit": length_unit,
            "weight_unit": weight_unit,
            "total_weight": total_weight,
            "n_schedule_items": len(agg_schedule.items) if agg_schedule is not None else 0,
            "weight_by_bar_size": dict(sorted(weight_by_bar_size.items())),
            **({"anchorage_columns": list(ANCHORAGE_COLUMNS)} if element_ids is not None else
               {"anchorage": "Name members in element_ids to list the anchorage and lap splice lengths of their bars."}),
            "elements": {eid: {**elements[eid], "story": index[eid][1]} for eid in kept},
            "filter": record,
        },
    )
