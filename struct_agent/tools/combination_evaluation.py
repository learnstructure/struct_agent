"""Evaluate static and spectrum combinations from current cases without modifying the project."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from struct_core import AnalysisResult, LoadCombination, cracked_flexural_status, vertical_axis
from struct_core.analysis_result import envelope_results, superpose_results

from .analysis import _dead_and_live_ids
from .design_selection import RequiredAnalysis
from .dynamics import expand_explicit_rsa_torsion_branches, flexibility_to_dict
from .frame_stability import (
    SecondOrderReport, classify_lateral_cases, magnify_member_curvature,
    magnify_sway_cases, static_flexibility,
)
from .model_state import _split, is_current, model_fingerprints, stale_reason_text
from .modifiers import stiffness_refusal

__all__ = [
    "evaluate_combination",
    "evaluate_combination_with_sources",
    "nonzero_factors",
    "static_sources",
]


def nonzero_factors(comb: Any) -> dict[str, float]:
    """Return ``{case_id: factor}`` for all non-zero terms of ``comb``."""
    return {
        str(f.case_id): float(f.factor)
        for f in getattr(comb, "factors", [])
        if abs(float(f.factor)) > 1e-12
    }


def _check_rsa_directions_compatible(dir_res: dict[str, Any]) -> None:
    """Refuse mixing RSA case results with incompatible stiffness bases, modal cases, or mass sources."""
    bases = {r.stiffness_basis for r in dir_res.values()}
    if len(bases) > 1:
        raise ValueError(f"Selected RSA directions have incompatible stiffness bases: {sorted(bases)}.")
    modal_ids = {r.modal_case_id for r in dir_res.values()}
    mass_parts = {_split(r.case_fingerprint or "").get("mass_source") for r in dir_res.values()}
    if len(modal_ids) > 1 or len(mass_parts) > 1:
        raise ValueError("Selected RSA directions come from incompatible modal/mass-source runs; rerun them together.")


def _leaves(model, root):
    """Expand an envelope to independently evaluated alternatives and their outer scales."""
    definitions = {c.id: c for c in model.load_combinations}
    definitions[root.id] = root
    patterns = {str(case.id): case.id for case in model.load_patterns}
    spectra = {str(case.id) for case in model.analysis_cases if case.type == "response_spectrum"}

    patterns.update({key: key for key in spectra})

    def visit(combo, path, scale):
        if combo.id in path:
            raise ValueError(f"Circular envelope reference at '{combo.id}' (CSI §18.11)")
        terms = [(str(f.case_id), f.factor) for f in combo.factors if abs(f.factor) > 1e-12]
        if not terms:
            raise ValueError(f"Combination '{combo.id}' has no active factors")
        for key, factor in terms:
            if key in spectra and combo.combination_type == "envelope" and factor < 0:
                raise ValueError(f"Negative response spectrum factor for '{key}' in '{combo.id}'")
            if key in patterns and key in definitions:
                raise ValueError(f"Ambiguous case and combination ID '{key}'")
            if combo.combination_type == "envelope" and key in definitions:
                yield from visit(definitions[key], path | {combo.id}, scale * factor)
            elif key not in patterns:
                raise ValueError(f"Unknown load pattern '{key}' in '{combo.id}'")
            elif combo.combination_type == "envelope":
                yield key, None, {patterns[key]: 1.0}, scale * factor
        if combo.combination_type == "linear_add":
            factors = nonzero_factors(combo)
            if len(factors) != len(terms):
                raise ValueError(f"Repeated linear term in '{combo.id}'")
            yield combo.id, combo, {patterns[k]: v for k, v in factors.items()}, scale

    yield from visit(root, set(), 1.0)


@dataclass
class _Pool:
    cases: dict
    source_keys: set = field(default_factory=set)
    spectral: set = field(default_factory=set)
    directions: dict = field(default_factory=dict)
    centered: dict = field(default_factory=dict)
    torsion: dict = field(default_factory=dict)
    flexibility: dict = field(default_factory=dict)


def static_sources(project, needed, fps):
    """The current first-order results of the load patterns ``needed``, their stored keys, and the missing or stale ones."""
    cases = {}
    source_keys = set()
    required = []
    for pattern in project.model.load_patterns:
        key = str(pattern.id)
        if pattern.id not in needed and key not in needed:
            continue
        result = project.analysis_results.get(pattern.id)
        if result is None and pattern.id != key:
            result = project.analysis_results.get(key)
        if (result is None or result.result_type != "case" or result.run_kind != "static"
                or str(result.analysis_case_id) != key):
            required.append(RequiredAnalysis("static", key, None, "missing", ""))
        elif not is_current(project, result, fps):
            required.append(RequiredAnalysis("static", key, None, "stale", stale_reason_text(project, result, fps)))
        else:
            cases[pattern.id] = result
            source_keys.add(str(pattern.id) if pattern.id not in project.analysis_results else pattern.id)
    return cases, source_keys, required


def _read_rsa_source(project, case, fps, pool, need_flex):
    """Read a stored RSA case result and its embedded torsion parts directly by case ID."""
    cid, direction = str(case.id), case.direction
    pair = case.paired_case_id

    def require(status, reason=""):
        primary, partner = (pair, cid) if pair is not None and direction == "y" else (cid, pair)
        return RequiredAnalysis("response_spectrum", primary, partner, status, reason)

    raw = project.analysis_results.get(cid)
    if (raw is None or str(raw.analysis_case_id) != cid or raw.result_type != "rsa"
            or raw.stored_case_id != cid or raw.paired_case_id is not None or raw.run_kind != "dynamic"):
        return require("missing")
    if not is_current(project, raw, fps):
        return require("stale", stale_reason_text(project, raw, fps))
    pool.cases[cid] = raw
    pool.source_keys.add(cid)
    if raw.rsa_torsion is None:
        pool.spectral.add(cid)
        pool.directions[cid] = direction
    else:
        cent = raw.rsa_centered_result
        stat = raw.rsa_static_torsion_result
        if cent is None or stat is None:
            return require("missing")
        pool.centered[cid] = cent
        pool.torsion[cid] = stat
        pool.cases[cent.analysis_case_id] = cent
        pool.cases[stat.analysis_case_id] = stat
        pool.directions[cent.analysis_case_id] = direction
        pool.directions[stat.analysis_case_id] = direction
        pool.spectral.add(cent.analysis_case_id)
    if need_flex:
        data = raw.rsa_pattern_flexibility
        if data is None or direction not in data:
            return require("missing")
        for index, value in data[direction].items():
            key = (int(index), direction)
            if key in pool.flexibility and pool.flexibility[key] != value:
                raise ValueError(f"Inconsistent RSA pattern flexibility for '{cid}'")
            pool.flexibility[key] = value
    return None


def _strength_scope(project, requested, spectra, fps):
    """Sway depends on all LRFD strength combinations loading a requested direction, regardless of selection."""
    model = project.model
    directions = {key: c.direction for key, c in spectra.items()}
    static = {c.id for c in model.load_patterns}
    available, _, _ = static_sources(project, static, fps)
    directions.update(classify_lateral_cases(model, available))
    for case in model.load_patterns:
        if case.id not in available and case.direction is not None and case.load_type in ("wind", "seismic"):
            directions[case.id] = case.direction
    active = {directions[k] for k in requested if k in directions}
    return [c for c in model.load_combinations
            if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"
            and any(directions.get(f.case_id) in active and abs(f.factor) > 1e-12 for f in c.factors)]


def _sources(project, leaves, second, fingerprints=None):
    fps = model_fingerprints(project) if fingerprints is None else fingerprints
    spectra = {str(c.id): c for c in project.model.analysis_cases if c.type == "response_spectrum"}
    requested = {k for _, c, factors, _ in leaves if c is not None for k in factors}
    scope = _strength_scope(project, requested, spectra, fps) if second else []
    needed = {k for _, _, factors, _ in leaves for k in factors}
    sway_keys = {f.case_id for c in scope for f in c.factors if abs(f.factor) > 1e-12}
    needed.update(sway_keys)
    cases, static_keys, required = static_sources(project, needed, fps)
    pool = _Pool(cases, source_keys=set(static_keys))
    lateral = classify_lateral_cases(project.model, cases) if second else {}
    pool.directions.update(lateral)
    for key, case in spectra.items():
        if key in needed:
            missing = _read_rsa_source(project, case, fps, pool, second and key in (requested | sway_keys))
            if missing is not None and missing not in required:
                required.append(missing)
    if required:
        return None, scope, required
    if needed - cases.keys():
        raise ValueError(f"Unknown sway sources {needed - cases.keys()}")
    rsa = {k: cases[k] for k in spectra if k in needed}
    if rsa:
        _check_rsa_directions_compatible(rsa)
    if len({r.stiffness_basis for r in cases.values()}) != 1:
        raise ValueError("Combination sources have incompatible stiffness bases")
    if lateral:
        static_flex = static_flexibility(project, cases, lateral)
        for key, value in static_flex.items():
            if key not in pool.flexibility:
                pool.flexibility[key] = value
    return pool, scope, []


def _expand(combos, pool, reserved):
    work, branch_ids_by_orig, original = expand_explicit_rsa_torsion_branches(
        combos, {cid: cid for cid in pool.centered}, pool.centered, pool.torsion, reserved_ids=reserved,
    )
    ids = {str(k): k for k in pool.cases}
    normalized = []
    for combo in work:
        factors = [term.model_copy(update={"case_id": ids[str(term.case_id)]})
                   for term in combo.factors if abs(term.factor) > 1e-12]
        normalized.append(combo.model_copy(update={"factors": factors}))
    return normalized, branch_ids_by_orig, original


def _combine_work(cases, work, spectral, axis):
    return [
        superpose_results(cases, {f.case_id: f.factor for f in c.factors}, output_case_id=c.id,
                          vertical_axis=axis, spectral_case_ids=spectral)
        for c in work
    ]


def _magnified(project, pool, scope, reserved):
    report = SecondOrderReport()
    if not pool.directions:
        return pool.cases, report
    work, _, _ = _expand(scope, pool, reserved)
    # ACI 318-25 §6.6.4.4.1 and R6.6.4.3. The sway basis is independent of design selection.
    magnified = magnify_sway_cases(
        project, pool.cases, work, pool.directions, pool.flexibility, report, sign_less_cases=pool.spectral,
    )
    return magnified, report


def _scaled_part(result, scale, used, reserved, axis):
    key = result.analysis_case_id
    part_id = key
    index = 0
    while part_id in used or (index and part_id in reserved):
        index += 1
        part_id = f"{key}__{index}"
    used.add(part_id)
    if scale == 1 and part_id == key:
        return result
    scaled = superpose_results({key: result}, {key: scale}, output_case_id=part_id, vertical_axis=axis)
    scaled.combination_factors = {part_id: {k: scale * v for k, v in result.combination_factors[key].items()}}
    scaled.moment_magnified = result.moment_magnified
    scaled.story_flexibility = result.story_flexibility
    scaled.carries_factored_actions = result.carries_factored_actions
    return scaled


def _evaluate_linear_leaves(project, linear_combos, pool, magnified, report, second, reserved):
    """Expand and superpose all linear leaves together, invoking member magnification once."""
    unique_combos = []
    seen = set()
    for c in linear_combos:
        if c.id not in seen:
            seen.add(c.id)
            unique_combos.append(c)
    work, branch_ids_by_orig, orig_factors = _expand(unique_combos, pool, reserved)
    axis = vertical_axis(project.model)
    first_results = _combine_work(pool.cases, work, pool.spectral, axis)
    if second:
        dead, _ = _dead_and_live_ids(project.model)
        first_by_id = {r.analysis_case_id: r for r in first_results}
        second_results = _combine_work(magnified, work, pool.spectral, axis) if pool.directions else first_results
        final_results = magnify_member_curvature(
            project, second_results, first_by_id, pool.cases, work, dead, report
        )
        flex_dict = flexibility_to_dict(pool.flexibility)
        for res in final_results:
            res.story_flexibility = flex_dict
    else:
        final_results = first_results
    final_by_id = {str(r.analysis_case_id): r for r in final_results}
    combo_by_id = {c.id: c for c in unique_combos}
    out = {}
    for cid, bids in branch_ids_by_orig.items():
        c = combo_by_id[cid]
        is_factored = c.kind == "strength" and c.method == "LRFD"
        branches = []
        for bid in bids:
            r = final_by_id[str(bid)]
            r.carries_factored_actions = is_factored
            branches.append(r)
        out[cid] = (branches, orig_factors[str(cid)])
    return out


def evaluate_combination_with_sources(
    project: Any, combination: LoadCombination, *, fingerprints: Any = None,
) -> tuple[AnalysisResult | None, list[RequiredAnalysis], tuple[str, ...]]:
    """Return ``(result, required, source_keys)``. Never solve or store results.

    Apply ACI 318-25 §6.6.4 to all linear combinations together (one shared sway and member magnification pass)
    before envelope scaling. A pattern listed directly in an envelope contributes its analysis response.
    """
    leaves = list(_leaves(project.model, combination))
    second = project.design_preferences.second_order_method == "aci_moment_magnification"
    if second:
        status = cracked_flexural_status(project.model)
        if status.status != "cracked":
            raise ValueError("ACI 318-25 §6.6.3.1.1 requires cracked stiffness. " + stiffness_refusal(status)[1])
    pool, scope, required = _sources(project, leaves, second, fingerprints=fingerprints)
    if required:
        return None, required, ()
    reserved = {c.id for c in project.model.load_combinations} | set(pool.cases) | {combination.id}
    magnified, report = _magnified(project, pool, scope, reserved) if second else (None, None)
    linear_combos = [combo for _, combo, _, _ in leaves if combo is not None]
    evaluated_linear = (
        _evaluate_linear_leaves(project, linear_combos, pool, magnified, report, second, reserved)
        if linear_combos else {}
    )
    axis = vertical_axis(project.model)
    parts = []
    used = set()
    visible = {}
    for key, combo, factors, scale in leaves:
        if combo is None:
            case = superpose_results(pool.cases, factors, output_case_id=key, vertical_axis=axis)
            case.carries_factored_actions = False
            branches = [case]
            leaf_factors = factors
        else:
            branches, leaf_factors = evaluated_linear[combo.id]
        visible[key] = {k: v * scale for k, v in leaf_factors.items()}
        parts.extend(_scaled_part(r, scale, used, reserved, axis) for r in branches)
    if combination.combination_type == "envelope" or len(parts) > 1:
        result = envelope_results(parts, output_case_id=combination.id)
        result.governing_combinations = [p.analysis_case_id for p in parts]
        result.carries_factored_actions = all(p.carries_factored_actions for p in parts)
        if pool.centered:
            result.source_combination_factors = visible
    else:
        result = parts[0]
    result.result_type = "envelope" if combination.combination_type == "envelope" else "combination"
    if second:
        result.story_flexibility = flexibility_to_dict(pool.flexibility)
        result.code_checks = list(report.checks)
    result.stiffness_basis = next(iter(pool.cases.values())).stiffness_basis
    return result, [], tuple(sorted(str(k) for k in pool.source_keys))


def evaluate_combination(
    project: Any, combination: LoadCombination, *, fingerprints: Any = None,
) -> tuple[AnalysisResult | None, list[RequiredAnalysis]]:
    """Return ``(result, [])`` or ``(None, required analyses)``. Never solve or store results."""
    result, required, _ = evaluate_combination_with_sources(project, combination, fingerprints=fingerprints)
    return result, required
