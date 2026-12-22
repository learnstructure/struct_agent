"""
The generated seismic mass source ``MS_ASCE7`` (decision D17 of ``struct_gui/IMPLEMENTATION_PLAN.md``, core step C15a).

The seismic mass source is defined while modeling and is visible; nothing is built at run time:

- ``create_generated_mass_source``: the model builders (``create_frame_model``, ``create_model_from_plan_draft``, and
  the studio's wizards) define ``MS_ASCE7`` when they create a model: element self-mass and added
  mass, and the patterns of ASCE 7-22 §12.7.2 by load type (``struct_load.create_asce7_mass_source``: super_dead and
  partition ×1, storage_live ×0.25, snow ×0.15 where p_f > 45 psf, fluid ×1; equipment and roof gardens have no load
  type). A dead-type pattern that carries only member self-weight is not listed: its mass is the element self-mass.
- ``refresh_generated_mass_source``: rebuilds the source while it is generated (``MassSource.generated_by``), whenever
  the load patterns change. The tools that add, remove, retype, or load patterns call it through
  ``keeps_generated_mass_source``; the studio calls it once per committed edit (``ProjectDocument``). A rebuild that
  changes the source is logged ("MS_ASCE7 updated: Superimposed Dead added ×1.0"), and every rebuild names the
  dead-type patterns that carry self-weight and other loads.
- Editing the generated source clears its mark.
  ``define_mass_source(asce7_auto=True)`` makes it generated again.

Runs must identify the source explicitly.
A run that reads a generated source checks that it still matches the load patterns (``generated_source_problem``):
patterns changed without a rebuild (a direct edit of ``model.load_cases`` in Python), or a rebuild the builder
refused, refuse the run with the reason. The check builds a source only to compare it; the run never uses it.
"""

from __future__ import annotations

import functools
from typing import Any, Callable, List, NamedTuple, Optional

GENERATED_MASS_SOURCE_ID = "MS_ASCE7"
GENERATOR = "asce7_mass_source"
GENERATED_MASS_SOURCE_NAME = "ASCE 7-22 Effective Seismic Weight"


def _registered(model: Any) -> List[Any]:
    return list(getattr(model, "mass_sources", None) or [])


def generated_mass_source(model: Any) -> Optional[Any]:
    """The generated source of ``model`` (``MassSource.generated_by`` set); None when there is
    none."""
    return next((ms for ms in _registered(model) if ms.generated_by is not None), None)


def build_generated_mass_source(project: Any, *, like: Optional[Any] = None,
                                messages: Optional[List[str]] = None) -> Any:
    """``MS_ASCE7`` as ``struct_load.create_asce7_mass_source`` builds it from the current load patterns, marked
    generated. ``like``: the source it replaces, whose element mass, added mass, and lateral-only choices are kept
    (default: element and added mass, all translations). Raises ``ValueError`` as the builder does (a pattern without a
    load type; a snow pattern without a recorded p_f)."""
    from struct_load import create_asce7_mass_source

    flags = dict(include_element_mass=True, include_added_mass=True, lateral_only=False)
    if like is not None:
        flags = {key: bool(getattr(like, key)) for key in flags}
    ms = create_asce7_mass_source(project.model, units=project.units, source_id=GENERATED_MASS_SOURCE_ID,
                                  name=GENERATED_MASS_SOURCE_NAME, messages=messages, **flags)
    return ms.model_copy(update={"generated_by": GENERATOR})


def _store(model: Any, ms: Any) -> None:
    sources = _registered(model)
    index = next((i for i, s in enumerate(sources) if str(s.id) == str(ms.id)), None)
    if index is None:
        sources.append(ms)
    else:
        sources[index] = ms
    model.mass_sources = sources


def _factor_text(factor: float) -> str:
    """A factor as the log writes it: 1.0, 0.25, 0.15."""
    return repr(float(factor))


def _factors_text(ms: Any) -> str:
    return ", ".join(f"{f.load_case_id} ×{_factor_text(f.factor)}" for f in ms.factors) or "no load pattern yet"


def create_generated_mass_source(project: Any) -> List[str]:
    """Create ``MS_ASCE7`` (generated) on the new model of ``project``. Returns the log
    lines. The builders call it when they create a model."""
    ms = build_generated_mass_source(project)
    _store(project.model, ms)
    return [f"Mass source {GENERATED_MASS_SOURCE_ID} created (ASCE 7-22 §12.7.2, generated): "
            f"element mass and added mass; patterns by load type: {_factors_text(ms)}. It follows the load patterns "
            "until it is edited."]


def mixed_pattern_lines(model: Any) -> List[str]:
    """The log line of each dead-type pattern that carries self-weight and other mass loads (D17)."""
    from struct_load import mixed_self_weight_patterns

    return [
        f"{cid} carries self-weight and other loads; move the other loads to a super-dead pattern so the mass "
        "source exchanges 1:1 with SAP2000 and ETABS"
        for cid in mixed_self_weight_patterns(model)
    ]


def _changes(old: Any, new: Any) -> List[str]:
    """The factor changes from ``old`` to ``new``: 'P added ×f', 'P removed', 'P ×a → ×b'."""
    before = {str(f.load_case_id): float(f.factor) for f in old.factors}
    after = {str(f.load_case_id): float(f.factor) for f in new.factors}
    out = [f"{cid} added ×{_factor_text(f)}" for cid, f in after.items() if cid not in before]
    out += [f"{cid} removed" for cid in before if cid not in after]
    out += [f"{cid} ×{_factor_text(before[cid])} → ×{_factor_text(f)}" for cid, f in after.items()
            if cid in before and abs(before[cid] - f) > 1e-12]
    return out


def release_generated_mass_source(model: Any, reason: str) -> List[str]:
    """Clear the generated mark on edit and log the change once."""
    gen = generated_mass_source(model)
    if gen is None:
        return []
    released = gen.model_copy(update={"generated_by": None})
    _store(model, released)
    return [f"Mass source {gen.id} is no longer generated ({reason}): it is kept as it stands and is not rebuilt from "
            "the load patterns again. define_mass_source(asce7_auto=True) makes it generated again."]


class MassSourceRefresh(NamedTuple):
    """What ``refresh_generated_mass_source`` did: ``lines`` to log, and ``changed``: the generated source changed (its
    factors), or could not be rebuilt."""

    lines: List[str]
    changed: bool


def refresh_generated_mass_source(project: Any) -> MassSourceRefresh:
    """Rebuild the generated source of ``project`` from its current load patterns (D17). The lines: the change
    ("Mass source MS_ASCE7 updated: ..."), when there is one; why it could not be rebuilt, when the builder refuses
    (the source then stays as it was, and the runs that need it are refused); and, at every rebuild, what the builder
    reported (the snow p_f basis, the patterns left out of W) and one line per dead-type pattern with self-weight and
    other loads. No lines and no
    change for a model without a generated source."""
    model = getattr(project, "model", None)
    gen = None if model is None else generated_mass_source(model)
    if gen is None:
        return MassSourceRefresh([], False)
    notes: List[str] = []
    try:
        new = build_generated_mass_source(project, like=gen, messages=notes)
    except ValueError as exc:
        return MassSourceRefresh([f"Mass source {gen.id} was not updated: {exc} Until it is, an analysis that needs "
                                  "the seismic mass is refused."], True)
    lines: List[str] = []
    changes = _changes(gen, new)
    if new != gen:
        _store(model, new)
    if changes:
        lines.append(f"Mass source {gen.id} updated: {'; '.join(changes)}.")
    lines += notes  # what the builder reported: the snow p_f basis, the patterns left out of W and why
    return MassSourceRefresh(lines + mixed_pattern_lines(model), new != gen)


def generated_source_problem(project: Any, ms: Any) -> Optional[str]:
    """Why the generated source ``ms`` cannot be used as it stands, or None (also for a source that is not
    generated): its factors no longer match the load patterns (they changed without a rebuild), or it cannot be
    rebuilt. The source built here is only compared; it is never used."""
    if ms is None or getattr(ms, "generated_by", None) is None:
        return None
    try:
        fresh = build_generated_mass_source(project, like=ms)
    except ValueError as exc:
        return (f"The generated mass source {ms.id} cannot be rebuilt from the load patterns: {exc} Fix the load "
                f"patterns, or define your own source (define_mass_source with name={str(ms.id)!r} and factors).")
    changes = _changes(ms, fresh)
    if not changes:
        return None
    return (f"The generated mass source {ms.id} does not match the load patterns, which changed without a rebuild "
            f"({'; '.join(changes)}). Rebuild it with define_mass_source(asce7_auto=True), or define your own source "
            f"(define_mass_source with name={str(ms.id)!r} and factors).")


def keeps_generated_mass_source(tool: Callable[..., Any]) -> Callable[..., Any]:
    """Decorate a tool that adds, removes, retypes, or loads load patterns: after a successful call, the generated
    source of the project (the tool's ``project`` argument, else the project it returns) is rebuilt, and the log lines
    are added to the result's ``messages`` and to ``mass_source_updates``."""

    @functools.wraps(tool)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = tool(*args, **kwargs)
        if not getattr(result, "ok", False) or not isinstance(result.data, dict):
            return result
        project = kwargs.get("project", args[0] if args else None)
        if getattr(project, "model", None) is None:
            project = result.data.get("project")
        lines = refresh_generated_mass_source(project).lines if project is not None else []
        if lines:
            result.data.setdefault("messages", []).extend(lines)
            result.data["mass_source_updates"] = lines
        return result

    return wrapper
