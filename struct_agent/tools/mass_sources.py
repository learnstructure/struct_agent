"""
The generated seismic mass source ``MS_ASCE7`` (decision D17 of ``struct_gui/IMPLEMENTATION_PLAN.md``, core step C15a).

The seismic mass source is defined while modeling and is visible; nothing is built at run time:

- ``create_generated_mass_source``: the model builders (``create_frame_model``, ``create_model_from_plan_draft``, and
  the studio's wizards) make ``MS_ASCE7`` the active source when they create a model: element self-mass and added
  mass, and the patterns of ASCE 7-22 §12.7.2 by load type (``struct_load.create_asce7_mass_source``: super_dead and
  partition ×1, storage_live ×0.25, snow ×0.15 where p_f > 45 psf, fluid ×1; equipment and roof gardens have no load
  type). A dead-type pattern that carries only member self-weight is not listed: its mass is the element self-mass.
- ``refresh_generated_mass_source``: rebuilds the source while it is generated (``MassSource.generated_by``), whenever
  the load patterns change. The tools that add, remove, retype, or load patterns call it through
  ``keeps_generated_mass_source``; the studio calls it once per committed edit (``ProjectDocument``). A rebuild that
  changes the source is logged ("MS_ASCE7 updated: Superimposed Dead added ×1.0"), and every rebuild names the
  dead-type patterns that carry self-weight and other loads.
- Once the engineer edits the source (``define_mass_source`` on ``MS_ASCE7``, the studio's Mass Source dialog) or
  makes another source active, it is theirs: the mark is cleared (logged once) and it is never rebuilt again.
  ``define_mass_source(asce7_auto=True)`` makes it generated again.

The run-time automatic source is gone: a run without an active mass source is refused (``no_active_source_message``).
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


def no_active_source_message(subject: str) -> str:
    """The refusal of a run that needs a mass source on a model without an active one (D17: no run-time source)."""
    return (
        f"{subject} needs the seismic mass, and the model has no active mass source (an imported or hand-made model). "
        "No mass source is built at run time. Define one: define_mass_source(asce7_auto=True) defines the ASCE 7-22 "
        f"§12.7.2 source {GENERATED_MASS_SOURCE_ID!r} (element and added mass, and the patterns by load type), kept up "
        "to date as the load patterns change; or define_mass_source with factors per load pattern."
    )


def _registered(model: Any) -> List[Any]:
    return list(getattr(model, "mass_sources", None) or [])


def generated_mass_source(model: Any) -> Optional[Any]:
    """The generated source of ``model`` (``MassSource.generated_by`` set), active or registered; None when there is
    none."""
    active = getattr(model, "mass_source", None)
    if active is not None and active.generated_by is not None:
        return active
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
    ms = create_asce7_mass_source(project.model, units=project.metadata.units, source_id=GENERATED_MASS_SOURCE_ID,
                                  name=GENERATED_MASS_SOURCE_NAME, messages=messages, **flags)
    return ms.model_copy(update={"generated_by": GENERATOR})


def _store(model: Any, ms: Any, *, active: bool) -> None:
    """Put ``ms`` in ``model.mass_sources`` (replacing the source with its ID) and, with ``active``, make it active."""
    sources = _registered(model)
    index = next((i for i, s in enumerate(sources) if str(s.id) == str(ms.id)), None)
    if index is None:
        sources.append(ms)
    else:
        sources[index] = ms
    model.mass_sources = sources
    if active:
        model.mass_source = ms


def _factor_text(factor: float) -> str:
    """A factor as the log writes it: 1.0, 0.25, 0.15."""
    return repr(float(factor))


def _factors_text(ms: Any) -> str:
    return ", ".join(f"{f.load_case_id} ×{_factor_text(f.factor)}" for f in ms.factors) or "no load pattern yet"


def create_generated_mass_source(project: Any) -> List[str]:
    """Create ``MS_ASCE7`` (generated) on the new model of ``project`` and make it the active source. Returns the log
    lines. The builders call it when they create a model."""
    ms = build_generated_mass_source(project)
    _store(project.model, ms, active=True)
    return [f"Mass source {GENERATED_MASS_SOURCE_ID} created as the active source (ASCE 7-22 §12.7.2, generated): "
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
    """Clear the generated mark of the model's generated source (the engineer edited it or made another source
    active): it is kept as it stands and never rebuilt again. Returns the line logged once; none when no source is
    generated."""
    gen = generated_mass_source(model)
    if gen is None:
        return []
    released = gen.model_copy(update={"generated_by": None})
    active = getattr(model, "mass_source", None)
    _store(model, released, active=active is not None and str(active.id) == str(gen.id))
    return [f"Mass source {gen.id} is no longer generated ({reason}): it is kept as it stands and is not rebuilt from "
            "the load patterns again. define_mass_source(asce7_auto=True) makes it generated again."]


class MassSourceRefresh(NamedTuple):
    """What ``refresh_generated_mass_source`` did: ``lines`` to log, and ``changed``: the generated source changed (its
    factors), was released (another source is active), or could not be rebuilt."""

    lines: List[str]
    changed: bool


def refresh_generated_mass_source(project: Any) -> MassSourceRefresh:
    """Rebuild the generated source of ``project`` from its current load patterns (D17). The lines: the change
    ("Mass source MS_ASCE7 updated: ..."), when there is one; why it could not be rebuilt, when the builder refuses
    (the source then stays as it was, and the runs that need it are refused); and, at every rebuild, what the builder
    reported (the snow p_f basis, the patterns left out of W) and one line per dead-type pattern with self-weight and
    other loads. When another source is active, the generated one becomes the engineer's (logged once). No lines and no
    change for a model without a generated source."""
    model = getattr(project, "model", None)
    gen = None if model is None else generated_mass_source(model)
    if gen is None:
        return MassSourceRefresh([], False)
    active = getattr(model, "mass_source", None)
    if active is None or str(active.id) != str(gen.id):
        other = "no mass source is active" if active is None else f"the active mass source is {active.id}"
        return MassSourceRefresh(release_generated_mass_source(model, other), True)
    notes: List[str] = []
    try:
        new = build_generated_mass_source(project, like=gen, messages=notes)
    except ValueError as exc:
        return MassSourceRefresh([f"Mass source {gen.id} was not updated: {exc} Until it is, an analysis that needs "
                                  "the seismic mass is refused."], True)
    lines: List[str] = []
    changes = _changes(gen, new)
    if new != gen:
        _store(model, new, active=True)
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


def migrate_mass_source(project: Any) -> List[str]:
    """Item 4 of C15a for a project saved before D17: a model without an active mass source whose modal or response
    spectrum cases or ELF patterns relied on the run-time automatic source gets ``MS_ASCE7`` created (generated) and
    active. Where an active source exists, cases and ELF patterns that relied on the automatic source (a modal case
    with ``mass_source_id`` None, an ELF pattern without a source and without pattern lists) are pointed at
    ``MS_ASCE7``, created from the load types as the engineer's source (not active), so their mass stays as before.
    Loads are not moved (superimposed dead load in a self-weight pattern stays there; the log names it). Returns the
    lines for the open messages; none when nothing relied on the automatic source."""
    from struct_core import ModalAnalysis, ResponseSpectrumAnalysis

    model = getattr(project, "model", None)
    if model is None:
        return []
    relying: List[str] = []
    modal_none = [ac for ac in getattr(model, "analysis_cases", None) or []
                  if isinstance(ac, ModalAnalysis) and ac.mass_source_id is None]
    relying += [f"modal case {ac.id}" for ac in modal_none]
    modal_ids = {str(ac.id) for ac in modal_none}
    relying += [f"response spectrum case {ac.id}" for ac in getattr(model, "analysis_cases", None) or []
                if isinstance(ac, ResponseSpectrumAnalysis)
                and (ac.modal_case_id is None or str(ac.modal_case_id) in modal_ids)]
    elf_none = []
    for lc in getattr(model, "load_cases", None) or []:
        inputs = None if lc.elf_record is None else lc.elf_record.inputs
        if inputs is None or inputs.mass_source_id is not None:
            continue
        if any(getattr(inputs, n) is not None for n in ("storage_live_cases", "partition_cases", "snow_cases",
                                                        "flat_roof_snow_pressure")):
            continue  # the pattern states its own §12.7.2 selection
        elf_none.append(lc)
    relying += [f"ELF pattern {lc.id}" for lc in elf_none]
    if not relying:
        return []
    active = getattr(model, "mass_source", None)
    registered_ids = {str(ms.id) for ms in _registered(model)}
    if active is not None and str(active.id) in registered_ids:
        return []
    taken = next((ms for ms in _registered(model) if str(ms.id) == GENERATED_MASS_SOURCE_ID), None)
    if active is None:
        if taken is not None:
            return [f"The project was saved before December 2026 (decision D17): {', '.join(relying)} used the "
                    "automatic ASCE 7-22 §12.7.2 source, which is no longer built at run time, and the model has no "
                    f"active mass source. A mass source {GENERATED_MASS_SOURCE_ID} is defined but not active, so none "
                    "was created: make one active (define_mass_source)."]
        try:
            lines = create_generated_mass_source(project)
        except ValueError as exc:
            return [f"The project was saved before December 2026 (decision D17): {', '.join(relying)} used the "
                    "automatic ASCE 7-22 §12.7.2 source, which is no longer built at run time. "
                    f"{GENERATED_MASS_SOURCE_ID} could not be created: {exc}"]
        head = (f"The project was saved before December 2026 (decision D17): {', '.join(relying)} used the automatic "
                "ASCE 7-22 §12.7.2 source, which is no longer built at run time. ")
        return [head + lines[0], *mixed_pattern_lines(model)]
    # An active source exists: the cases that used the automatic source keep it as a named source
    if taken is None:
        try:
            ms = build_generated_mass_source(project).model_copy(update={"generated_by": None})
        except ValueError as exc:
            return [f"The project was saved before December 2026 (decision D17): {', '.join(relying)} used the "
                    f"automatic ASCE 7-22 §12.7.2 source, not the active source {active.id}; "
                    f"{GENERATED_MASS_SOURCE_ID} could not be created: {exc}"]
        _store(model, ms, active=False)
    for ac in modal_none:
        index = model.analysis_cases.index(ac)
        model.analysis_cases[index] = ac.model_copy(update={"mass_source_id": GENERATED_MASS_SOURCE_ID})
    for lc in elf_none:
        lc.elf_record = lc.elf_record.model_copy(update={
            "inputs": lc.elf_record.inputs.model_copy(update={"mass_source_id": GENERATED_MASS_SOURCE_ID})})
    return [f"The project was saved before December 2026 (decision D17): {', '.join(relying)} used the automatic "
            f"ASCE 7-22 §12.7.2 source, not the active source {active.id}. They now name the source "
            f"{GENERATED_MASS_SOURCE_ID} ({'created from the load types' if taken is None else 'defined'}), so their "
            f"mass is unchanged; a case without a mass source would now use the active source.",
            *mixed_pattern_lines(model)]

