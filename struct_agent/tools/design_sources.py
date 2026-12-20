"""Structured source discovery and provenance validation for design combination selection (C29 / D23).

All source resolution reads structured ``AnalysisResult`` metadata and never parses case names,
labels, or suffixes. Results are independent of ``active_analysis_case``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from .base import AgentError
from .model_state import ModelFingerprints, is_current, model_fingerprints, same_dynamic_run


@dataclass
class ResolvedRsaRun:
    rsa_case_id_by_dir: Dict[str, str]
    directional_keys: Dict[str, str]
    directional_results: Dict[str, Any]
    service_spectral_keys: Dict[str, str]
    gravity_keys: Dict[str, str]
    gravity_results: Dict[str, Any]
    centered_by_dir: Optional[Dict[str, Any]]
    static_torsion_by_dir: Optional[Dict[str, Any]]
    extra_torsion_keys: Set[str]
    owning_env_key: Optional[str]
    basis_env_key: Optional[str]
    parent_case_id: Optional[str]
    paired_case_id: Optional[str]
    stored_case_id: Optional[str]
    modal_case_id: Optional[str]
    requested_mass_source_id: Optional[str]
    case_fingerprint: Optional[str]
    stiffness_basis: str
    story_flexibility: Optional[Dict[str, Dict[int, float]]]
    second_order: bool
    drift_stability: Any
    drift_checks: List[Any] = field(default_factory=list)
    stored_env_code_checks: List[Any] = field(default_factory=list)


@dataclass
class ResolvedStaticRun:
    case_keys: Dict[str, str]
    case_results: Dict[str, Any]
    env_key: Optional[str]
    basis_env_key: Optional[str]
    env_result: Any
    stiffness_basis: Optional[str]
    story_flexibility: Optional[Dict[str, Dict[int, float]]]
    second_order: bool
    drift_stability: Any
    drift_checks: List[Any] = field(default_factory=list)
    stored_env_code_checks: List[Any] = field(default_factory=list)


def nonzero_factors(comb: Any) -> Dict[str, float]:
    return {
        str(f.load_case_id): float(f.factor)
        for f in getattr(comb, "factors", [])
        if abs(float(f.factor)) > 1e-12
    }


def _factors_match(expected: Dict[str, float], actual: Optional[Dict[str, float]]) -> bool:
    if actual is None or set(expected) != set(actual):
        return False
    return all(abs(float(actual[k]) - expected[k]) <= 1e-9 * max(1.0, abs(expected[k])) for k in expected)


def _stamp_part(stamp: Optional[str], key: str) -> Optional[str]:
    if not stamp:
        return None
    for entry in stamp.split(";"):
        name, sep, val = entry.partition("=")
        if sep and name == key:
            return val
    return None


def _branch_keys_valid(project: Any, cid: str, stored: Any) -> bool:
    """Confirm every stored reaction/force branch key carries factors and does not collide with another combo."""
    branch_factors = getattr(stored, "combination_factors", None) or {}
    for nr in (getattr(stored, "node_results", None) or {}).values():
        rxns = getattr(nr, "combination_reactions", None) or {}
        if any(str(k) not in branch_factors for k in rxns):
            return False
    for er in (getattr(stored, "element_results", None) or {}).values():
        forces = getattr(er, "combination_forces", None) or {}
        if any(str(k) not in branch_factors for k in forces):
            return False
    if getattr(stored, "source_combination_factors", None) is not None:
        other_ids = {
            str(c.id) for c in (getattr(project.model, "load_combinations", None) or []) if str(c.id) != cid
        }
        if set(branch_factors) & other_ids:
            return False
    return True


def is_valid_stored_combination(
    project: Any,
    comb: Any,
    stored: Any,
    expected_run_kind: str,
    fps: ModelFingerprints,
) -> bool:
    """Validate result identity, provenance, currency, branch factors, and declared factors."""
    if stored is None:
        return False
    cid = str(comb.id)
    if getattr(stored, "result_type", None) != "combination":
        return False
    if str(getattr(stored, "analysis_case_id", "")) != cid:
        return False
    if getattr(stored, "carries_factored_actions", False) is not True:
        return False
    if getattr(stored, "run_kind", None) != expected_run_kind:
        return False
    if not is_current(project, stored, fps):
        return False
    src_factors = getattr(stored, "source_combination_factors", None)
    declared = (src_factors or getattr(stored, "combination_factors", None) or {}).get(cid)
    if not _factors_match(nonzero_factors(comb), declared):
        return False
    return _branch_keys_valid(project, cid, stored)


def _rsa_result_identity(res: Any) -> Tuple[Any, ...]:
    tors = getattr(res, "rsa_torsion", None)
    return (
        res.model_fingerprint,
        res.case_fingerprint,
        str(res.stored_case_id),
        res.stiffness_basis,
        tors.model_dump_json() if tors is not None else None,
    )


def _directional_belongs_to_envelope(cand: Any, env: Any) -> bool:
    """True when single-direction RSA result ``cand`` belongs to the same run as dynamic envelope ``env``."""
    if (
        cand.model_fingerprint != env.model_fingerprint
        or cand.stiffness_basis != env.stiffness_basis
        or cand.modal_case_id != env.modal_case_id
        or cand.requested_mass_source_id != env.requested_mass_source_id
        or cand.paired_case_id is not None
    ):
        return False
    if str(cand.stored_case_id) not in (str(env.rsa_parent_case_id or ""), str(env.paired_case_id or "")):
        return False
    if _stamp_part(cand.case_fingerprint, "mass_source") != _stamp_part(env.case_fingerprint, "mass_source"):
        return False
    cand_crit = _stamp_part(cand.case_fingerprint, "criteria")
    env_crit = _stamp_part(env.case_fingerprint, "criteria")
    return not (cand_crit is not None and env_crit is not None and cand_crit != env_crit)


def _collect_direction_candidates(
    project: Any,
    ac_id: str,
    d_key: str,
    fps: ModelFingerprints,
) -> List[Tuple[str, Any, Optional[str], Optional[Any]]]:
    """Return deduplicated current directional RSA candidates ``(key, res, env_key, env_res)``."""
    results = project.analysis_results
    centered_refs = {
        str(res.rsa_torsion.centered_result_id)
        for res in results.values()
        if getattr(res, "result_type", None) == "rsa"
        and getattr(res, "rsa_torsion", None) is not None
        and str(getattr(res, "stored_case_id", "")) == ac_id
        and is_current(project, res, fps)
    }
    raw: List[Tuple[str, Any, Optional[str], Optional[Any], int]] = []
    for env_key, env in results.items():
        if getattr(env, "run_kind", None) != "dynamic" or getattr(env, "result_type", None) != "envelope":
            continue
        spec_keys = getattr(env, "rsa_spectral_keys", None) or {}
        if d_key not in spec_keys or env.model_fingerprint != fps.model:
            continue
        if not same_dynamic_run(env.case_fingerprint, fps.case_fingerprint(env)):
            continue
        if ac_id not in (str(env.rsa_parent_case_id or ""), str(env.paired_case_id or "")):
            continue
        rkey = spec_keys[d_key]
        cand = results.get(rkey)
        if (
            cand is not None
            and getattr(cand, "result_type", None) == "rsa"
            and is_current(project, cand, fps)
            and _directional_belongs_to_envelope(cand, env)
        ):
            raw.append((str(rkey), cand, str(env_key), env, 0))
    for rkey, cand in results.items():
        if str(rkey) in centered_refs:
            continue
        if getattr(cand, "result_type", None) != "rsa" or getattr(cand, "run_kind", None) != "dynamic":
            continue
        if str(getattr(cand, "stored_case_id", "")) != ac_id or getattr(cand, "paired_case_id", None) is not None:
            continue
        if is_current(project, cand, fps):
            raw.append((str(rkey), cand, None, None, 1))
    by_ident: Dict[Tuple[Any, ...], Tuple[str, Any, Optional[str], Optional[Any], int]] = {}
    for entry in raw:
        ident = _rsa_result_identity(entry[1])
        prev = by_ident.get(ident)
        if prev is None or entry[4] < prev[4] or (entry[4] == prev[4] and entry[0] < prev[0]):
            by_ident[ident] = entry
    return [(k, r, ek, e) for k, r, ek, e, _ in by_ident.values()]


def _resolve_rsa_torsion_maps(
    project: Any,
    directional_results: Dict[str, Any],
    fps: ModelFingerprints,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Set[str], Optional[AgentError]]:
    results = project.analysis_results
    centered_by_dir: Dict[str, Any] = {}
    static_torsion_by_dir: Dict[str, Any] = {}
    extra_keys: Set[str] = set()
    for d_key, res in directional_results.items():
        tors = getattr(res, "rsa_torsion", None)
        if tors is None:
            continue
        c_key, t_key = str(tors.centered_result_id), str(tors.static_torsion_id)
        c_res, t_res = results.get(c_key), results.get(t_key)
        if c_res is None or not is_current(project, c_res, fps):
            return None, None, set(), AgentError(
                error_type="invalid_input",
                message=f"RSA direction '{d_key}' centered result {c_key!r} is missing or stale; rerun response spectrum.",
            )
        if t_res is None or not is_current(project, t_res, fps):
            return None, None, set(), AgentError(
                error_type="invalid_input",
                message=f"RSA direction '{d_key}' static torsion result {t_key!r} is missing or stale; rerun response spectrum.",
            )
        centered_by_dir[d_key] = c_res
        static_torsion_by_dir[d_key] = t_res
        extra_keys.update((c_key, t_key))
    if not centered_by_dir:
        return None, None, set(), None
    return centered_by_dir, static_torsion_by_dir, extra_keys, None


def _resolve_rsa_gravity(
    project: Any,
    owning_env: Any,
    stiffness_basis: str,
    fps: ModelFingerprints,
) -> Tuple[Dict[str, str], Dict[str, Any], Optional[AgentError]]:
    results = project.analysis_results
    grav_keys: Dict[str, str] = {}
    grav_res: Dict[str, Any] = {}
    if owning_env is not None and getattr(owning_env, "rsa_gravity_keys", None):
        for pat_id, rkey in owning_env.rsa_gravity_keys.items():
            cand = results.get(rkey)
            if cand is None or not is_current(project, cand, fps):
                return {}, {}, AgentError(
                    error_type="invalid_input",
                    message=f"RSA gravity source {rkey!r} for pattern {pat_id!r} is missing or stale; rerun response spectrum.",
                )
            if not same_dynamic_run(cand.case_fingerprint, owning_env.case_fingerprint):
                return {}, {}, AgentError(
                    error_type="invalid_input",
                    message=f"RSA gravity source {rkey!r} does not match owning RSA envelope {owning_env.analysis_case_id!r}.",
                )
            grav_keys[str(pat_id)] = str(rkey)
            grav_res[str(pat_id)] = cand
        return grav_keys, grav_res, None
    for lc in getattr(project.model, "load_cases", None) or []:
        cid = str(lc.id)
        for key in (lc.id, cid):
            cand = results.get(key)
            if (
                cand is not None
                and cand.run_kind == "static"
                and cand.result_type == "case"
                and cand.stiffness_basis == stiffness_basis
                and is_current(project, cand, fps)
            ):
                grav_keys[cid] = str(key)
                grav_res[cid] = cand
                break
    return grav_keys, grav_res, None


def _resolve_service_spectral_keys(
    project: Any,
    dir_keys: Dict[str, str],
    owning_env: Any,
    dir_res: Dict[str, Any],
) -> Tuple[Dict[str, str], Optional[str], Optional[str]]:
    """Return complete paired service spectral keys (B7) and originating parent/paired IDs."""
    if owning_env is not None and getattr(owning_env, "rsa_spectral_keys", None):
        return (
            dict(owning_env.rsa_spectral_keys),
            getattr(owning_env, "rsa_parent_case_id", None),
            getattr(owning_env, "paired_case_id", None),
        )
    wanted = set(dir_keys.values())
    stored_ids = {str(r.stored_case_id) for r in dir_res.values() if r.stored_case_id is not None}
    for rtype in ("envelope", "combination"):
        for res in project.analysis_results.values():
            if getattr(res, "run_kind", None) != "dynamic" or getattr(res, "result_type", None) != rtype:
                continue
            spec = getattr(res, "rsa_spectral_keys", None) or {}
            if not spec or not (set(spec.values()) & wanted):
                continue
            parent = getattr(res, "rsa_parent_case_id", None)
            paired = getattr(res, "paired_case_id", None)
            if stored_ids & {str(cid) for cid in (parent, paired) if cid is not None}:
                return dict(spec), parent, paired
    return dict(dir_keys), None, None


def _check_rsa_directions_compatible(
    dir_res: Dict[str, Any],
    env_list: List[Tuple[str, Any]],
) -> Tuple[Optional[str], bool, Optional[AgentError]]:
    bases = {r.stiffness_basis for r in dir_res.values()}
    if len(bases) > 1:
        return None, False, AgentError(
            error_type="invalid_input",
            message=f"Selected RSA directions have incompatible stiffness bases: {sorted(bases)}.",
        )
    modal_ids = {r.modal_case_id for r in dir_res.values()}
    mass_parts = {_stamp_part(r.case_fingerprint, "mass_source") for r in dir_res.values()}
    if len(modal_ids) > 1 or len(mass_parts) > 1:
        return None, False, AgentError(
            error_type="invalid_input",
            message="Selected RSA directions come from incompatible modal/mass-source runs; rerun them together.",
        )
    env_second = {(e.story_flexibility is not None or bool(e.moment_magnified)) for _, e in env_list}
    if len(env_second) > 1:
        return None, False, AgentError(
            error_type="invalid_input",
            message="Selected RSA directions mix first-order and second-order runs; rerun them with one basis.",
        )
    return next(iter(bases)), bool(env_second and next(iter(env_second))), None


def _pick_direction_results(
    project: Any,
    needed_rsa_ids: List[str],
    fps: ModelFingerprints,
) -> Tuple[Dict[str, str], Dict[str, Any], Dict[str, str], Dict[str, Tuple[str, Any]], Optional[AgentError]]:
    case_by_id = {
        str(ac.id): ac
        for ac in (getattr(project.model, "analysis_cases", None) or [])
        if getattr(ac, "type", None) == "response_spectrum"
    }
    dir_keys: Dict[str, str] = {}
    dir_res: Dict[str, Any] = {}
    rsa_id_by_dir: Dict[str, str] = {}
    envs: Dict[str, Tuple[str, Any]] = {}
    for ac_id in needed_rsa_ids:
        ac = case_by_id.get(ac_id)
        if ac is None:
            return {}, {}, {}, {}, AgentError(
                error_type="invalid_input",
                message=f"ResponseSpectrumAnalysis case {ac_id!r} is not defined in model.analysis_cases.",
            )
        d_key = str(ac.direction).strip().lower()
        cands = _collect_direction_candidates(project, ac_id, d_key, fps)
        if not cands:
            return {}, {}, {}, {}, AgentError(
                error_type="invalid_input",
                message=(
                    f"Directional RSA result for case {ac_id!r} (direction '{d_key.upper()}') is missing or stale. "
                    "Run run_response_spectrum first."
                ),
            )
        if len(cands) > 1:
            keys_list = sorted(k for k, _, _, _ in cands)
            return {}, {}, {}, {}, AgentError(
                error_type="invalid_input",
                message=(
                    f"Ambiguous directional RSA sources for case {ac_id!r}: multiple conflicting current results "
                    f"found ({keys_list}). Rerun the RSA case cleanly."
                ),
            )
        rkey, res, env_key, env_res = cands[0]
        dir_keys[d_key], dir_res[d_key], rsa_id_by_dir[d_key] = rkey, res, ac_id
        if env_key is not None and env_res is not None:
            envs[d_key] = (env_key, env_res)
    return dir_keys, dir_res, rsa_id_by_dir, envs, None


def discover_directional_rsa_sources(
    project: Any,
    needed_rsa_ids: List[str],
    fps: ModelFingerprints,
) -> Tuple[Optional[ResolvedRsaRun], Optional[AgentError]]:
    """Resolve current directional RSA sources using structured metadata alone (never active case)."""
    from struct_interpret.asce7_22.drift_stability import checks_from_drift_report

    dir_keys, dir_res, rsa_id_by_dir, envs, perr = _pick_direction_results(project, needed_rsa_ids, fps)
    if perr is not None:
        return None, perr
    env_list = list(envs.values())
    stiffness_basis, second_order, cerr = _check_rsa_directions_compatible(dir_res, env_list)
    if cerr is not None or stiffness_basis is None:
        return None, cerr
    basis_env_key = env_list[0][0] if env_list else None
    owning_env = env_list[0][1] if env_list else None
    owning_env_key = None if (owning_env is not None and not is_current(project, owning_env, fps)) else basis_env_key
    centered_by_dir, static_torsion_by_dir, extra_keys, terr = _resolve_rsa_torsion_maps(project, dir_res, fps)
    if terr is not None:
        return None, terr
    grav_keys, grav_res, gerr = _resolve_rsa_gravity(project, owning_env, stiffness_basis, fps)
    if gerr is not None:
        return None, gerr
    svc_spec, svc_parent, svc_paired = _resolve_service_spectral_keys(project, dir_keys, owning_env, dir_res)
    first_dir = next(iter(dir_res.values()))
    parent_id = svc_parent or next(iter(rsa_id_by_dir.values()))
    parent_res = project.analysis_results.get(parent_id) if parent_id else None
    drift_report = getattr(owning_env, "drift_stability", None) or getattr(parent_res, "drift_stability", None)
    # Parent RSA result stores only ASCE 7-22 drift/stability checks (never ACI second-order checks).
    if parent_res is not None and getattr(parent_res, "code_checks", None):
        drift_checks = list(parent_res.code_checks)
    elif drift_report is not None:
        drift_checks = checks_from_drift_report(project, drift_report)
    else:
        drift_checks = []
    stored_env_checks = (
        list(getattr(owning_env, "code_checks", None) or []) if owning_env is not None else list(drift_checks)
    )
    return ResolvedRsaRun(
        rsa_case_id_by_dir=rsa_id_by_dir,
        directional_keys=dir_keys,
        directional_results=dir_res,
        service_spectral_keys=svc_spec,
        gravity_keys=grav_keys,
        gravity_results=grav_res,
        centered_by_dir=centered_by_dir,
        static_torsion_by_dir=static_torsion_by_dir,
        extra_torsion_keys=extra_keys,
        owning_env_key=owning_env_key,
        basis_env_key=basis_env_key,
        parent_case_id=parent_id,
        paired_case_id=svc_paired,
        stored_case_id=getattr(owning_env, "stored_case_id", None) if owning_env is not None else first_dir.stored_case_id,
        modal_case_id=getattr(owning_env, "modal_case_id", None) if owning_env is not None else first_dir.modal_case_id,
        requested_mass_source_id=(
            getattr(owning_env, "requested_mass_source_id", None)
            if owning_env is not None
            else first_dir.requested_mass_source_id
        ),
        case_fingerprint=getattr(owning_env, "case_fingerprint", None) if owning_env is not None else first_dir.case_fingerprint,
        stiffness_basis=stiffness_basis,
        story_flexibility=getattr(owning_env, "story_flexibility", None),
        second_order=second_order,
        drift_stability=drift_report,
        drift_checks=drift_checks,
        stored_env_code_checks=stored_env_checks,
    ), None


def discover_static_sources(project: Any, fps: ModelFingerprints) -> ResolvedStaticRun:
    from struct_interpret.asce7_22.drift_stability import checks_from_drift_report

    results = project.analysis_results
    case_keys: Dict[str, str] = {}
    case_results: Dict[str, Any] = {}
    for lc in getattr(project.model, "load_cases", None) or []:
        cid = str(lc.id)
        for key in (lc.id, cid):
            cand = results.get(key)
            if cand is not None and cand.run_kind == "static" and cand.result_type == "case" and is_current(project, cand, fps):
                case_keys[cid], case_results[cid] = str(key), cand
                break
    env_key: Optional[str] = None
    env_res: Any = None
    for key, cand in results.items():
        if cand.run_kind == "static" and cand.result_type == "envelope" and is_current(project, cand, fps):
            if env_key is None or str(key) == "envelope":
                env_key, env_res = str(key), cand
    basis = getattr(env_res, "stiffness_basis", None) or next((r.stiffness_basis for r in case_results.values()), None)
    flex = getattr(env_res, "story_flexibility", None)
    drift_report = getattr(env_res, "drift_stability", None) if env_res is not None else None
    drift_checks = checks_from_drift_report(project, drift_report) if drift_report is not None else []
    return ResolvedStaticRun(
        case_keys=case_keys,
        case_results=case_results,
        env_key=env_key,
        basis_env_key=env_key,
        env_result=env_res,
        stiffness_basis=basis,
        story_flexibility=flex,
        second_order=bool(flex is not None or getattr(env_res, "moment_magnified", False)),
        drift_stability=drift_report,
        drift_checks=drift_checks,
        stored_env_code_checks=list(getattr(env_res, "code_checks", None) or []) if env_res is not None else [],
    )


def check_basis_compatibility(
    static_combos: List[Any],
    valid_stored: Dict[str, Any],
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
) -> Tuple[Optional[bool], Optional[AgentError]]:
    """Verify uniform stiffness basis and first-/second-order basis across all selected combinations."""
    stiffness_seen: Set[str] = set()
    second_order_seen: Set[bool] = set()
    for res in valid_stored.values():
        stiffness_seen.add(res.stiffness_basis)
        second_order_seen.add(res.story_flexibility is not None or bool(res.moment_magnified))
    if rsa_run is not None:
        stiffness_seen.add(rsa_run.stiffness_basis)
        second_order_seen.add(rsa_run.second_order)
    if static_combos and any(str(c.id) not in valid_stored for c in static_combos):
        if static_run.stiffness_basis is not None and not (rsa_run is not None and static_run.env_result is None):
            stiffness_seen.add(static_run.stiffness_basis)
        if static_run.env_result is not None:
            second_order_seen.add(static_run.second_order)
    if len(stiffness_seen) > 1:
        return None, AgentError(
            error_type="invalid_input",
            message=f"Selected combinations mix incompatible stiffness bases: {sorted(stiffness_seen)}.",
        )
    if len(second_order_seen) > 1:
        return None, AgentError(
            error_type="invalid_input",
            message=(
                "Selected combinations mix first-order and second-order analyses; rerun the static and/or "
                "RSA cases with the same second_order option."
            ),
        )
    return (next(iter(second_order_seen)) if second_order_seen else False), None


def build_raw_case_pool(
    rsa_run: Optional[ResolvedRsaRun],
    static_run: ResolvedStaticRun,
) -> Tuple[Dict[str, Any], Dict[str, str], List[str], Dict[str, str]]:
    """Build ``(case_map, key_map, spectral_ids, rsa_directions)`` from resolved raw cases."""
    case_map: Dict[str, Any] = dict(static_run.case_results)
    key_map: Dict[str, str] = dict(static_run.case_keys)
    spectral_ids: List[str] = []
    rsa_directions: Dict[str, str] = {}
    if rsa_run is not None:
        for pat_id, res in rsa_run.gravity_results.items():
            case_map[pat_id] = res
            key_map[pat_id] = rsa_run.gravity_keys[pat_id]
        if rsa_run.centered_by_dir is not None and rsa_run.static_torsion_by_dir is not None:
            for d_key, res in rsa_run.centered_by_dir.items():
                cid = str(res.analysis_case_id)
                case_map[cid], key_map[cid], rsa_directions[cid] = res, cid, d_key
                spectral_ids.append(cid)
            for d_key, res in rsa_run.static_torsion_by_dir.items():
                cid = str(res.analysis_case_id)
                case_map[cid], key_map[cid], rsa_directions[cid] = res, cid, d_key
        else:
            for d_key, res in rsa_run.directional_results.items():
                ac_id = rsa_run.rsa_case_id_by_dir[d_key]
                case_map[ac_id], key_map[ac_id], rsa_directions[ac_id] = res, rsa_run.directional_keys[d_key], d_key
                spectral_ids.append(ac_id)
    return case_map, key_map, spectral_ids, rsa_directions
