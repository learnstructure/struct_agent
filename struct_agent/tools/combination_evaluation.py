"""Evaluate static and spectrum combinations from current cases without modifying the project."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from struct_core import AnalysisResult, LoadCombination, cracked_flexural_status
from struct_core.analysis_result import envelope_results, superpose_results

from .analysis import _dead_and_live_ids
from .design_selection import RequiredAnalysis
from .design_sources import _check_rsa_directions_compatible, nonzero_factors
from .dynamics import expand_explicit_rsa_torsion_branches, flexibility_to_dict
from .frame_stability import (
    SecondOrderReport, classify_lateral_cases, magnify_member_curvature,
    magnify_sway_cases, static_flexibility,
)
from .model_state import is_current, model_fingerprints
from .modifiers import stiffness_refusal


def _leaves(model, root):
    """Expand an envelope to independently evaluated alternatives and their outer scales."""
    definitions = {c.id: c for c in model.load_combinations}
    definitions[root.id] = root
    patterns = {str(case.id): case.id for case in model.load_cases}
    spectra = {str(case.id) for case in model.analysis_cases if case.type == "response_spectrum"}

    patterns.update({key: key for key in spectra})

    def visit(combo, path, scale):
        if combo.id in path:
            raise ValueError(f"Circular envelope reference at '{combo.id}' (CSI §18.11)")
        terms = [(str(f.load_case_id), f.factor) for f in combo.factors if abs(f.factor) > 1e-12]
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
                raise ValueError(f"Unknown load case '{key}' in '{combo.id}'")
            elif combo.combination_type == "envelope":
                yield key, None, {patterns[key]: 1.0}, scale * factor
        if combo.combination_type == "linear_add":
            factors = nonzero_factors(combo)
            if len(factors) != len(terms):
                raise ValueError(f"Repeated linear term in '{combo.id}'")
            yield combo.id, combo, {patterns[k]: v for k, v in factors.items()}, scale

    yield from visit(root, set(), 1.0)


def _static_sources(project, needed, second_order, fps):
    cases = {}
    required = []
    for pattern in project.model.load_cases:
        key = str(pattern.id)
        if pattern.id not in needed:
            continue
        result = project.analysis_results.get(pattern.id)
        if result is None and pattern.id != key:
            result = project.analysis_results.get(key)
        if (result is None or result.result_type != "case" or result.run_kind != "static"
                or str(result.analysis_case_id) != key):
            required.append(RequiredAnalysis("static", key, None, "missing", second_order))
        elif not is_current(project, result, fps):
            required.append(RequiredAnalysis("static", key, None, "stale", second_order))
        else:
            cases[pattern.id] = result
    return cases, required


@dataclass
class _Pool:
    cases: dict
    spectral: set = field(default_factory=set)
    directions: dict = field(default_factory=dict)
    centered: dict = field(default_factory=dict)
    torsion: dict = field(default_factory=dict)
    flexibility: dict = field(default_factory=dict)


def _read_rsa_case(project, case, fps, pool, need_flex):
    """C31 bridge. Resolve only the generated directional keys and their explicit torsion links."""
    cid, direction = str(case.id), case.direction.lower()
    pair = case.paired_case_id
    owners = [str(c.id) for c in project.model.analysis_cases if c.type == "response_spectrum"
              and (pair is None or str(c.id) in (cid, str(pair)))]
    candidates = []
    for owner in owners:
        key = f"{owner}_E{direction.upper()}"
        result = project.analysis_results.get(key)
        if (result is not None and result.analysis_case_id == key and result.result_type == "rsa"
                and result.stored_case_id == cid and result.paired_case_id is None and result.run_kind == "dynamic"):
            candidates.append(result)

    def require(status):
        primary, partner = (pair, cid) if pair is not None and direction == "y" else (cid, pair)
        return RequiredAnalysis("response_spectrum", primary, partner, status, need_flex)

    current = [r for r in candidates if is_current(project, r, fps)]
    if not current:
        return require("stale" if candidates else "missing")
    if len(current) != 1:
        raise ValueError(f"Ambiguous directional results for '{cid}'")
    raw = current[0]
    pool.cases[cid] = raw
    tors = raw.rsa_torsion
    if tors is None:
        pool.spectral.add(cid)
        pool.directions[cid] = direction
    else:
        for key, kind, target in ((tors.centered_result_id, "rsa", pool.centered),
                                  (tors.static_torsion_id, "case", pool.torsion)):
            part = project.analysis_results.get(key)
            if (part is None or part.analysis_case_id != key or part.result_type != kind
                    or part.paired_case_id is not None
                    or part.stored_case_id != cid or part.run_kind != "dynamic"):
                return require("missing")
            if (not is_current(project, part, fps) or part.case_fingerprint != raw.case_fingerprint
                    or part.stiffness_basis != raw.stiffness_basis):
                return require("stale")
            target[cid] = part
            pool.cases[key] = part
            pool.directions[key] = direction
        pool.spectral.add(tors.centered_result_id)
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
    """Sway depends on all LRFD combinations loading a requested direction, regardless of selection."""
    model = project.model
    directions = {key: c.direction.lower() for key, c in spectra.items()}
    static = {c.id for c in model.load_cases}
    available, _ = _static_sources(project, static, True, fps)
    directions.update(classify_lateral_cases(model, available))
    horizontal = {"x": "x", "-x": "x", "y": "y", "-y": "y"}
    for case in model.load_cases:
        if case.id not in available and case.direction and case.load_type in ("wind", "seismic"):
            if case.direction.lower() in horizontal:
                directions[case.id] = horizontal[case.direction.lower()]
    active = {directions[k] for k in requested if k in directions}
    return [c for c in model.load_combinations
            if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"
            and any(directions.get(f.load_case_id) in active and abs(f.factor) > 1e-12 for f in c.factors)]


def _sources(project, leaves, second):
    fps = model_fingerprints(project)
    spectra = {str(c.id): c for c in project.model.analysis_cases if c.type == "response_spectrum"}
    requested = {k for _, c, factors, _ in leaves if c is not None for k in factors}
    scope = _strength_scope(project, requested, spectra, fps) if second else []
    needed = {k for _, _, factors, _ in leaves for k in factors}
    sway_keys = {f.load_case_id for c in scope for f in c.factors if abs(f.factor) > 1e-12}
    needed.update(sway_keys)
    cases, required = _static_sources(project, needed, second, fps)
    pool = _Pool(cases)
    lateral = classify_lateral_cases(project.model, cases) if second else {}
    pool.directions.update(lateral)
    for key, case in spectra.items():
        if key in needed:
            missing = _read_rsa_case(project, case, fps, pool, second and key in (requested | sway_keys))
            if missing is not None and missing not in required:
                required.append(missing)
    if required:
        return None, scope, required
    if needed - cases.keys():
        raise ValueError(f"Unknown sway sources {needed - cases.keys()}")
    rsa = {k: cases[k] for k in spectra if k in needed}
    if rsa:
        _, _, error = _check_rsa_directions_compatible(rsa, [])
        if error:
            raise ValueError(error.message)
    if len({r.stiffness_basis for r in cases.values()}) != 1:
        raise ValueError("Combination sources have incompatible stiffness bases")
    if lateral:
        static = static_flexibility(project, cases, lateral)
        for key, value in static.items():
            if key not in pool.flexibility:
                pool.flexibility[key] = value
    return pool, scope, []


def _expand(combos, pool, reserved):
    # Key by case ID to keep independent cases sharing a direction distinct.
    work, _, original = expand_explicit_rsa_torsion_branches(
        combos, {cid: cid for cid in pool.centered}, pool.centered, pool.torsion, reserved_ids=reserved,
    )
    # Expansion uses string IDs. Keep the model's native pattern IDs for story and dead-load sums.
    ids = {str(k): k for k in pool.cases}
    normalized = []
    for combo in work:
        factors = [term.model_copy(update={"load_case_id": ids[str(term.load_case_id)]})
                   for term in combo.factors if abs(term.factor) > 1e-12]
        normalized.append(combo.model_copy(update={"factors": factors}))
    return normalized, original


def _magnified(project, pool, scope, reserved):
    report = SecondOrderReport()
    if not pool.directions:
        return pool.cases, report
    work, _ = _expand(scope, pool, reserved)
    # ACI 318-25 §6.6.4.4.1 and R6.6.4.3. The sway basis is independent of design selection.
    magnified = magnify_sway_cases(
        project, pool.cases, work, pool.directions, pool.flexibility, report, sign_less_cases=pool.spectral,
    )
    return magnified, report


def _linear(project, combo, pool, magnified, reserved):
    work, original = _expand([combo], pool, reserved)

    def combine(cases):
        return [superpose_results(cases, {f.load_case_id: f.factor for f in c.factors}, output_case_id=c.id,
                                  spectral_case_ids=pool.spectral) for c in work]

    results = combine(pool.cases)
    if magnified is not None:
        report = SecondOrderReport()
        dead, _ = _dead_and_live_ids(project.model)
        first = {r.analysis_case_id: r for r in results}
        results = magnify_member_curvature(project, combine(magnified), first, pool.cases, work, dead, report)
        for result in results:
            result.story_flexibility = flexibility_to_dict(pool.flexibility)
        results[0].code_checks = list(report.checks)
    for result in results:
        result.carries_factored_actions = combo.kind == "strength" and combo.method == "LRFD"
    return results, original[combo.id]


def _scaled_part(result, scale, used, reserved):
    key = result.analysis_case_id
    part_id = key
    index = 0
    while part_id in used or (index and part_id in reserved):
        index += 1
        part_id = f"{key}__{index}"
    used.add(part_id)
    if scale == 1 and part_id == key:
        return result
    scaled = superpose_results({key: result}, {key: scale}, output_case_id=part_id)
    scaled.combination_factors = {part_id: {k: scale * v for k, v in result.combination_factors[key].items()}}
    scaled.moment_magnified = result.moment_magnified
    scaled.story_flexibility = result.story_flexibility
    scaled.carries_factored_actions = result.carries_factored_actions
    scaled.code_checks = result.code_checks
    return scaled


def evaluate_combination(
    project: Any, combination: LoadCombination,
) -> tuple[AnalysisResult | None, list[RequiredAnalysis]]:
    """Return (result, []) or (None, required analyses). Never solve or store results.

    Apply ACI 318-25 §6.6.4 to linear combinations before envelope scaling.
    A pattern listed directly in an envelope contributes its analysis response.
    """
    leaves = list(_leaves(project.model, combination))
    second = project.second_order_method == "aci_moment_magnification"
    if second:
        status = cracked_flexural_status(project.model)
        if status.status != "cracked":
            raise ValueError("ACI 318-25 §6.6.3.1.1 requires cracked stiffness. " + stiffness_refusal(status)[1])
    pool, scope, required = _sources(project, leaves, second)
    if required:
        return None, required
    reserved = {c.id for c in project.model.load_combinations} | set(pool.cases) | {combination.id}
    magnified, report = _magnified(project, pool, scope, reserved) if second else (None, None)
    parts = []
    used = set()
    visible = {}
    for key, combo, factors, scale in leaves:
        if combo is None:
            case = superpose_results(pool.cases, factors, output_case_id=key)
            case.carries_factored_actions = False
            branches = [case]
        else:
            branches, factors = _linear(project, combo, pool, magnified, reserved)
        visible[key] = {k: v * scale for k, v in factors.items()}
        parts.extend(_scaled_part(r, scale, used, reserved) for r in branches)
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
        result.code_checks = list(report.checks) + [check for p in parts for check in p.code_checks]
    result.stiffness_basis = next(iter(pool.cases.values())).stiffness_basis
    return result, []
