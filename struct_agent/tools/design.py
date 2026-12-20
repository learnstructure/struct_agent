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
from .model_state import ModelFingerprints, is_current, stale_reason_text
from ..unit_text import unit_label
from .units_input import check_realistic


def _carries_factored_actions(project: Any, result: Any) -> bool:
    """An envelope of load combinations (an ASCE 7-22 combination envelope or a response spectrum design
    envelope; each records the forces of its combinations), or the solution of one load combination."""
    if getattr(result, "result_type", None) == "time_history":
        return False
    if hasattr(result, "carries_factored_actions") and result.carries_factored_actions is not None:
        return bool(result.carries_factored_actions)
    combinations = {c.id: c for c in getattr(project.model, "load_combinations", None) or []}
    if result.analysis_case_id in combinations:
        c = combinations[result.analysis_case_id]
        if getattr(c, "kind", None) == "service" or getattr(c, "method", None) == "ASD":
            return False
        return True
    return any(
        er.combination_forces for er in result.element_results.values()
    ) and bool(combinations)


def _service_level_combinations(result: Any, project: Optional[Any] = None) -> list:
    """ASD (service-level) combinations in a result: ACI 318 strength design needs factored combinations."""
    ids = {result.analysis_case_id} | {k for er in result.element_results.values() for k in (er.combination_forces or {})}
    comb_map = {}
    if project and getattr(project, "model", None) and getattr(project.model, "load_combinations", None):
        comb_map = {c.id: c for c in project.model.load_combinations}
    asd = []
    for i in ids:
        if i in comb_map:
            c = comb_map[i]
            if getattr(c, "kind", None) == "service" or getattr(c, "method", None) == "ASD":
                asd.append(i)
    return sorted(asd)


class _ServiceKeys(dict):
    """Pattern to result keys, with the synthetic spectral patterns identified explicitly."""

    def __init__(self, model: Any, result: Any):
        super().__init__()
        self.model = model
        self.result = result
        self.spectral = set()
        self.dynamic = set()

    def matches_run(self, pattern: Any, source: Any) -> bool:
        """Paired directions have individual case stamps; ignore only 'combinations' (B1)."""
        from .model_state import same_dynamic_run

        if self[pattern] not in self.dynamic:
            return source.run_kind == "static" and source.result_type == "case"
        expected = "rsa" if pattern in self.spectral else "case"
        if source.run_kind != "dynamic" or source.result_type != expected:
            return False
        if pattern in self.spectral:
            if source.paired_case_id is not None:
                return False
            valid_ids = {str(cid) for cid in (self.result.rsa_parent_case_id, self.result.paired_case_id) if cid is not None}
            return str(source.stored_case_id) in valid_ids or same_dynamic_run(source.case_fingerprint, self.result.case_fingerprint)
        return same_dynamic_run(source.case_fingerprint, self.result.case_fingerprint)


def service_result_keys(project: Any, result: Any) -> _ServiceKeys:
    """Build the complete ASD model before looking at any stored reactions.

    Static runs retain ELF. RSA substitutes its own spectra and D/L/F results.
    Loaded W, S and Lr always need their static keys. Partition weight is mass only.
    """
    from struct_core import LoadCase
    from struct_load import combination_term, pattern_carries_loads

    rsa = result is not None and result.run_kind == "dynamic"
    model = project.model.model_copy(deep=True)
    model.load_combinations = []
    model.analysis_cases = []
    model.load_cases = [lc for lc in model.load_cases if pattern_carries_loads(lc)
                        and lc.load_type != "partition" and not (rsa and lc.load_type == "seismic")]
    keys = _ServiceKeys(model, result)
    for lc in model.load_cases:
        if rsa and lc.load_type is not None and combination_term(lc) in ("D", "L", "F"):
            if not result.rsa_gravity_keys or str(lc.id) not in result.rsa_gravity_keys:
                raise ValueError(f"Missing RSA source for {lc.id}. Repeat {_repeat_analysis(result.analysis_case_id, result)}.")
            keys[lc.id] = result.rsa_gravity_keys[str(lc.id)]
            keys.dynamic.add(keys[lc.id])
        else:
            keys[lc.id] = lc.id
    if rsa:
        if not result.rsa_spectral_keys:
            raise ValueError(f"Missing RSA directions. Repeat {_repeat_analysis(result.analysis_case_id, result)}.")
        for direction, key in result.rsa_spectral_keys.items():
            placeholder = f"EQ_{direction.upper()}_RSA"
            if placeholder in keys:
                raise ValueError(f"RSA direction {direction} conflicts with pattern {placeholder}.")
            model.load_cases.append(LoadCase(id=placeholder, load_type="seismic", direction=direction.upper()))
            keys[placeholder] = key
            keys.spectral.add(placeholder)
            keys.dynamic.add(key)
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
    combinations superposed from the stored load-case results under ``keys`` (``service_result_keys``). A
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
    combinations = LoadGenerator(units=project.metadata.units).generate_combinations(
        service_proj, **gen_kwargs)
    results = []
    used = set()
    for combination in combinations:
        factors = {f.load_case_id: f.factor for f in combination.factors}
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


def _repeat_analysis(case_id: str, result: Any) -> str:
    """Name the tool and case, including both stored directions of a paired spectrum run."""
    if result.result_type == "modal":
        return f"run_analysis(analysis_case_id={case_id!r}, analysis_type='modal')"
    if result.result_type == "time_history":
        return f"run_time_history(analysis_case_id={case_id!r})"
    if result.run_kind != "dynamic":
        return f"run_analysis(analysis_case_id={case_id!r})"
    run_id = result.rsa_parent_case_id or result.stored_case_id
    if run_id is None:
        return "run_response_spectrum for the original RSA case"
    pair = "" if result.paired_case_id is None else f", paired_case_id={result.paired_case_id!r}"
    return f"run_response_spectrum(analysis_case_id={run_id!r}{pair})"


def design_case_refusal(project: Any, analysis_case_id: Optional[str],
                        fingerprints: Optional[ModelFingerprints] = None) -> Optional[AgentError]:
    """Why ``run_design`` refuses to design the stored analysis case ``analysis_case_id``, or None when the case can
    be designed. The checks, in ``run_design``'s order: the case exists; it is not a seismic-only response spectrum
    result (its design envelope ``<id>_design`` is designed instead); it is current (``is_current``); it carries
    factored design actions; it holds no allowable-stress (ASD) combinations; and a response spectrum design has
    ``Project.seismic_criteria``. ``run_design`` returns this error; the studio lists the cases it can design with it.
    ``fingerprints``: ``model_fingerprints(project)`` for a caller that checks many cases (passed to ``is_current``).
    """
    case_id = analysis_case_id
    if case_id not in project.analysis_results:
        return AgentError(
            error_type="invalid_input",
            message=f"Analysis case '{case_id}' does not exist; available: {sorted(project.analysis_results)}.")
    res = project.analysis_results[case_id]
    if res.result_type == "rsa":
        envelope = next((r.analysis_case_id for r in project.analysis_results.values()
                         if r.rsa_parent_case_id == case_id), None)
        hint = (f"design '{envelope}', which combines it with the gravity loads (ASCE 7-22 load combinations)"
                if envelope is not None else
                "run run_response_spectrum with envelope_to_design=True after the gravity loads are applied")
        return AgentError(
            error_type="invalid_input",
            message=f"'{case_id}' is a seismic-only response spectrum result, not a set of design actions; {hint}.")
    why = stale_reason_text(project, res, fingerprints)
    if why:
        return AgentError(
            error_type="invalid_input",
            message=f"'{case_id}' was computed before the latest change of the model ({why}). "
                    f"Repeat {_repeat_analysis(case_id, res)} and design the new result.")
    if not _carries_factored_actions(project, res):
        return AgentError(
            error_type="invalid_input",
            message=f"'{case_id}' holds unfactored load-case results, not the factored load combinations "
                    "(ASCE 7-22 §2.3); run generate_load_combinations, then run_analysis, and design that analysis.")
    asd = _service_level_combinations(res, project)
    if asd:
        return AgentError(
            error_type="invalid_input",
            message=f"'{case_id}' includes allowable-stress (ASD) combinations ({', '.join(asd[:3])}"
                    f"{', ...' if len(asd) > 3 else ''}); ACI 318 strength design needs the strength-level (LRFD) "
                    "combinations (ACI 318-25 §5.3, ASCE 7-22 §2.3). Run generate_load_combinations with "
                    "standard='ACI318_LRFD', then run_analysis, and design that analysis.")
    if res.run_kind == "dynamic" and project.seismic_criteria is None:
        return AgentError(
            error_type="missing_input",
            message=(
                "Designing response spectrum results requires Project.seismic_criteria; call "
                "set_seismic_criteria first (ASCE 7-22 §12.2.1, ACI 318-25 Chapter 18)."
            ),
        )
    return None


def _recorded_combination_ids(res: Any) -> Optional[List[str]]:
    """Return the visible combination IDs represented by ``res`` when known, else None."""
    src_factors = getattr(res, "source_combination_factors", None)
    if src_factors:
        return [str(cid) for cid in src_factors]
    gov = getattr(res, "governing_combinations", None)
    if gov:
        return [str(cid) for cid in gov]
    if getattr(res, "result_type", None) == "combination" and getattr(res, "analysis_case_id", None):
        return [str(res.analysis_case_id)]
    combo_keys = sorted({
        str(k)
        for er in getattr(res, "element_results", {}).values()
        for k in (getattr(er, "combination_forces", None) or {})
    })
    return combo_keys or None


def run_design(
    project: Any,
    *,
    design_case_id: str,
    design_code: str = defaults.DESIGN_CODE,
    analysis_case_id: Optional[str] = None,
    combination_ids: Optional[List[str]] = None,
    allowable_bearing_pressure: Optional[float] = None,
    footing_cover: Optional[float] = None,
    soil_depth: Optional[float] = None,
    soil_unit_weight: Optional[float] = None,
) -> ToolResult:
    """
    Run ACI 318 design + detailing for every element in the project model.

    Members are designed with the materials and cover of their sections. Isolated footings under the supported
    columns are sized and designed: stable and within ``allowable_bearing_pressure`` (the net allowable soil
    pressure under service loads, strictly in the model pressure unit; default 150 kPa, marked preliminary) under
    the service-level reactions (ASCE 7-22 §2.4 combinations), and strong enough for the factored ones, with
    ``footing_cover`` (model length unit; default 3 in). The vertical load includes the footing's own weight and
    ``soil_depth`` (model length unit; default 0.5 m) of soil of ``soil_unit_weight`` (model weight density unit;
    default 18 kN/m^3) above it. The defaults used are reported and recorded on the design result. Footings count
    toward the governing demand/capacity ratio.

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

    # Engineering gate: don't design without analysis.
    if not project.analysis_results:
        return ToolResult.failure(
            "run_design",
            AgentError(
                error_type="workflow_error",
                message="Cannot run design before a valid analysis exists.",
                possible_causes=["run_analysis must succeed before run_design"],
            ),
            next_suggested_stage="MODEL_VALIDATED",
        )

    try:
        from aci318.adapters import design_from_core  # local import
    except Exception as exc:  # pragma: no cover - environment guard
        return ToolResult.failure(
            "run_design",
            AgentError(
                error_type="dependency_error",
                message=f"aci318 adapters are unavailable: {exc}",
                possible_causes=["aci318 is not installed in the active environment"],
            ),
        )

    # Selected combinations (explicit argument overrides Project.design_combinations)
    selected_ids = combination_ids if combination_ids is not None else getattr(project, "design_combinations", None)
    base_case_id = analysis_case_id or getattr(project, "active_analysis_case", None)
    source_keys: set[str]
    recorded_combo_ids: Optional[List[str]]
    reconstruction_basis = None
    if selected_ids is not None:
        from .design_selection import resolve_selected_combinations

        case_id, res, recorded_combo_ids, source_keys, reconstruction_basis, sel_err = resolve_selected_combinations(
            project, selected_ids
        )
        if sel_err is not None:
            return ToolResult.failure("run_design", sel_err)
    else:
        # The analysis (the active one when none is named) must exist and carry factored design actions
        case_id = base_case_id
        refusal = design_case_refusal(project, case_id)
        if refusal is not None:
            return ToolResult.failure("run_design", refusal)
        res = project.analysis_results[case_id]
        source_keys = {str(case_id)}
        recorded_combo_ids = _recorded_combination_ids(res)
    analysis_basis, basis_warnings = design_analysis_basis(project, case_id, res)

    # Foundation inputs: the given values, else the defaults (recorded)
    units = project.metadata.units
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
    service, used, missing, reason = _footing_service(project, res)

    try:
        if selected_ids is None:
            project.active_analysis_case = case_id
        design_res, detail_res = design_from_core(
            project,
            analysis_result=res,
            design_code=design_code,
            allowable_bearing_pressure=allowable_bearing_pressure if service else None,
            footing_cover=footing_cover if service else None,
            service_analysis_results=service or None,
            soil_depth=soil_depth if service else None,
            soil_unit_weight=soil_unit_weight if service else None,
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
    all_stamp_keys = sorted(used | source_keys | {str(case_id)})
    for result in (design_res, detail_res):
        result.analysis_case_id = case_id
        result.model_fingerprint = fp
        result.reconstruction_basis = reconstruction_basis
        result.source_analysis_stamps = {
            key: AnalysisStamp.model_validate(project.analysis_results[key], from_attributes=True)
            for key in all_stamp_keys
        }

    if design_res.inputs is not None:
        model_defaults = list(getattr(project, "defaults_applied", None) or [])
        foundation_defaults = applied if service else []
        seen_defaults = set()
        merged_defaults = []
        for d in model_defaults + foundation_defaults:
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
            "analysis_case_id": case_id,
            **({"design_combination_ids": recorded_combo_ids} if recorded_combo_ids is not None else {}),
            **governing_frame_summary(design_res),
            "n_element_results": len(design_res.element_results),
            "n_detailing_results": len(detail_res.element_results),
            "foundations": foundations,
            "analysis_basis": analysis_basis,
            **({"warnings": basis_warnings} if basis_warnings else {}),
        },
        next_suggested_stage="DESIGN_COMPLETE",
    )


def _footing_service(project: Any, result: Any) -> tuple[list, set[str], list[str], Optional[str]]:
    """Withhold the whole bearing check on any gap. ACI 318-25 R13.2.6.1 and §13.3.1.1
    (pp. 208, 211–212), ASCE 7-22 §§2.4.1 and 2.4.5 (pp. 8–9)."""
    if not project.model.supports:
        return [], set(), [], None
    try:
        keys = service_result_keys(project, result)
        reason = _footings_not_checked(keys.model)
        missing = _missing_sources(project, keys)
        if missing:
            calls = []
            if set(missing) - keys.dynamic:
                calls.append("run_analysis")
            if keys.dynamic.intersection(missing):
                calls.append(_repeat_analysis(result.analysis_case_id, result))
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
    from struct_load import check_generated_combination_types, undirected_lateral_patterns, untyped_patterns

    try:
        check_generated_combination_types(model)
    except ValueError as exc:
        return f"Footings not checked: {exc}"
    causes = ([f"untyped pattern {cid}" for cid in untyped_patterns(model)]
              + [f"pattern {cid} has no direction" for cid in undirected_lateral_patterns(model)])
    if not causes:
        return None
    return (f"Footings not checked: {'; '.join(causes)}. The ASCE 7-22 §2.4 service combinations of the footing "
            "bearing check (ACI 318-25 R13.2.6.1) read each pattern's type and each wind or seismic pattern's "
            "direction, never guessed from its ID. Set them with set_load_pattern_types (in the studio: "
            "Loads → Load Patterns…) and run run_design again; the members were designed.")


def design_analysis_basis(project: Any, case_id: str, result: Any) -> tuple:
    """P12 (MCP_PLAN.md §3.3): the stiffness basis of the analysis result a design uses and whether its member
    forces include moment magnification (ACI 318-25 §6.6.4), and a warning when it used gross sections. ACI 318-25
    §6.6.3.1.1 (p. 85) requires the section properties of Table 6.6.3.1.1(a) or (b) for factored-load analysis
    unless a more rigorous analysis is used; because such an analysis is allowed, the design is warned, not refused.
    Returns ``(basis, warnings)``."""
    from struct_core import cracked_flexural_status
    from .modifiers import stiffness_refusal

    status = cracked_flexural_status(project.model)
    basis = {"analysis_case_id": case_id, "stiffness_basis": result.stiffness_basis,
             "moment_magnified": result.moment_magnified}
    if status.status == "cracked":
        return basis, []
    description = {
        "gross": "gross section stiffness",
        "partial": "partially reduced section stiffness",
        "no_concrete_frames": "no concrete frames",
    }[status.status]
    warnings = [
        f"'{case_id}' was analysed with {description}. ACI 318-25 §6.6.3.1.1 requires the moments of "
        'inertia and areas of Table 6.6.3.1.1(a) or (b) for a factored-load analysis, "unless a more rigorous '
        f'analysis is used". {stiffness_refusal(status)[1]} Rerun the analysis after changing stiffness.'
    ]
    return basis, warnings


def _footing_summary(design_res: Any) -> dict[str, Any]:
    """Number of footings, the governing one, and the checks that fail (with their messages)."""
    footings = {eid: r for eid, r in design_res.element_results.items() if getattr(r, "member_type", None) == "footing"}
    if not footings:
        return {"n_footings": 0}
    gov_id, gov = max(footings.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
    failing = []
    for eid, r in footings.items():
        checks = [("flexure", r.flexure), ("shear", r.shear)] + [(c.description, c) for c in (r.code_checks or [])]
        for name, chk in checks:
            if chk is not None and float(getattr(chk, "dcr", 0.0) or 0.0) > 1.0:
                msgs = [m for m in (getattr(chk, "messages", None) or []) if m][:2]
                failing.append({"footing": str(eid), "check": name, "dcr": round(float(chk.dcr), 3), "messages": msgs})
    return {"n_footings": len(footings), "governing_footing": str(gov_id),
            "governing_footing_dcr": round(float(gov.governing_dcr or 0.0), 3), "failing_footing_checks": failing[:10]}


def governing_frame_summary(design_res: Any) -> dict[str, Any]:
    """Governing demand-capacity summary of the structure: beams, columns, and frame-level checks; a footing that
    fails governs too (``foundation_governing_dcr`` reports the footings in any case), and ``passed`` requires every
    footing to pass."""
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
            "description": c.description,
            "dcr": round(float(c.dcr), 4) if c.dcr is not None else None,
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
        "dcr_flexure": None,
        "dcr_shear": None,
        "foundation_governing_dcr": max(footings) if footings else None,
        "procedural_findings": procedural_findings,
        "failing_system_checks": failing_system_checks,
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

    def footing_state(r: Any) -> str:
        states = [(float(r.flexure.dcr) if r.flexure is not None else 0.0, "Footing flexure (ACI 318-25 §13.3.3)"),
                  (float(r.shear.dcr) if r.shear is not None else 0.0, "Footing one-/two-way shear (ACI 318-25 §22.5, §22.6)")]
        states += [(float(c.dcr), f"{c.description} ({c.clause})") for c in (r.code_checks or []) if c.dcr is not None]
        return max(states, key=lambda item: item[0])[1]

    if not frame:
        ftg_id, ftg = max(footing_results.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
        summary.update(
            governing_dcr=float(ftg.governing_dcr or 0.0),
            passed=footing_ok and all_elem_passed and all_sys_passed and torsion_ok,
            governing_member_id=str(ftg_id),
            governing_member_type="footing",
            governing_limit_state=footing_state(ftg),
        )
        return summary

    gov_id, gov = max(frame.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
    dcr_flex = float(gov.flexure.dcr) if gov.flexure is not None else 0.0
    dcr_shear = float(gov.shear.dcr) if gov.shear is not None else 0.0
    if gov.member_type == "column":
        states = [
            (dcr_flex, "Column axial-flexure (P-M) interaction (ACI 318 §22.4)"),
            (dcr_shear, "Column shear (ACI 318 §22.5)"),
        ]
    else:
        states = [(dcr_flex, "Beam flexure (ACI 318 §22.3)"), (dcr_shear, "Beam shear (ACI 318 §22.5)")]
    # Additional code checks (e.g. beam ductility §9.3.3.1, torsion §22.7) carry their own clause
    states += [(float(c.dcr), f"{c.description} ({c.clause})") for c in (gov.code_checks or []) if c.dcr is not None]
    state = max(states, key=lambda item: item[0])[1]
    governing = float(gov.governing_dcr or 0.0)
    member_id, member_type = str(gov_id), gov.member_type
    # Frame-level checks (joints, slenderness limits, story drift, stability) may govern
    dcr_system_checks = [c for c in system_checks if c.dcr is not None]
    if dcr_system_checks:
        worst = max(dcr_system_checks, key=lambda c: float(c.dcr))
        if float(worst.dcr) > governing:
            governing = float(worst.dcr)
            state = f"{worst.description} ({worst.clause})"
            member_id, member_type = None, "frame"
    # A footing is sized to pass, so its ratio is near 1.0 by construction and says nothing about the frame; it
    # governs only when it fails (no isolated footing within the sizer's range is stable, within the allowable
    # pressure, and strong enough), which then makes the design non-compliant
    if footing_results:
        ftg_id, ftg = max(footing_results.items(), key=lambda item: float(item[1].governing_dcr or 0.0))
        if float(ftg.governing_dcr or 0.0) > max(governing, 1.0):
            governing = float(ftg.governing_dcr)
            state = footing_state(ftg)
            member_id, member_type = str(ftg_id), "footing"
    d_units = getattr(design_res, "units", None)
    summary.update(
        governing_dcr=governing,
        passed=governing <= 1.0 and footing_ok and all_elem_passed and all_sys_passed and torsion_ok,
        governing_member_id=member_id,
        governing_member_type=member_type,
        governing_limit_state=state,
        dcr_flexure=dcr_flex,
        dcr_shear=dcr_shear,
        n_system_checks=len(system_checks),
        units=d_units.short_label if hasattr(d_units, "short_label") else str(d_units) if d_units else None,
    )
    return summary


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
    left out, and the failing ones among them."""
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

    units = getattr(getattr(project, "metadata", None), "units", None)
    to_model = conversion_factor("kip, in", units, "length") if units is not None else None
    elements: dict[str, Any] = {}
    for elem_id, elem_des in design_res.element_results.items():
        entry = {
            "member_type": getattr(elem_des, "member_type", None),
            "governing_dcr": float(getattr(elem_des, "governing_dcr", 0.0) or 0.0),
            "passed": bool(getattr(elem_des, "passed", False)),
        }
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
            **governing_frame_summary(design_res),
            "elements": {eid: {**elements[eid], "story": index[eid][1]} for eid in kept},
            "filter": record,
        },
    )


def inspect_detailing_results(
    project: Any,
    design_case_id: Optional[str] = None,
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
    the members left out."""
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
    if target_case_id is None:
        target_case_id = next(iter(project.detailing_results.keys()))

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
            "elements": {eid: {**elements[eid], "story": index[eid][1]} for eid in kept},
            "filter": record,
        },
    )
