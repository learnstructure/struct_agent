"""Deterministic selection, zero-solve superposition, and second-order reconstruction (C29 / D23).

Delegates structured provenance discovery and validation to ``design_sources``. Never parses case
names, labels, or suffixes, and never depends on ``active_analysis_case``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from .base import AgentError
from .design_sources import (
    ResolvedRsaRun,
    ResolvedStaticRun,
    build_raw_case_pool,
    check_basis_compatibility,
    discover_directional_rsa_sources,
    discover_static_sources,
    is_valid_stored_combination,
    nonzero_factors,
)
from .model_state import model_fingerprints

__all__ = [
    "discover_directional_rsa_sources",
    "is_valid_stored_combination",
    "resolve_selected_combinations",
]


def _build_second_order_flexibility(
    project: Any,
    selected_combos: List[Any],
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
    rsa_directions: Dict[str, str],
) -> Tuple[Optional[Dict[Tuple[int, str], float]], Dict[str, str], Optional[AgentError]]:
    from .frame_stability import classify_lateral_cases, static_flexibility

    rsa_ids = set(rsa_run.rsa_case_id_by_dir.values()) if rsa_run is not None else set()
    need_rsa = any(set(nonzero_factors(c)) & rsa_ids for c in selected_combos)
    flexibility: Dict[Tuple[int, str], float] = {}
    lateral_dirs = dict(rsa_directions)
    static_case_subset = {
        k: v for k, v in static_run.case_results.items()
        if k not in (rsa_run.gravity_results if rsa_run is not None else {})
    }
    static_lateral = classify_lateral_cases(project.model, static_case_subset)
    if static_lateral:
        flexibility.update(static_flexibility(project, static_run.case_results, static_lateral))
        lateral_dirs.update(static_lateral)
    if need_rsa:
        if rsa_run is None or rsa_run.story_flexibility is None:
            return None, {}, AgentError(
                error_type="invalid_input",
                message=(
                    "Cannot reconstruct second-order RSA combination forces without stored story_flexibility "
                    "(ACI 318-25 §6.6.4.6.2). Rerun run_response_spectrum with second_order=True."
                ),
            )
        for d_key, story_map in rsa_run.story_flexibility.items():
            for s_idx, val in story_map.items():
                flexibility[(int(s_idx), d_key)] = float(val)
    return flexibility, lateral_dirs, None


def _build_second_order_work_combos(
    project: Any,
    selected_combos: List[Any],
    rsa_run: Optional[ResolvedRsaRun],
    case_map: Dict[str, Any],
    lateral_dirs: Dict[str, str],
    flexibility: Dict[Tuple[int, str], float],
) -> Tuple[Optional[Dict[str, Any]], Optional[AgentError]]:
    from .dynamics import expand_explicit_rsa_torsion_branches, explicit_rsa_envelope_combinations

    env_combos: List[Any] = list(selected_combos)
    seen_env_ids = {str(c.id) for c in env_combos}
    if rsa_run is not None:
        _, elig_g, elig_r, _ = explicit_rsa_envelope_combinations(
            project.model, rsa_run.rsa_case_id_by_dir, solved_gravity_ids=list(rsa_run.gravity_results.keys())
        )
        for c in elig_g + elig_r:
            if str(c.id) not in seen_env_ids:
                env_combos.append(c)
                seen_env_ids.add(str(c.id))
    else:
        for c in getattr(project.model, "load_combinations", None) or []:
            nz = nonzero_factors(c)
            if str(c.id) not in seen_env_ids and nz and all(k in case_map for k in nz):
                if getattr(c, "kind", None) == "strength" and getattr(c, "method", None) == "LRFD":
                    env_combos.append(c)
                    seen_env_ids.add(str(c.id))

    reserved = {str(c.id) for c in (getattr(project.model, "load_combinations", None) or [])}
    branch_ids_by_orig: Optional[Dict[str, List[str]]] = None
    orig_factors_by_id: Optional[Dict[str, Dict[str, float]]] = None
    if rsa_run is not None and rsa_run.centered_by_dir is not None and rsa_run.static_torsion_by_dir is not None:
        work_combos, branch_ids_by_orig, orig_factors_by_id = expand_explicit_rsa_torsion_branches(
            env_combos, rsa_run.rsa_case_id_by_dir, rsa_run.centered_by_dir, rsa_run.static_torsion_by_dir,
            reserved_ids=reserved,
        )
    else:
        work_combos = env_combos

    # B6: check the actual expanded branch dependencies against the expanded case pool.
    work_by_id = {str(wc.id): wc for wc in work_combos}
    for c in selected_combos:
        cid = str(c.id)
        bids = branch_ids_by_orig[cid] if branch_ids_by_orig is not None else [cid]
        missing = sorted({fid for bid in bids for fid in nonzero_factors(work_by_id[bid]) if fid not in case_map})
        if missing:
            return None, AgentError(
                error_type="invalid_input",
                message=f"Selected combination {cid!r} cannot be reconstructed: source case(s) {missing} are missing or stale.",
            )
    active_dirs = {d for cid, d in lateral_dirs.items() if any(cid in nonzero_factors(c) for c in work_combos)}
    missing_flex = [d for d in active_dirs if not any(dir_k == d for _, dir_k in flexibility)]
    if missing_flex:
        return None, AgentError(
            error_type="invalid_input",
            message=(
                f"Cannot reconstruct second-order effects: missing stored story_flexibility for direction(s) "
                f"{sorted(missing_flex)}. Rerun the analysis with second_order=True."
            ),
        )
    return {
        "work_combos": work_combos,
        "branch_ids_by_orig": branch_ids_by_orig,
        "orig_factors_by_id": orig_factors_by_id,
        "active_lateral": {cid: d for cid, d in lateral_dirs.items() if d in active_dirs},
    }, None


def _combine_branches(
    cid: str,
    branches: List[Any],
    orig_factors: Optional[Dict[str, float]],
) -> Any:
    """Envelope torsion branches while keeping branch-keyed ``combination_factors`` intact (B5)."""
    from struct_core.analysis_result import envelope_results

    if orig_factors is None:
        return branches[0]
    comb_res = branches[0] if len(branches) == 1 else envelope_results(branches, output_case_id=cid)
    return comb_res.model_copy(
        update={
            "analysis_case_id": cid,
            "source_combination_factors": {cid: dict(orig_factors)},
        }
    )


def _reconstruct_second_order_combinations(
    project: Any,
    selected_combos: List[Any],
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
) -> Tuple[List[Any], Set[str], List[Any], Optional[AgentError]]:
    """Reconstruct exact ACI 318-25 §6.6.4 second-order forces and checks with zero FEM solves."""
    from struct_core.analysis_result import superpose_results
    from .analysis import _dead_and_live_ids
    from .frame_stability import SecondOrderReport, magnify_member_curvature, magnify_sway_cases

    # Sway magnification uses the entire originating pair even for an X- or Y-only selection.
    if rsa_run and rsa_run.parent_case_id and rsa_run.paired_case_id and len(rsa_run.rsa_case_id_by_dir) == 1:
        pair = [rsa_run.parent_case_id, rsa_run.paired_case_id]
        rsa_run, err = discover_directional_rsa_sources(project, pair, model_fingerprints(project))
        if err is not None:
            return [], set(), [], err
    case_map, key_map, spectral_ids, rsa_directions = build_raw_case_pool(rsa_run, static_run)
    flexibility, lateral_dirs, ferr = _build_second_order_flexibility(
        project, selected_combos, rsa_run, static_run, rsa_directions
    )
    if ferr is not None or flexibility is None:
        return [], set(), [], ferr
    prep, perr = _build_second_order_work_combos(
        project, selected_combos, rsa_run, case_map, lateral_dirs, flexibility
    )
    if perr is not None or prep is None:
        return [], set(), [], perr

    work_combos = prep["work_combos"]
    branch_ids_by_orig = prep["branch_ids_by_orig"]
    orig_factors_by_id = prep["orig_factors_by_id"]
    active_lateral = prep["active_lateral"]

    def _sup(results_dict: Dict[str, Any]) -> List[Any]:
        return [
            superpose_results(results_dict, nonzero_factors(c), output_case_id=c.id, spectral_case_ids=spectral_ids)
            for c in work_combos
        ]

    first_order = _sup(case_map)
    report = SecondOrderReport()
    magnified_cases = (
        magnify_sway_cases(project, case_map, work_combos, active_lateral, flexibility, report, sign_less_cases=spectral_ids)
        if active_lateral else case_map
    )
    second_order = _sup(magnified_cases) if active_lateral else first_order
    dead_ids, _ = _dead_and_live_ids(project.model)
    first_by_id = {r.analysis_case_id: r for r in first_order}
    by_bid = {
        str(r.analysis_case_id): r
        for r in magnify_member_curvature(project, second_order, first_by_id, case_map, work_combos, dead_ids, report)
    }

    out_results: List[Any] = []
    source_keys = {key_map[fid] for work in work_combos for fid in nonzero_factors(work)}
    for c in selected_combos:
        cid = str(c.id)
        bids = branch_ids_by_orig[cid] if branch_ids_by_orig is not None else [cid]
        orig_fac = orig_factors_by_id[cid] if orig_factors_by_id is not None else None
        out_results.append(_combine_branches(cid, [by_bid[bid] for bid in bids], orig_fac))
    return out_results, source_keys, list(report.checks), None


def _superpose_first_order(
    project: Any,
    comb: Any,
    case_map: Dict[str, Any],
    key_map: Dict[str, str],
    spectral_ids: List[str],
    rsa_run: Optional[ResolvedRsaRun],
) -> Tuple[Optional[Any], Set[str], Optional[AgentError]]:
    from struct_core.analysis_result import superpose_results
    from .dynamics import expand_explicit_rsa_torsion_branches

    cid = str(comb.id)
    reserved = {str(c.id) for c in (getattr(project.model, "load_combinations", None) or [])}
    if rsa_run is not None and rsa_run.centered_by_dir is not None and rsa_run.static_torsion_by_dir is not None:
        work_combos, branch_ids_by_orig, orig_factors_by_id = expand_explicit_rsa_torsion_branches(
            [comb], rsa_run.rsa_case_id_by_dir, rsa_run.centered_by_dir, rsa_run.static_torsion_by_dir,
            reserved_ids=reserved,
        )
        orig_fac: Optional[Dict[str, float]] = orig_factors_by_id[cid]
    else:
        work_combos, orig_fac = [comb], None

    needed = {fid for wc in work_combos for fid in nonzero_factors(wc)}
    missing = sorted(fid for fid in needed if fid not in case_map)
    if missing:
        return None, set(), AgentError(
            error_type="invalid_input",
            message=(
                f"Selected combination {cid!r} is not solved and current, and cannot be superposed "
                f"because source case(s) {missing} are missing or stale."
            ),
        )
    branches = [
        superpose_results(case_map, nonzero_factors(wc), output_case_id=wc.id, spectral_case_ids=spectral_ids)
        for wc in work_combos
    ]
    return _combine_branches(cid, branches, orig_fac), {key_map[fid] for fid in needed}, None


def _build_reconstruction_basis(
    project: Any,
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
    has_dynamic: bool,
    reconstructed: bool,
) -> Optional[List[Any]]:
    """Record originating envelope basis stamps whenever zero-solve reconstruction runs (B9)."""
    from struct_core import ReconstructionBasisStamp

    if not reconstructed:
        return None
    stamps: List[Any] = []
    if has_dynamic and rsa_run is not None and rsa_run.basis_env_key is not None:
        env = project.analysis_results.get(rsa_run.basis_env_key)
        if env is not None:
            stamps.append(
                ReconstructionBasisStamp(
                    envelope_key=rsa_run.basis_env_key,
                    run_kind="dynamic",
                    stiffness_basis=env.stiffness_basis,
                    second_order=(env.story_flexibility is not None or bool(env.moment_magnified)),
                    story_flexibility=env.story_flexibility,
                    stored_case_id=env.stored_case_id,
                    paired_case_id=env.paired_case_id,
                    modal_case_id=env.modal_case_id,
                    requested_mass_source_id=env.requested_mass_source_id,
                )
            )
    if not has_dynamic and static_run.basis_env_key is not None:
        env = project.analysis_results.get(static_run.basis_env_key)
        if env is not None:
            stamps.append(
                ReconstructionBasisStamp(
                    envelope_key=static_run.basis_env_key,
                    run_kind="static",
                    stiffness_basis=env.stiffness_basis,
                    second_order=(env.story_flexibility is not None or bool(env.moment_magnified)),
                    story_flexibility=env.story_flexibility,
                )
            )
    return stamps or None


def _attach_selected_metadata(
    env: Any,
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
    has_dynamic: bool,
    target_second_order: bool,
    reconstructed: bool,
    reconstructed_checks: List[Any],
) -> Any:
    """Attach stiffness basis, checks (B8), and complete C20 paired service keys (B7) atomically."""
    from struct_core import AnalysisResult

    stiffness_basis = (
        rsa_run.stiffness_basis if (has_dynamic and rsa_run is not None)
        else (static_run.stiffness_basis or env.stiffness_basis)
    )
    if reconstructed:
        drift_checks = list(rsa_run.drift_checks) if (has_dynamic and rsa_run is not None) else list(static_run.drift_checks)
        code_checks = (list(reconstructed_checks) + drift_checks) if target_second_order else drift_checks
    elif has_dynamic and rsa_run is not None:
        code_checks = list(rsa_run.stored_env_code_checks)
    else:
        code_checks = list(static_run.stored_env_code_checks)
    updates: Dict[str, Any] = {
        "carries_factored_actions": True,
        "stiffness_basis": stiffness_basis,
        "story_flexibility": (
            rsa_run.story_flexibility if (has_dynamic and rsa_run is not None and target_second_order)
            else (static_run.story_flexibility if target_second_order else None)
        ),
        "code_checks": code_checks,
    }
    if has_dynamic and rsa_run is not None:
        updates.update(
            run_kind="dynamic",
            rsa_parent_case_id=rsa_run.parent_case_id,
            paired_case_id=rsa_run.paired_case_id,
            rsa_gravity_keys=dict(rsa_run.gravity_keys),
            rsa_spectral_keys=dict(rsa_run.service_spectral_keys),
            case_fingerprint=rsa_run.case_fingerprint,
            stored_case_id=rsa_run.stored_case_id,
            drift_stability=rsa_run.drift_stability,
        )
    elif static_run.env_result is not None:
        updates.update(run_kind="static", drift_stability=static_run.drift_stability)
    return AnalysisResult.model_validate(env.model_copy(update=updates))


def _evaluate_selected_combinations(
    project: Any,
    selected_combos: List[Any],
    valid_stored: Dict[str, Any],
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
    target_second_order: bool,
) -> Tuple[List[Any], Set[str], bool, List[Any], Optional[AgentError]]:
    unsolved = [c for c in selected_combos if str(c.id) not in valid_stored]
    if unsolved and target_second_order:
        res, keys, checks, err = _reconstruct_second_order_combinations(project, selected_combos, rsa_run, static_run)
        return res, keys, True, checks, err
    case_map, key_map, spectral_ids, _ = build_raw_case_pool(rsa_run, static_run)
    comb_results: List[Any] = []
    source_keys: Set[str] = set()
    reconstructed = False
    for comb in selected_combos:
        cid = str(comb.id)
        if cid in valid_stored:
            comb_results.append(valid_stored[cid])
            source_keys.add(cid)
        else:
            reconstructed = True
            sup_res, used_keys, serr = _superpose_first_order(project, comb, case_map, key_map, spectral_ids, rsa_run)
            if serr is not None:
                return [], set(), False, [], serr
            comb_results.append(sup_res)
            source_keys.update(used_keys)
    return comb_results, source_keys, reconstructed, [], None


def resolve_selected_combinations(
    project: Any,
    selected_ids: List[str],
) -> Tuple[Optional[str], Any, List[str], Set[str], Optional[List[Any]], Optional[AgentError]]:
    """Resolve and envelope ``selected_ids`` independently of ``active_analysis_case``."""
    from struct_core.analysis_result import envelope_results
    from .loads import validate_selected_combinations

    try:
        selected_combos = validate_selected_combinations(project, selected_ids)
    except ValueError as exc:
        return None, None, [], set(), None, AgentError(error_type="invalid_input", message=str(exc))

    fps = model_fingerprints(project)
    model_rsa_ids = {
        str(ac.id)
        for ac in (getattr(project.model, "analysis_cases", None) or [])
        if getattr(ac, "type", None) == "response_spectrum"
    }
    static_combos = [c for c in selected_combos if not (set(nonzero_factors(c)) & model_rsa_ids)]
    rsa_combos = [c for c in selected_combos if (set(nonzero_factors(c)) & model_rsa_ids)]
    has_dynamic = bool(rsa_combos)

    rsa_run: Optional[ResolvedRsaRun] = None
    if has_dynamic:
        if project.seismic_criteria is None:
            return None, None, [], set(), None, AgentError(
                error_type="missing_input",
                message=(
                    "Designing response spectrum results requires Project.seismic_criteria; call "
                    "set_seismic_criteria first (ASCE 7-22 §12.2.1, ACI 318-25 Chapter 18)."
                ),
            )
        needed_rsa_ids = sorted({fid for c in rsa_combos for fid in nonzero_factors(c) if fid in model_rsa_ids})
        rsa_run, rerr = discover_directional_rsa_sources(project, needed_rsa_ids, fps)
        if rerr is not None:
            return None, None, [], set(), None, rerr

    static_run = discover_static_sources(project, fps)
    valid_stored = {
        str(comb.id): project.analysis_results[str(comb.id)]
        for comb in selected_combos
        if is_valid_stored_combination(
            project,
            comb,
            project.analysis_results.get(str(comb.id)),
            "dynamic" if (set(nonzero_factors(comb)) & model_rsa_ids) else "static",
            fps,
        )
    }
    target_second_order, berr = check_basis_compatibility(static_combos, valid_stored, rsa_run, static_run)
    if berr is not None:
        return None, None, [], set(), None, berr

    comb_results, source_keys, reconstructed, recon_checks, serr = _evaluate_selected_combinations(
        project, selected_combos, valid_stored, rsa_run, static_run, bool(target_second_order)
    )
    if serr is not None:
        return None, None, [], set(), None, serr
    recon_basis = _build_reconstruction_basis(project, rsa_run, static_run, has_dynamic, reconstructed)
    env = _attach_selected_metadata(
        envelope_results(comb_results, output_case_id="selected_combinations"),
        rsa_run, static_run, has_dynamic, bool(target_second_order), reconstructed, recon_checks,
    )
    clean_ids = [str(c.id) for c in selected_combos]
    primary_key = next((cid for cid in clean_ids if cid in source_keys), sorted(source_keys)[0])
    return primary_key, env, clean_ids, source_keys, recon_basis, None
