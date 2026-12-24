"""Deterministic selection and evaluation of LRFD strength combinations via ``evaluate_combination`` (C32).

Never reads stored combinations or envelopes, never parses case names, labels, or suffixes, and never
depends on the displayed analysis case.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Set, Tuple

from .base import AgentError

__all__ = [
    "DesignCombinationCatalog",
    "DesignCombinationOption",
    "RequiredAnalysis",
    "SelectedDesignCheck",
    "UnresolvedDesignSelection",
    "check_selected_design",
    "describe_design_combinations",
    "resolve_selected_combinations",
]


@dataclass(frozen=True)
class DesignCombinationOption:
    combination_id: str
    eligible: bool
    ineligible_reason: Optional[str]
    category: Literal["static", "rsa", "mixed", "empty"]
    kind: str
    method: str
    generated_by: Optional[str]
    factors: Tuple[Tuple[str, float], ...]
    static_pattern_ids: Tuple[str, ...]
    rsa_case_ids: Tuple[str, ...]


@dataclass(frozen=True)
class UnresolvedDesignSelection:
    combination_id: str
    status: Literal["missing", "ineligible", "duplicate"]
    reason: str


@dataclass(frozen=True)
class DesignCombinationCatalog:
    mode: Literal["all_eligible", "selected"]
    selected_ids: Optional[Tuple[str, ...]]
    options: Tuple[DesignCombinationOption, ...]
    unresolved: Tuple[UnresolvedDesignSelection, ...]
    eligible_ids: Tuple[str, ...]


@dataclass(frozen=True)
class RequiredAnalysis:
    kind: Literal["static", "response_spectrum"]
    case_id: Optional[str]
    paired_case_id: Optional[str]
    status: Literal["missing", "stale"]
    reason: str  # why a stale result is stale; empty for a missing one

    def instruction(self) -> str:
        status = f"{self.status} ({self.reason})" if self.reason else self.status
        if self.kind == "static":
            return f"{status}: run_analysis"
        pair = "" if self.paired_case_id is None else f", paired_case_id={self.paired_case_id!r}"
        return f"{status}: run_response_spectrum(analysis_case_id={self.case_id!r}{pair})"


@dataclass(frozen=True)
class SelectedDesignCheck:
    selection_source: Literal["all_eligible", "selected"]
    combination_ids: Tuple[str, ...]
    stiffness_basis: Optional[str]
    stiffness_warnings: Tuple[str, ...]
    error: Optional[AgentError]
    analyses_to_run: Tuple[RequiredAnalysis, ...] = ()
    unreferenced_rsa_case_ids: Tuple[str, ...] = ()
    referenced_rsa_case_ids: Tuple[str, ...] = ()
    envelope: Any = None
    source_keys: Tuple[str, ...] = ()
    # First-order results of the gravity load patterns, for the beam deflections and the capacity shear of the beams
    gravity_results: Dict[str, Any] = field(default_factory=dict)


def _classify_combination_option(
    comb: Any,
    pattern_ids: Set[str],
    rsa_ids: Set[str],
) -> DesignCombinationOption:
    cid = str(comb.id)
    kind = str(comb.kind)
    method = str(comb.method)
    is_linear = comb.combination_type == "linear_add"
    eligible = kind == "strength" and method == "LRFD" and is_linear
    if eligible:
        reason = None
    elif not is_linear:
        reason = f"Envelope combinations are not designed directly (combination_type={comb.combination_type!r})."
    else:
        reason = f"Not eligible for ACI 318 strength design (kind={kind!r}, method={method!r}; ACI 318-25 §5.3)."
    factors = tuple((str(f.case_id), float(f.factor)) for f in comb.factors)
    static_ids = tuple(fid for fid, val in factors if abs(val) > 1e-12 and fid in pattern_ids)
    comb_rsa_ids = tuple(fid for fid, val in factors if abs(val) > 1e-12 and fid in rsa_ids)
    if static_ids and comb_rsa_ids:
        category: Literal["static", "rsa", "mixed", "empty"] = "mixed"
    elif comb_rsa_ids:
        category = "rsa"
    elif static_ids:
        category = "static"
    else:
        category = "empty"
    return DesignCombinationOption(
        combination_id=cid,
        eligible=eligible,
        ineligible_reason=reason,
        category=category,
        kind=kind,
        method=method,
        generated_by=comb.generated_by,
        factors=factors,
        static_pattern_ids=static_ids,
        rsa_case_ids=comb_rsa_ids,
    )


def describe_design_combinations(project: Any) -> DesignCombinationCatalog:
    """Return structured eligibility, category, and unresolved-selection data for ``project``."""
    if project is None or project.model is None:
        raise ValueError("No Project with a structural model supplied to describe_design_combinations.")
    model = project.model
    pattern_ids = {str(lc.id) for lc in model.load_patterns}
    rsa_ids = {str(ac.id) for ac in model.analysis_cases if ac.type == "response_spectrum"}
    options = tuple(_classify_combination_option(c, pattern_ids, rsa_ids) for c in model.load_combinations)
    by_id = {opt.combination_id: opt for opt in options}
    eligible_ids = tuple(opt.combination_id for opt in options if opt.eligible)

    raw_selected = project.design_preferences.combination_ids
    if raw_selected is None:
        return DesignCombinationCatalog(
            mode="all_eligible",
            selected_ids=None,
            options=options,
            unresolved=(),
            eligible_ids=eligible_ids,
        )

    selected_ids = tuple(str(cid) for cid in raw_selected)
    seen: Set[str] = set()
    unresolved: List[UnresolvedDesignSelection] = []
    for cid in selected_ids:
        if cid in seen:
            unresolved.append(UnresolvedDesignSelection(cid, "duplicate", f"Duplicate saved combination ID {cid!r}."))
            continue
        seen.add(cid)
        opt = by_id.get(cid)
        if opt is None:
            unresolved.append(
                UnresolvedDesignSelection(
                    cid,
                    "missing",
                    f"Saved combination {cid!r} no longer exists (deleted or regenerated).",
                )
            )
        elif not opt.eligible:
            unresolved.append(UnresolvedDesignSelection(cid, "ineligible", opt.ineligible_reason or "Ineligible."))
    return DesignCombinationCatalog(
        mode="selected",
        selected_ids=selected_ids,
        options=options,
        unresolved=tuple(unresolved),
        eligible_ids=eligible_ids,
    )


def _stiffness_warnings(project: Any) -> List[str]:
    """Warn for gross sections under ACI 318-25 §6.6.3.1.1 (p. 85)."""
    from struct_core import cracked_flexural_status
    from .modifiers import stiffness_refusal

    status = cracked_flexural_status(project.model)
    if status.status == "cracked":
        return []
    description = {
        "gross": "gross section stiffness",
        "partial": "partially reduced section stiffness",
        "no_concrete_frames": "no concrete frames",
    }[status.status]
    return [
        f"The design combinations were analysed with {description}. ACI 318-25 §6.6.3.1.1 requires the moments of "
        'inertia and areas of Table 6.6.3.1.1(a) or (b) for a factored-load analysis, "unless a more rigorous '
        f'analysis is used". {stiffness_refusal(status)[1]} Rerun the analysis after changing stiffness.'
    ]


def _merge_drift_and_checks(project: Any, evaluated: Any, source_keys: Tuple[str, ...]) -> Any:
    """Attach merged ASCE 7-22 drift/stability reports and checks from referenced seismic case results."""
    rsa_results = []
    elf_results = []
    for k in source_keys:
        r = project.analysis_results.get(k)
        if r is None or r.drift_stability is None:
            continue
        if r.result_type == "rsa":
            rsa_results.append(r)
        elif r.run_kind == "static":
            elf_results.append(r)
    chosen = rsa_results if rsa_results else elf_results
    if not chosen:
        return evaluated

    reports = [r.drift_stability for r in chosen]
    if len(reports) == 1:
        merged_report = reports[0]
    else:
        row_by_key: Dict[Tuple[int, str], Any] = {}
        for rep in reports:
            for row in rep.rows:
                rk = (row.story, row.direction)
                prev = row_by_key.get(rk)
                if prev is None or abs(row.design_drift) > abs(prev.design_drift):
                    row_by_key[rk] = row
        checked_reps = [rep for rep in reports if rep.status == "checked"]
        if checked_reps:
            first = checked_reps[0]
            merged_report = first.model_copy(update={
                "status": "checked",
                "unchecked_code": None,
                "unchecked_reason": None,
                "rows": [row_by_key[k] for k in sorted(row_by_key)],
            })
        else:
            merged_report = reports[0]

    existing_keys = {(c.clause, c.description) for c in evaluated.code_checks}
    best_by_key: Dict[Tuple[str, str], Any] = {}
    for r in chosen:
        for c in r.code_checks:
            ck = (c.clause, c.description)
            if ck in existing_keys:
                continue
            prev = best_by_key.get(ck)
            if prev is None or float(c.dcr or 0.0) > float(prev.dcr or 0.0):
                best_by_key[ck] = c
    return evaluated.model_copy(update={
        "drift_stability": merged_report,
        "code_checks": list(evaluated.code_checks) + list(best_by_key.values()),
    })


def resolve_selected_combinations(
    project: Any,
    selected_ids: List[str],
) -> Tuple[Any, List[str], Set[str], Tuple[RequiredAnalysis, ...], Optional[AgentError]]:
    """Evaluate ``selected_ids`` from stored case results using ``evaluate_combination_with_sources``."""
    from struct_core import CombinationFactor, LoadCombination
    from .combination_evaluation import evaluate_combination_with_sources, nonzero_factors
    from .loads import validate_selected_combinations

    try:
        selected_combos = validate_selected_combinations(project, selected_ids)
    except ValueError as exc:
        return None, [], set(), (), AgentError(error_type="invalid_input", message=str(exc))

    model_rsa_ids = {
        str(ac.id)
        for ac in (getattr(project.model, "analysis_cases", None) or [])
        if getattr(ac, "type", None) == "response_spectrum"
    }
    has_dynamic = any(set(nonzero_factors(c)) & model_rsa_ids for c in selected_combos)
    if has_dynamic and project.seismic_criteria is None:
        return None, [], set(), (), AgentError(
            error_type="missing_input",
            message=(
                "Designing response spectrum results requires Project.seismic_criteria; call "
                "set_seismic_criteria first (ASCE 7-22 §12.2.1, ACI 318-25 Chapter 18)."
            ),
        )

    transient_env = LoadCombination(
        id="selected_combinations",
        combination_type="envelope",
        factors=[CombinationFactor(case_id=str(c.id), factor=1.0) for c in selected_combos],
        kind="strength",
        method="LRFD",
    )
    try:
        env, required, source_keys = evaluate_combination_with_sources(project, transient_env)
    except ValueError as exc:
        return None, [], set(), (), AgentError(error_type="invalid_input", message=str(exc))
    if required:
        msg = "Cannot evaluate selected design combinations. Required analyses: " + "; ".join(
            dict.fromkeys(r.instruction() for r in required)
        )
        return None, [], set(), tuple(required), AgentError(error_type="invalid_input", message=msg)

    env = _merge_drift_and_checks(project, env, source_keys)
    clean_ids = [str(c.id) for c in selected_combos]
    return env, clean_ids, set(source_keys), (), None


# The seismic parameters as an engineer writes them, for the refusal text
_PARAMETER_SYMBOLS = {
    "sds": "S_DS", "sd1": "S_D1", "s1": "S_1", "tl": "T_L", "importance_factor": "I_e",
    "system_type": "seismic force-resisting system", "r_factor": "R", "cd": "C_d",
}


def differing_seismic_cases(project: Any, combination_ids: Any) -> Dict[str, List[str]]:
    """The seismic cases of the combinations ``combination_ids`` (followed through nested combinations) whose
    definition differs from ``Project.seismic_criteria`` (``struct_core.seismic_definition_differences``), with
    a text of each differing parameter for the engineer ("C_d = 4.5 (criteria 5.5)"): of an ELF pattern (an eccentric
    pattern by its centered pattern's definition), or of a response spectrum case or its spectrum function."""
    from struct_core import ResponseSpectrumAnalysis, seismic_definition_differences

    model = project.model
    rows = seismic_definition_differences(project)
    if not rows:
        return {}

    def text(value: Any) -> str:
        if value is None:
            return "not set"
        return f"{value:g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)

    by_def: Dict[str, List[str]] = {}
    for r in rows:
        by_def.setdefault(r.definition_id, []).append(
            f"{_PARAMETER_SYMBOLS[r.field]} = {text(r.definition_value)} (criteria {text(r.criteria_value)})")
    combos = {str(c.id): c for c in model.load_combinations}
    patterns = {str(lp.id): lp for lp in model.load_patterns}
    rsa = {str(ac.id): ac for ac in model.analysis_cases if isinstance(ac, ResponseSpectrumAnalysis)}
    seen: set = set()
    used: List[str] = []

    def walk(cid: str) -> None:
        if cid in seen:
            return
        seen.add(cid)
        if cid in combos:
            for f in combos[cid].factors:
                walk(str(f.case_id))
        else:
            used.append(cid)

    for cid in combination_ids:
        walk(str(cid))
    out: Dict[str, List[str]] = {}
    for cid in used:
        fields: List[str] = []
        lp = patterns.get(cid)
        if lp is not None and lp.elf_record is not None:
            root = lp.elf_record.base_case_id or cid
            fields = list(by_def.get(str(root), []))
        elif cid in rsa:
            case = rsa[cid]
            fields = list(by_def.get(cid, []))
            fields += [f"{f} of spectrum function {case.function_id}" for f in by_def.get(case.function_id, [])]
        if fields:
            out[cid] = fields
    return out


def check_selected_design(project: Any, combination_ids: Optional[List[str]] = None) -> SelectedDesignCheck:
    """Resolve and evaluate the entire design selection once, with zero FEM solves."""
    from .design_deflection import current_gravity_results
    from .model_state import is_current, model_fingerprints

    catalog = describe_design_combinations(project)
    raw = combination_ids if combination_ids is not None else project.design_preferences.combination_ids
    mode = "all_eligible" if raw is None else "selected"
    if raw is not None and (not isinstance(raw, (list, tuple)) or any(not isinstance(i, str) for i in raw)):
        error = AgentError("invalid_input", "combination_ids must be a list of strength combination IDs.")
        return SelectedDesignCheck(mode, (), None, (), error)
    ids = catalog.eligible_ids if raw is None else tuple(raw)
    if raw is None and not ids:
        error = AgentError(
            "workflow_error",
            "No eligible LRFD strength combinations. Call generate_load_combinations before analysis and design.",
        )
        return SelectedDesignCheck(mode, ids, None, (), error)

    differing = differing_seismic_cases(project, ids)
    if differing:
        detail = "; ".join(f"{cid}: " + " and ".join(fields) for cid, fields in differing.items())
        error = AgentError(
            "seismic_definition_differs",
            "The design combinations include seismic cases whose parameters differ from the project seismic criteria: "
            f"{detail}. The criteria govern the design (system limits, ACI 318 Chapter 18 frame type, ρ, E_v, allowable "
            "drift), so the cases must agree with them. Update these cases from the criteria, or change the criteria.",
            suggested_tool="fill_seismic_definition_from_criteria",
        )
        return SelectedDesignCheck(mode, ids, None, (), error)
    env, clean, keys, required, error = resolve_selected_combinations(project, list(ids))
    if error is not None:
        return SelectedDesignCheck(mode, ids, None, (), error, required)

    selected = set(ids)
    options = [o for o in catalog.options if o.combination_id in selected]
    referenced = tuple(sorted({cid for o in options for cid in o.rsa_case_ids}))
    cases = {str(c.id): c for c in project.model.analysis_cases if c.type == "response_spectrum"}
    fps = model_fingerprints(project)
    gravity_results, required = current_gravity_results(project, fps)
    if required:
        error = AgentError("invalid_input", "The beam deflections (ACI 318-25 §24.2) and the capacity shear of the beams (§18.6.5.1, §18.4.2.3) "
                           "need the results of the gravity load patterns. Required analyses: "
                           + "; ".join(f"load pattern {r.case_id!r} {r.instruction()}" for r in required))
        return SelectedDesignCheck(mode, ids, None, (), error, required)
    omitted = tuple(
        cid for cid in cases
        if cid not in referenced
        and (r := project.analysis_results.get(cid)) is not None
        and r.result_type == "rsa"
        and r.stored_case_id == cid
        and is_current(project, r, fps)
    )
    warnings = _stiffness_warnings(project)
    return SelectedDesignCheck(
        mode, tuple(clean), env.stiffness_basis, tuple(warnings), None,
        (), omitted, referenced, env, tuple(sorted(keys | gravity_results.keys())), gravity_results,
    )
