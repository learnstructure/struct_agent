"""Load pattern tools for struct_agent: setting load types and directions on existing patterns."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from struct_core import LoadCase, StructuralModel, check_pattern_type
from struct_load import undirected_lateral_patterns, untyped_patterns
from struct_load.engine.self_weight import carries_self_weight

from .base import AgentError, ToolResult
from .mass_sources import keeps_generated_mass_source

_ALLOWED_ENTRY_KEYS = frozenset({"pattern_id", "load_type", "direction"})


def _generated_reasons(lc: LoadCase) -> List[str]:
    """Reasons why ``lc`` is a generated pattern whose type and direction are fixed by its generator."""
    reasons: List[str] = []
    generators = sorted(
        {
            str(load.generated_by)
            for load in (*lc.point_loads, *lc.element_loads)
            if load.generated_by is not None
        }
    )
    if generators:
        reasons.append(f"holds loads made by {', '.join(generators)}")
    if lc.elf_record is not None:
        reasons.append(f"carries an elf_record ({lc.elf_record.source})")
    if lc.snow_record is not None:
        reasons.append("carries a snow_record")
    return reasons


def _resolve_pattern(model: StructuralModel, pattern_id: Any) -> LoadCase:
    """Resolve one existing load pattern by ID without letter case; refuse missing or ambiguous IDs."""
    if not isinstance(pattern_id, str) or not pattern_id.strip():
        raise ValueError(f"Each entry requires a non-empty string 'pattern_id', got {pattern_id!r}.")
    wanted = pattern_id.strip()
    matches = [lc for lc in model.load_cases if str(lc.id).lower() == wanted.lower()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        found_ids = [str(lc.id) for lc in matches]
        raise ValueError(
            f"Load pattern ID {wanted!r} is ambiguous: patterns {found_ids} differ only in letter case."
        )
    named = [str(lc.id) for lc in model.load_cases if lc.name is not None and lc.name.lower() == wanted.lower()]
    hint = f" {wanted!r} is the name of pattern {named[0]!r}; specify the pattern ID." if named else ""
    existing = [str(lc.id) for lc in model.load_cases]
    raise ValueError(
        f"Load pattern {wanted!r} does not exist; existing patterns: {existing or 'none'}.{hint}"
    )


def _validate_entries(model: StructuralModel, patterns: Any) -> List[Tuple[LoadCase, str, Optional[str]]]:
    """Validate every requested pattern update before any pattern is modified (atomic)."""
    if not isinstance(patterns, list) or not patterns:
        raise ValueError("'patterns' must be a non-empty list of {pattern_id, load_type, direction} objects.")

    seen: Dict[str, str] = {}
    validated: List[Tuple[LoadCase, str, Optional[str]]] = []
    for idx, entry in enumerate(patterns):
        if not isinstance(entry, dict):
            raise ValueError(f"patterns[{idx}] must be an object with 'pattern_id' and 'load_type'.")
        unknown_keys = sorted(set(entry) - _ALLOWED_ENTRY_KEYS)
        if unknown_keys:
            raise ValueError(
                f"patterns[{idx}] has unknown field(s) {unknown_keys}; allowed fields are "
                f"{sorted(_ALLOWED_ENTRY_KEYS)}."
            )
        if "pattern_id" not in entry:
            raise ValueError(f"patterns[{idx}] is missing required field 'pattern_id'.")
        if "load_type" not in entry:
            raise ValueError(f"patterns[{idx}] is missing required field 'load_type'.")

        lc = _resolve_pattern(model, entry["pattern_id"])
        cid = str(lc.id)
        key = cid.lower()
        if key in seen:
            raise ValueError(f"Load pattern {cid!r} is listed more than once.")
        seen[key] = cid

        load_type = entry["load_type"]
        # direction is optional for non-lateral load types and defaults to None when omitted
        direction = entry.get("direction")

        reasons = _generated_reasons(lc)
        if reasons and (load_type, direction) != (lc.load_type, lc.direction):
            raise ValueError(
                f"Load pattern {cid!r} is a generated pattern ({'; '.join(reasons)}); its load_type "
                f"({lc.load_type!r}) and direction ({lc.direction!r}) cannot be changed."
            )

        check_pattern_type(cid, load_type, direction, lc.self_weight_multiplier)
        if load_type != "dead" and carries_self_weight(lc):
            raise ValueError(f"Self-weight goes into a dead pattern only; {cid!r} is a {load_type} pattern.")

        if lc.eccentricity_ratio is not None and lc.eccentricity_ratio > 0.0 and lc.eccentricity_axis is not None:
            if direction == lc.eccentricity_axis:
                raise ValueError(
                    f"Load pattern {cid!r} has eccentricity_axis {lc.eccentricity_axis!r}, which must be "
                    f"perpendicular to load direction {direction!r}."
                )

        validated.append((lc, load_type, direction))
    return validated


def _all_mass_sources(model: StructuralModel) -> List[Any]:
    """The active mass source and the defined ones, each object once."""
    sources = ([model.mass_source] if model.mass_source is not None else []) + list(model.mass_sources)
    unique: List[Any] = []
    for ms in sources:
        if not any(ms is seen for seen in unique):
            unique.append(ms)
    return unique


def _post_change_report(
    model: StructuralModel, changed: List[Dict[str, Any]]
) -> Tuple[List[str], List[str], List[str], List[str], List[str]]:
    """Compute remaining untyped/undirected patterns, affected generated combinations/mass sources, and messages."""
    remaining_untyped = untyped_patterns(model)
    remaining_undirected = undirected_lateral_patterns(model)
    changed_ids = {row["pattern_id"] for row in changed}
    affected_generated_combinations = [
        str(c.id)
        for c in model.load_combinations
        if c.generated_by is not None and any(str(f.load_case_id) in changed_ids for f in c.factors)
    ]
    affected_mass_sources = [
        str(ms.id)
        for ms in _all_mass_sources(model)
        if any(str(f.load_case_id) in changed_ids for f in ms.factors)
    ]

    messages: List[str] = []
    if affected_generated_combinations:
        messages.append(
            f"Generated load combination(s) {affected_generated_combinations} reference a changed pattern and "
            "were not regenerated; run generate_load_combinations again to update them."
        )
    if affected_mass_sources:
        messages.append(
            f"Mass source(s) {affected_mass_sources} reference a changed pattern and were not updated; "
            "run define_mass_source again if their load-to-mass factors should change."
        )
    if remaining_untyped:
        messages.append(f"Load pattern(s) still without a load_type: {remaining_untyped}.")
    if remaining_undirected:
        messages.append(f"Wind or seismic load pattern(s) still without a direction 'x' or 'y': {remaining_undirected}.")
    return remaining_untyped, remaining_undirected, affected_generated_combinations, affected_mass_sources, messages


@keeps_generated_mass_source
def set_load_pattern_types(project: Any, patterns: List[Dict[str, Any]]) -> ToolResult:
    """Set the ``load_type`` and ``direction`` of existing load patterns on ``project.model``.

    Parameters
    ----------
    project : Project
        Active project container holding ``model.load_cases``.
    patterns : list of dict
        List of ``{"pattern_id": str, "load_type": str, "direction": Optional[str]}`` entries.

    Returns
    -------
    ToolResult
        Lists changed patterns (old → new type and direction), remaining ``untyped_patterns`` and
        ``undirected_lateral_patterns``, and any generated combinations or mass sources that reference a
        changed pattern (noting that ``generate_load_combinations`` / ``define_mass_source`` should be run again).
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "set_load_pattern_types",
            AgentError(
                error_type="missing_input",
                message="No valid Project or StructuralModel provided to set_load_pattern_types.",
            ),
        )

    model = project.model
    try:
        validated = _validate_entries(model, patterns)
    except ValueError as exc:
        return ToolResult.failure(
            "set_load_pattern_types",
            AgentError(error_type="invalid_input", message=str(exc)),
        )

    changed: List[Dict[str, Any]] = []
    unchanged: List[str] = []
    for lc, new_type, new_dir in validated:
        old_type, old_dir = lc.load_type, lc.direction
        if (old_type, old_dir) == (new_type, new_dir):
            unchanged.append(str(lc.id))
            continue
        lc.load_type = new_type
        lc.direction = new_dir
        changed.append({
            "pattern_id": str(lc.id),
            "old_load_type": old_type,
            "new_load_type": new_type,
            "old_direction": old_dir,
            "new_direction": new_dir,
        })

    (
        remaining_untyped,
        remaining_undirected,
        affected_generated_combinations,
        affected_mass_sources,
        messages,
    ) = _post_change_report(model, changed)

    data: Dict[str, Any] = {
        "changed": changed,
        "untyped_patterns": remaining_untyped,
        "undirected_lateral_patterns": remaining_undirected,
        "affected_generated_combinations": affected_generated_combinations,
        "affected_mass_sources": affected_mass_sources,
    }
    if unchanged:
        data["unchanged"] = unchanged
    if messages:
        data["messages"] = messages

    return ToolResult.success(
        "set_load_pattern_types",
        data=data,
        next_suggested_stage="LOADS_APPLIED",
    )
