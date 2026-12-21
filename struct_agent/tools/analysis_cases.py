"""
Modal analysis case definition, deletion, mode-count capping, and mass-source resolution tools.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .. import defaults
from .base import AgentError, ToolResult
from .mass_sources import generated_source_problem, no_active_source_message


def _require_project_and_case_id(tool_name: str, project: Any, case_id: Any) -> Tuple[Optional[str], Optional[ToolResult]]:
    """Validate that ``project`` has a model and ``case_id`` is a non-empty string."""
    if project is None or getattr(project, "model", None) is None:
        return None, ToolResult.failure(
            tool_name,
            AgentError(
                error_type="missing_input",
                message=f"No Project supplied to {tool_name}.",
                possible_causes=["Project was never created/loaded"],
            ),
        )
    if not isinstance(case_id, str) or not case_id.strip():
        return None, ToolResult.failure(
            tool_name,
            AgentError(
                error_type="invalid_input",
                message=f"case_id must be a non-empty string, got {case_id!r}.",
            ),
        )
    return case_id.strip(), None


def _resolve_modal_case_inputs(
    model: Any,
    cid: str,
    num_modes: Optional[int],
    mass_source_id: Optional[str],
) -> Tuple[int, Optional[str], str, List[Any], set, List[str]]:
    """Resolve mode count, mass source ID, and messages for ``define_modal_analysis``."""
    applied_defaults: List[Any] = []
    overridden: set = set()
    messages: List[str] = []

    if num_modes is None:
        eff_modes = int(defaults.MODAL_NUM_MODES.value)
        applied_defaults.append(defaults.MODAL_NUM_MODES.record(cid))
    else:
        if isinstance(num_modes, bool) or not isinstance(num_modes, int) or num_modes <= 0:
            raise ValueError(f"num_modes must be a positive integer, got {num_modes!r}.")
        eff_modes = int(num_modes)
        overridden.add((defaults.MODAL_NUM_MODES.name, cid))

    defined_ids = [str(ms.id) for ms in (getattr(model, "mass_sources", None) or [])]
    eff_ms_id: Optional[str]
    if mass_source_id is not None:
        if not isinstance(mass_source_id, str) or not mass_source_id.strip():
            raise ValueError(f"mass_source_id must be a non-empty string or None, got {mass_source_id!r}.")
        ms_id = mass_source_id.strip()
        if ms_id not in defined_ids:
            raise ValueError(
                f"Mass source {ms_id!r} is not defined in model.mass_sources "
                f"(defined: {sorted(defined_ids) or 'none'}). Define it with define_mass_source first, or omit "
                "mass_source_id."
            )
        eff_ms_id = ms_id
        ms_desc = ms_id
    else:
        active = getattr(model, "mass_source", None)
        if active is not None:
            active_id = str(active.id)
            if active_id not in defined_ids:
                # Not adopted silently: a modal case names only a registered source
                raise ValueError(
                    f"Active mass source {active_id!r} is not in model.mass_sources "
                    f"(defined: {sorted(defined_ids) or 'none'}). Pass mass_source_id of a source in "
                    "model.mass_sources, or register the source with define_mass_source "
                    f"(name={active_id!r}; for 'MS_ASCE7', asce7_auto=True rebuilds the ASCE 7-22 §12.7.2 "
                    "source from the current load patterns). An older saved project holds the source this way, such "
                    "as one saved after a response spectrum or time history run before 13 December 2026."
                )
            eff_ms_id = active_id
            ms_desc = active_id
            messages.append(f"modal case {cid} uses the active mass source {active_id}")
        else:
            eff_ms_id = None
            ms_desc = "the active mass source at run time"
            messages.append(
                f"modal case {cid} uses the active mass source at run time; the model has none yet, so the case "
                "cannot run until one is defined (define_mass_source(asce7_auto=True) defines the ASCE 7-22 "
                "§12.7.2 source MS_ASCE7)"
            )
    return eff_modes, eff_ms_id, ms_desc, applied_defaults, overridden, messages


def define_modal_analysis(
    project: Any,
    case_id: str,
    num_modes: Optional[int] = None,
    mass_source_id: Optional[str] = None,
    name: Optional[str] = None,
) -> ToolResult:
    """Create or replace a ``ModalAnalysis`` case on ``project.model.analysis_cases``.

    When ``num_modes`` is omitted, applies ``defaults.MODAL_NUM_MODES`` (12) and reports it in
    ``defaults_applied``. When ``mass_source_id`` is omitted, the case names the active mass source
    (``model.mass_source``); without one it stores ``None``, the active source at run time (decision D17: a run
    without an active source is refused, and no source is built at run time). A named ``mass_source_id`` must exist
    in ``model.mass_sources``.
    """
    from struct_core import ModalAnalysis

    from .model import merge_defaults_applied

    cid, err = _require_project_and_case_id("define_modal_analysis", project, case_id)
    if err is not None:
        return err

    model = project.model
    cases = list(getattr(model, "analysis_cases", None) or [])
    existing_idx = next((i for i, ac in enumerate(cases) if str(ac.id) == cid), None)
    if existing_idx is not None and not isinstance(cases[existing_idx], ModalAnalysis):
        return ToolResult.failure(
            "define_modal_analysis",
            AgentError(
                error_type="invalid_input",
                message=(
                    f"Analysis case {cid!r} already exists as {type(cases[existing_idx]).__name__} "
                    f"(type={cases[existing_idx].type!r}); cannot replace it with a ModalAnalysis case."
                ),
            ),
        )

    try:
        eff_modes, eff_ms_id, ms_desc, applied_defaults, overridden, messages = _resolve_modal_case_inputs(
            model, cid, num_modes, mass_source_id
        )
        modal_case = ModalAnalysis(
            id=cid,
            name=name.strip() if isinstance(name, str) and name.strip() else None,
            num_modes=eff_modes,
            mass_source_id=eff_ms_id,
        )
    except ValueError as exc:
        return ToolResult.failure(
            "define_modal_analysis",
            AgentError(error_type="invalid_input", message=str(exc)),
        )

    action = "replaced" if existing_idx is not None else "created"
    if existing_idx is not None:
        cases[existing_idx] = modal_case
    else:
        cases.append(modal_case)
    model.analysis_cases = cases
    merge_defaults_applied(project, applied_defaults, overridden)

    data: Dict[str, Any] = {
        "case_id": cid,
        "action": action,
        "num_modes": eff_modes,
        "mass_source_id": eff_ms_id,
        "mass_source": ms_desc,
        "name": modal_case.name,
        "messages": messages,
    }
    if applied_defaults:
        data["defaults_applied"] = [d.model_dump() for d in applied_defaults]
    return ToolResult.success("define_modal_analysis", data=data)


def _analysis_case_references(model: Any, cid: str) -> List[Dict[str, str]]:
    """Return every RSA case, ELF load pattern, or load combination referencing analysis case ``cid``."""
    from struct_core import ResponseSpectrumAnalysis

    refs: List[Dict[str, str]] = []
    for ac in getattr(model, "analysis_cases", None) or []:
        if isinstance(ac, ResponseSpectrumAnalysis) and ac.modal_case_id is not None and str(ac.modal_case_id) == cid:
            refs.append({"kind": "response_spectrum", "id": str(ac.id), "field": "modal_case_id"})
    for lc in getattr(model, "load_cases", None) or []:
        rec = getattr(lc, "elf_record", None)
        inputs = getattr(rec, "inputs", None) if rec is not None else None
        if inputs is not None and inputs.period_modal_case_id is not None and str(inputs.period_modal_case_id) == cid:
            refs.append({"kind": "load_pattern", "id": str(lc.id), "field": "elf_record.inputs.period_modal_case_id"})
    pattern_ids = {str(lc.id) for lc in (getattr(model, "load_cases", None) or [])}
    if cid not in pattern_ids:
        for comb in getattr(model, "load_combinations", None) or []:
            if any(str(f.load_case_id) == cid for f in (getattr(comb, "factors", None) or [])):
                refs.append({"kind": "load_combination", "id": str(comb.id), "field": "factors"})
    return refs


def delete_analysis_case(project: Any, case_id: str) -> ToolResult:
    """Remove an analysis case from ``project.model.analysis_cases`` when nothing references it.

    Refused while referenced by a ``ResponseSpectrumAnalysis.modal_case_id`` or an ELF load pattern's
    ``ElfInputs.period_modal_case_id``, naming every reference. Deleting one case of a stored 100%-30% pair
    (``ResponseSpectrumAnalysis.paired_case_id``) leaves the other case unpaired, reported in
    ``data["unpaired_case_id"]``.
    """
    from .model import merge_defaults_applied

    cid, err = _require_project_and_case_id("delete_analysis_case", project, case_id)
    if err is not None:
        return err

    model = project.model
    cases = list(getattr(model, "analysis_cases", None) or [])
    idx = next((i for i, ac in enumerate(cases) if str(ac.id) == cid), None)
    if idx is None:
        existing = [str(ac.id) for ac in cases]
        return ToolResult.failure(
            "delete_analysis_case",
            AgentError(
                error_type="unknown_case",
                message=f"Analysis case {cid!r} does not exist (defined: {existing or 'none'}).",
            ),
        )

    refs = _analysis_case_references(model, cid)
    if refs:
        desc = ", ".join(f"{r['kind']} {r['id']!r} ({r['field']})" for r in refs)
        return ToolResult.failure(
            "delete_analysis_case",
            AgentError(
                error_type="invalid_input",
                message=f"Cannot delete analysis case {cid!r} because it is referenced by: {desc}.",
                possible_causes=["Update or remove the referencing RSA cases or ELF load patterns first"],
            ),
            data={"case_id": cid, "references": refs},
        )

    removed = cases.pop(idx)
    from struct_core import ResponseSpectrumAnalysis

    partner_id = removed.paired_case_id if isinstance(removed, ResponseSpectrumAnalysis) else None
    if partner_id is not None:
        p_idx = next(i for i, ac in enumerate(cases) if str(ac.id) == str(partner_id))
        cases[p_idx] = cases[p_idx].model_copy(update={"paired_case_id": None})
    model.analysis_cases = cases
    merge_defaults_applied(
        project,
        [],
        {
            (defaults.MODAL_NUM_MODES.name, cid),
            (defaults.MODAL_COMBINATION.name, cid),
            (defaults.MODAL_DAMPING_RATIO.name, cid),
            (defaults.ECCENTRICITY_RATIO.name, cid),
        },
    )
    return ToolResult.success(
        "delete_analysis_case",
        data={
            "case_id": cid,
            "deleted_type": getattr(removed, "type", None),
            "remaining_case_ids": [str(ac.id) for ac in cases],
            "unpaired_case_id": None if partner_id is None else str(partner_id),
        },
    )


def cap_modal_modes(mdf: Any, requested_modes: int) -> Tuple[int, Optional[str]]:
    """Cap ``requested_modes`` to the model's dynamic degrees of freedom (and sparse solver limit)."""
    import numpy as np

    diag_m = mdf.M.diagonal() if getattr(mdf, "is_sparse", False) else np.diag(mdf.M)
    max_m = float(np.max(diag_m)) if len(diag_m) > 0 else 0.0
    n_dyn = int(np.sum(diag_m > 1e-12 * max_m)) if max_m > 0.0 else 0
    is_sparse = bool(getattr(mdf, "is_sparse", False))
    max_solvable = min(n_dyn, max(1, mdf.ndof - 1)) if is_sparse else n_dyn
    if n_dyn <= 0 or requested_modes <= max_solvable:
        return min(requested_modes, max(1, max_solvable)), None
    if is_sparse and n_dyn >= mdf.ndof:
        return max_solvable, (
            f"Requested {requested_modes} modes, capped to {max_solvable} (dynamic DOFs: {n_dyn}; "
            f"sparse eigensolver computes at most ndof - 1 = {mdf.ndof - 1} modes)."
        )
    return max_solvable, (
        f"Requested {requested_modes} modes, capped to {max_solvable} dynamic degrees of freedom of the model."
    )


def _find_mass_source(model: Any, ms_id: str) -> Any:
    """Look up a ``MassSource`` in ``model.mass_sources`` (or ``model.mass_source``), else raise ``ValueError``."""
    for ms in getattr(model, "mass_sources", None) or []:
        if str(ms.id) == ms_id:
            return ms
    active = getattr(model, "mass_source", None)
    if active is not None and str(active.id) == ms_id:
        return active
    defined = sorted({str(ms.id) for ms in (getattr(model, "mass_sources", None) or [])})
    raise ValueError(
        f"Mass source {ms_id!r} is not defined in the model (defined: {defined or 'none'})."
    )


def resolve_dynamic_mass_source(
    project: Any,
    *,
    subject: str,
    stored_case: Optional[Any],
    explicit_mass_source: Optional[Any],
) -> Tuple[Any, str, List[str]]:
    """The ``MassSource`` of a dynamic run (``_resolve_dynamic_mass_source``), refused with ``ValueError`` when it is
    the generated source and no longer matches the load patterns (``mass_sources.generated_source_problem``)."""
    ms_obj, desc, messages = _resolve_dynamic_mass_source(
        project, subject=subject, stored_case=stored_case, explicit_mass_source=explicit_mass_source)
    problem = generated_source_problem(project, ms_obj)
    if problem is not None:
        raise ValueError(f"{subject}: {problem}")
    return ms_obj, desc, messages


def _resolve_dynamic_mass_source(
    project: Any,
    *,
    subject: str,
    stored_case: Optional[Any],
    explicit_mass_source: Optional[Any],
) -> Tuple[Any, str, List[str]]:
    """Resolve the ``MassSource`` of a dynamic run (modal, response spectrum, time history) without modifying
    ``project.model.mass_source``. The caller passes the result to the solver.

    With ``stored_case`` (a ``ModalAnalysis``: the case run, or the modal case of a response spectrum case, CSI
    Analysis Reference Manual §17.21.3), its ``mass_source_id`` applies (``None`` = the active source, as in SAP2000
    and ETABS); an explicit mass source is refused unless it names that same source. Otherwise: the explicit mass
    source, else the active ``model.mass_source``. With no source to use, ``ValueError`` names
    ``define_mass_source(asce7_auto=True)``: no source is built at run time (decision D17). ``subject`` names the run
    in the messages (e.g. ``"modal case MODAL"``). Returns the source, its description for the result, and the
    messages.
    """
    model = project.model
    messages: List[str] = []

    active = getattr(model, "mass_source", None)
    if stored_case is not None:
        # The stored case decides, with no exceptions (CSI Analysis Reference Manual §17.21.3).
        case_id = str(stored_case.id)
        case_source = stored_case.mass_source_id
        if explicit_mass_source is not None:
            exp_id = str(getattr(explicit_mass_source, "id", explicit_mass_source))
            uses = (f"mass_source_id={case_source!r}" if case_source is not None
                    else f"the active mass source ({'none' if active is None else repr(str(active.id))})")
            if exp_id != (str(case_source) if case_source is not None else str(getattr(active, "id", ""))):
                raise ValueError(
                    f"Conflicting mass sources: modal case {case_id!r} uses {uses}, vs mass_source={exp_id!r}. The "
                    "modal case decides the mass source (CSI Analysis Reference Manual §17.21.3): omit mass_source, "
                    f"or redefine the case with define_modal_analysis(case_id={case_id!r}, mass_source_id={exp_id!r})."
                )
        if case_source is not None:
            ms_obj = _find_mass_source(model, str(case_source))
            return ms_obj, str(ms_obj.id), messages
        if active is None:
            raise ValueError(no_active_source_message(f"{subject} (modal case {case_id!r}, no mass_source_id)"))
        messages.append(f"{subject} uses the active mass source {active.id} (modal case {case_id} names none)")
        if str(active.id) not in {str(ms.id) for ms in (getattr(model, "mass_sources", None) or [])}:
            messages.append(_unregistered_active_note(str(active.id)))
        return active, str(active.id), messages

    if explicit_mass_source is not None:
        ms_obj = (
            _find_mass_source(model, explicit_mass_source)
            if isinstance(explicit_mass_source, str)
            else explicit_mass_source
        )
        return ms_obj, str(getattr(ms_obj, "id", explicit_mass_source)), messages

    if active is not None:
        messages.append(f"{subject} uses the active mass source {active.id}")
        if str(active.id) not in {str(ms.id) for ms in (getattr(model, "mass_sources", None) or [])}:
            messages.append(_unregistered_active_note(str(active.id)))
        return active, str(active.id), messages
    raise ValueError(no_active_source_message(subject))


def _unregistered_active_note(active_id: str) -> str:
    """The note on an active mass source that ``model.mass_sources`` does not hold: an older saved project, such as
    one saved after a response spectrum or time history run before 13 December 2026 (which attached the
    source 'MS_ASCE7' as the active one)."""
    return (
        f"The active mass source {active_id!r} is not in model.mass_sources (an older saved project; a response "
        "spectrum or time history run before 13 December 2026 attached the ASCE 7-22 §12.7.2 source this way as "
        f"'MS_ASCE7'). Register it with define_mass_source (name={active_id!r}) to name it in a modal case."
    )


_DYNAMIC_CASE_TYPES = {"modal": "modal", "response_spectrum": "response_spectrum", "time_history": "time_history"}
_RESULT_ROW_TYPES = {"modal": "modal", "rsa": "response_spectrum", "time_history": "time_history"}


def _status_of(project: Any, result: Any, fingerprints: Any) -> Dict[str, Any]:
    """The status of one stored result: ``unknown`` without a stamp, else ``current`` or ``stale`` with the reasons
    (``model_state.stale_reasons``)."""
    from .model_state import STALE_REASONS, stale_reasons

    if result.model_fingerprint is None:
        return {"status": "unknown", "note": "the result carries no stamp (imported, or computed before stamping), "
                                             "so whether it describes the current model is not known"}
    reasons = stale_reasons(project, result, fingerprints)
    if not reasons:
        return {"status": "current"}
    return {"status": "stale", "reason_codes": reasons, "reason": "; ".join(STALE_REASONS[r] for r in reasons)}


def analysis_case_statuses(project: Any, fingerprints: Optional[Any] = None) -> ToolResult:
    """Read-only: whether each analysis case of ``project`` has a stored result, and whether it is current.

    ``fingerprints``: ``model_state.model_fingerprints(project)``, computed once by a caller that also checks results
    with ``is_current`` (the studio, once per change of its document); None: computed here. Not offered to the LLM or
    MCP clients.

    Rows (``data["rows"]``), each with ``case_id``, ``type``, ``source``, ``status`` (``not_run``, ``current``,
    ``stale``, or ``unknown``), ``result_keys`` (the keys of ``project.analysis_results`` holding the row's result),
    and for a stale row ``reason`` and ``reason_codes`` (``model_state.STALE_REASONS``: the model changed, the
    combinations changed, the case definition changed, the mass source changed, the stored case was deleted, the
    seismic criteria changed (for the runs that read them, C14), computed before per-case staleness, or computed
    before the seismic criteria had their own stamp):

    - one per load pattern (``source="load_pattern"``, ``type="static"``: the static group). Combination and
      envelope results come from the same runs and carry the same stamps, so they have no rows of their own;
    - one per stored modal, response spectrum, and time history case (``source="analysis_case"``). A result stored
      under the case's ID that was not computed from the stored case (an ad hoc run under the same ID; a time
      history case cannot be run by ID yet) is ``unknown``;
    - one per other stored result that no stored case defines (``source="ad_hoc"``): a run without a stored case,
      or one whose stored case was deleted. Keys that hold the same result object (``envelope``, ``dynamic_envelope``)
      share one row.

    A result without a stamp is ``unknown``. Nothing is computed or changed.
    """
    from .model_state import model_fingerprints

    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "analysis_case_statuses",
            AgentError(error_type="missing_input", message="No Project supplied to analysis_case_statuses.",
                       possible_causes=["Project was never created/loaded"]),
        )
    model = project.model
    results = dict(getattr(project, "analysis_results", None) or {})
    if fingerprints is None:
        fingerprints = model_fingerprints(project)
    def _canonical_key(key: Any, res: Any) -> str:
        target = str(res.analysis_case_id)
        if target != str(key) and target in results:
            target_res = results[target]
            if res is target_res or (
                res.model_fingerprint == target_res.model_fingerprint
                and res.case_fingerprint == target_res.case_fingerprint
                and res.result_type == target_res.result_type
                and res.stored_case_id == target_res.stored_case_id
                and res.run_kind == target_res.run_kind
                and res == target_res
            ):
                return target
        return str(key)

    keys_of: Dict[str, List[str]] = {}
    for key, res in results.items():
        keys_of.setdefault(_canonical_key(key, res), []).append(str(key))
    claimed: set = set()
    rows: List[Dict[str, Any]] = []

    def row(case_id: str, row_type: str, source: str, result: Any, **status: Any) -> None:
        canon = None if result is None else _canonical_key(case_id, result)
        keys = [] if canon is None else keys_of[canon]
        if canon is not None:
            claimed.add(canon)
        if result is None:
            status = {"status": "not_run"}
        elif not status:
            status = _status_of(project, result, fingerprints)
        rows.append({"case_id": case_id, "type": row_type, "source": source, **status, "result_keys": keys})

    for lc in getattr(model, "load_cases", None) or []:
        row(str(lc.id), "static", "load_pattern", results.get(str(lc.id)))
    combination_ids = {str(c.id) for c in getattr(model, "load_combinations", None) or []}
    for ac in getattr(model, "analysis_cases", None) or []:
        row_type = _DYNAMIC_CASE_TYPES.get(getattr(ac, "type", ""))
        if row_type is None:
            continue
        cid = str(ac.id)
        res = results.get(cid)
        if res is not None and res.model_fingerprint is not None and res.case_fingerprint is not None \
                and res.stored_case_id != cid:
            row(cid, row_type, "analysis_case", res, status="unknown",
                note=f"the result stored under {cid!r} was not computed from this stored case (an ad hoc run under "
                     "the same ID); run the stored case to replace it")
        else:
            row(cid, row_type, "analysis_case", res)
    for key, res in results.items():
        canon = _canonical_key(key, res)
        if canon in claimed or any(k in combination_ids for k in keys_of[canon]):
            continue  # a combination result (under any of its keys) belongs to the static group
        if canon != str(key):
            continue
        row_type = _RESULT_ROW_TYPES.get(res.result_type, "modal" if res.modal_result is not None else "static")
        row(str(key), row_type, "ad_hoc", res)

    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    status_by_id = {r["case_id"]: r["status"] for r in rows}
    combo_by_id = {str(c.id): c for c in (getattr(model, "load_combinations", None) or [])}

    def _leaf_deps(cid: str, visited: set) -> set:
        if cid in visited:
            return set()
        visited.add(cid)
        comb = combo_by_id.get(cid)
        if comb is None:
            return {cid}
        deps: set = set()
        for f in getattr(comb, "factors", []) or []:
            if abs(float(f.factor)) <= 1e-12:
                continue
            fk = str(f.load_case_id)
            if fk in combo_by_id and comb.combination_type == "envelope":
                deps.update(_leaf_deps(fk, visited))
            else:
                deps.add(fk)
        return deps

    combinations: List[Dict[str, Any]] = []
    for comb in getattr(model, "load_combinations", None) or []:
        cid = str(comb.id)
        deps = sorted(_leaf_deps(cid, set()))
        dep_statuses = [status_by_id.get(d, "not_run") for d in deps]
        if not deps:
            c_status = "not_run"
        elif "stale" in dep_statuses:
            c_status = "stale"
        elif "not_run" in dep_statuses:
            c_status = "not_run"
        elif "unknown" in dep_statuses:
            c_status = "unknown"
        else:
            c_status = "current"
        entry: Dict[str, Any] = {
            "combination_id": cid,
            "combination_type": comb.combination_type,
            "kind": comb.kind,
            "method": comb.method,
            "status": c_status,
            "dependencies": deps,
        }
        if c_status in ("stale", "not_run"):
            affected = [d for d in deps if status_by_id.get(d, "not_run") == c_status]
            entry["affected_cases"] = affected
        combinations.append(entry)

    return ToolResult.success("analysis_case_statuses", data={"rows": rows, "counts": counts, "combinations": combinations})
