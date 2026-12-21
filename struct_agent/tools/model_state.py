"""
Which state of the model an analysis result describes (per-case staleness, studio plan C8, decision D2).

Stored analysis results are not invalidated when the model changes, so a design check could combine the
current section capacities with the demands of an earlier model (resized sections, new loads). Analysis tools
stamp every result they produce in two parts; ``run_design`` refuses a result whose stamp no longer matches the
model.

- ``AnalysisResult.model_fingerprint`` (``model_fingerprint``): what every analysis shares. The model without its
  metadata, analysis cases, mass sources (active and defined), and load combinations; the units.
- ``AnalysisResult.case_fingerprint``: what this run depends on beyond that, as named parts (``part=hash;...``), so
  that a stale result can say why. A static run (``run_kind="static"``): ``combinations`` (the load combinations),
  ``mass_source`` (the mass sources the ELF patterns use, and the mass sources of the modal cases they name), and
  ``case`` (the modal cases the ELF patterns name for their period, ``ElfInputs.period_modal_case_id``); the ELF
  story forces that every static run recomputes depend on these. A dynamic run (``run_kind="dynamic"``: modal,
  response spectrum, time history): ``case`` (the stored case it ran, ``stored_case_id``, and the modal case a
  response spectrum used, ``modal_case_id``) and ``mass_source`` (the content of the source the run resolved with
  ``resolve_dynamic_mass_source``).
- One criteria part in every case stamp, for what the run read of ``Project.seismic_criteria`` (C14). ``criteria``:
  all of the criteria, read by a static run of a model with struct_load ELF patterns (``recompute_generated_loads``
  recomputes their story forces from the criteria; the ELF drift checks of a cracked run read C_d and I_e) and by a
  design-level response spectrum run (D14: R and I_e at run time; the design spectrum; the §12.9.1.4 V; the drift
  checks). ``combination_criteria``: the values the ASCE 7-22 combinations of a response spectrum design envelope
  read (``dynamics.envelope_criteria``: S_DS, the SDC, the E_v policy, and rho), for an elastic response spectrum
  run that builds the envelope. ``criteria=-``: the run read none of them (a modal or time history run, a static
  run without ELF patterns, an elastic response spectrum run without a design envelope).

Ad hoc runs also record run_inputs (C23), a digest of the resolved inputs outside the model and C21
fields. Stored cases keep their case definitions instead. A pre-C23 ad hoc stamp needs one rerun.

Design and detailing results keep the stamps of the analyses used (C21) and
``design_fingerprint`` (the model with its mass sources and load
combinations, without the active mass source and the analysis cases; the seismic criteria), as before per-case
staleness: Chapter 18 design reads the criteria.

A result stamped before C14 has no criteria part, and its ``model_fingerprint`` holds the criteria: it is stale
(``BEFORE_CRITERIA_PART``) until it is run again, whatever changed since.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Optional, Tuple

DYNAMIC_RESULT_TYPES = ("modal", "rsa", "time_history")
STATIC, DYNAMIC = "static", "dynamic"

# The reasons a result is stale (stale_reasons), with the text reported for each
MODEL_CHANGED = "model_changed"
COMBINATIONS_CHANGED = "combinations_changed"
CASE_CHANGED = "case_definition_changed"
MASS_SOURCE_CHANGED = "mass_source_changed"
CASE_DELETED = "stored_case_deleted"
CRITERIA_CHANGED = "seismic_criteria_changed"
BEFORE_PER_CASE = "computed_before_per_case_staleness"
BEFORE_CRITERIA_PART = "computed_before_criteria_staleness"
SOURCE_RERUN = "source_analysis_rerun"
SOURCE_STALE = "source_analysis_stale"
SOURCE_REMOVED = "source_analysis_removed"
BEFORE_DESIGN_SOURCE = "before_design_source"
RUN_INPUTS = "run_inputs"
BEFORE_RUN_INPUTS = "computed_before_run_inputs"
RUN_INPUTS_CHANGED = "run_inputs_changed"
STALE_REASONS: Dict[str, str] = {
    BEFORE_RUN_INPUTS: "computed before ad hoc runs recorded their inputs; re-run",
    RUN_INPUTS_CHANGED: "the ad hoc run was repeated with other inputs",
    SOURCE_RERUN: "the source analysis was rerun with other options",
    SOURCE_STALE: "the source analysis is stale ({reason})",
    SOURCE_REMOVED: "the source analysis result was removed",
    BEFORE_DESIGN_SOURCE: "made before designs recorded their analysis; run the design again",
    MODEL_CHANGED: "the model changed",
    COMBINATIONS_CHANGED: "the load combinations changed",
    CASE_CHANGED: "the case definition changed",
    MASS_SOURCE_CHANGED: "the mass source changed",
    CASE_DELETED: "the stored case was deleted",
    CRITERIA_CHANGED: "the seismic criteria changed",
    BEFORE_PER_CASE: "computed before per-case staleness; re-run",
    BEFORE_CRITERIA_PART: "computed before the seismic criteria had their own stamp; re-run",
}

# What a run read of Project.seismic_criteria: the name of its criteria part (C14)
CRITERIA_ALL = "criteria"
CRITERIA_COMBINATIONS = "combination_criteria"
_CRITERIA_PARTS = (CRITERIA_ALL, CRITERIA_COMBINATIONS)
_NOT_READ = "-"  # the value of the criteria part of a run that read none of them

_REASON_OF_PART = {"combinations": COMBINATIONS_CHANGED, "case": CASE_CHANGED, "mass_source": MASS_SOURCE_CHANGED,
                   CRITERIA_ALL: CRITERIA_CHANGED, CRITERIA_COMBINATIONS: CRITERIA_CHANGED}

_SHARED_EXCLUDE = {"metadata", "analysis_cases", "mass_source", "mass_sources", "load_combinations"}
_DESIGN_EXCLUDE = {"metadata", "analysis_cases", "mass_source"}
_MISSING = "<missing>"


def _hash(parts: Any) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()


def _fingerprint(project: Any, exclude: set, *, with_criteria: bool, with_design_combos: bool) -> str:
    # Preserve the pre-C28 stamp when no section has a property assignment.
    fields = dict.fromkeys(exclude, True)
    if not any(section.stiffness_modifiers for section in project.model.sections):
        fields["sections"] = {"__all__": {"stiffness_modifiers"}}
    texts = [project.model.model_dump_json(exclude=fields)]
    if with_criteria:
        criteria = getattr(project, "seismic_criteria", None)
        texts.append("" if criteria is None else criteria.model_dump_json())
    # The model already captures all eligible combinations. Only explicit selections need an additional stamp.
    if with_design_combos:
        method = getattr(project, "second_order_method", None)
        if method is not None:
            texts.append("second_order_method=" + method)
        design_combos = getattr(project, "design_combinations", None)
        if design_combos is not None:
            texts.append("design_combinations=" + json.dumps(sorted(design_combos)))
    texts.append(str(getattr(project.metadata, "units", "")))
    return _hash(texts)


def model_fingerprint(project: Any) -> str:
    """The part of every analysis result's stamp that all analyses share (``AnalysisResult.model_fingerprint``): the
    structural model without its metadata, analysis cases, mass sources (active and defined), and load combinations;
    and the units. ``Project.seismic_criteria`` is a case part of the runs that read it (C14)."""
    return _fingerprint(project, _SHARED_EXCLUDE, with_criteria=False, with_design_combos=False)


def design_fingerprint(project: Any) -> str:
    """The stamp of design and detailing results (``DesignResult.model_fingerprint``): the model with its defined
    mass sources and load combinations, without the active mass source and the analysis cases; the seismic
    criteria, which Chapter 18 design reads; ``Project.design_combinations`` (C29, invalidating designs only);
    and the units. Source runs are checked separately."""
    return _fingerprint(project, _DESIGN_EXCLUDE, with_criteria=True, with_design_combos=True)


def _json(obj: Any) -> str:
    return _MISSING if obj is None else obj.model_dump_json()


def _stored_case(model: Any, case_id: Optional[str]) -> Any:
    if case_id is None:
        return None
    return next((ac for ac in getattr(model, "analysis_cases", None) or [] if str(ac.id) == str(case_id)), None)


def _named_mass_source(model: Any, ms_id: str) -> str:
    """The content of the mass source ``ms_id`` as the analyses find it (``model.mass_sources``, else the active
    source), or a marker when the model no longer defines it."""
    from .analysis_cases import _find_mass_source

    try:
        return _mass_source_text(_find_mass_source(model, ms_id))
    except ValueError:
        return _MISSING


def _mass_source_text(ms: Any) -> str:
    """The content of a mass source for a stamp: what gives the mass, without the generated mark (D17), so that the
    engineer taking over an unchanged ``MS_ASCE7`` leaves the results current."""
    return ms.model_dump_json(exclude={"generated_by"})


def _active_mass_source(model: Any) -> str:
    """The content of the active mass source (what an ELF pattern or modal case without a source uses), or a marker
    when there is none."""
    active = getattr(model, "mass_source", None)
    return _MISSING if active is None else _mass_source_text(active)


def _join(parts: Dict[str, Optional[str]]) -> str:
    """The case stamp of these part texts; a text of None (a criteria part the run did not read) is ``-``."""
    return ";".join(f"{name}={_NOT_READ if text is None else _hash([text])}" for name, text in parts.items())


def _split(stamp: str) -> Dict[str, str]:
    parts: Dict[str, str] = {}
    for entry in stamp.split(";"):
        name, sep, value = entry.partition("=")
        if sep:
            parts[name] = value
    return parts


def same_dynamic_run(stamp_a: Optional[str], stamp_b: Optional[str]) -> bool:
    """True when two dynamic ``case_fingerprint`` strings match on every part except ``combinations``.

    Allows RSA gravity results (no ``combinations`` part) to match their RSA design envelope and stored
    explicit RSA combinations (which carry ``combinations`` for B1 currency)."""
    if stamp_a is None or stamp_b is None:
        return stamp_a == stamp_b
    a = {k: v for k, v in _split(stamp_a).items() if k != "combinations"}
    b = {k: v for k, v in _split(stamp_b).items() if k != "combinations"}
    return a == b


def _rsa_combination_stamp_text(project: Any, result: Any) -> Optional[str]:
    """Dependency text for the ``combinations`` part of a stored dynamic RSA envelope or combination.

    Returns ``None`` for raw directional RSA results, gravity cases, modal/time-history runs, ad hoc runs,
    and internal-generation RSA envelopes with no explicit RSA combinations in ``model.load_combinations``.
    """
    if _run_kind(result) != DYNAMIC or result.stored_case_id is None:
        return None
    rtype = getattr(result, "result_type", None)
    if rtype not in ("combination", "envelope"):
        return None

    from .dynamics import explicit_rsa_envelope_combinations

    model = project.model
    case_by_id = {str(ac.id): ac for ac in (getattr(model, "analysis_cases", None) or [])}
    rsa_case_id_by_dir: Dict[str, str] = {}
    for cid in (result.stored_case_id, getattr(result, "paired_case_id", None)):
        if cid is None:
            continue
        ac = case_by_id.get(str(cid))
        if ac is not None and getattr(ac, "type", None) == "response_spectrum":
            d_key = str(ac.direction).strip().lower()
            if d_key in ("x", "y"):
                rsa_case_id_by_dir[d_key] = str(ac.id)
    if not rsa_case_id_by_dir:
        return None

    explicit_candidates, eligible_gravity, eligible_rsa, _ = explicit_rsa_envelope_combinations(
        model, rsa_case_id_by_dir
    )
    if rtype == "envelope":
        if not explicit_candidates:
            return None
        included = eligible_gravity + eligible_rsa
        if not included:
            return "<explicit_none_eligible>"
        return "\x1e".join(c.model_dump_json(exclude={"generated_by"}) for c in included)

    # rtype == "combination"
    comb = next(
        (c for c in (getattr(model, "load_combinations", None) or []) if str(c.id) == str(result.analysis_case_id)),
        None,
    )
    rsa_ids = set(rsa_case_id_by_dir.values())
    if comb is None or getattr(comb, "kind", None) != "strength" or getattr(comb, "method", None) != "LRFD":
        return _MISSING
    if not any(str(f.load_case_id) in rsa_ids and abs(float(f.factor)) > 1e-12 for f in getattr(comb, "factors", [])):
        return _MISSING
    base_text = comb.model_dump_json(exclude={"generated_by"})
    if getattr(result, "moment_magnified", False) or getattr(result, "story_flexibility", None) is not None:
        env_text = "\x1e".join(c.model_dump_json(exclude={"generated_by"}) for c in (eligible_gravity + eligible_rsa))
        return base_text + "\x1d" + env_text
    return base_text


def _criteria_part(project: Any, read: Optional[str]) -> Dict[str, Optional[str]]:
    """The criteria part of a run that read ``read`` of ``Project.seismic_criteria`` (``CRITERIA_ALL``,
    ``CRITERIA_COMBINATIONS``, or None for none of them). A run that found no criteria read their absence: setting
    them later stales it. ``SeismicCriteria.sources`` (where each value came from) is not hashed: no analysis reads
    it, so restating a value as the user's leaves the results current."""
    if read is None:
        return {CRITERIA_ALL: None}
    criteria = getattr(project, "seismic_criteria", None)
    if read == CRITERIA_ALL:
        return {CRITERIA_ALL: _MISSING if criteria is None else criteria.model_dump_json(exclude={"sources"})}
    if read != CRITERIA_COMBINATIONS:
        raise ValueError(f"criteria_read must be {CRITERIA_ALL!r}, {CRITERIA_COMBINATIONS!r}, or None, got {read!r}.")
    if criteria is None:
        return {CRITERIA_COMBINATIONS: _MISSING}
    from .dynamics import envelope_criteria

    return {CRITERIA_COMBINATIONS: json.dumps(envelope_criteria(criteria), sort_keys=True, default=str)}


def _criteria_read_of(case_stamp: str) -> Optional[str]:
    """What of the criteria the run of ``case_stamp`` read, from the name and value of its criteria part."""
    parts = _split(case_stamp)
    if CRITERIA_COMBINATIONS in parts:
        return CRITERIA_COMBINATIONS
    return None if parts.get(CRITERIA_ALL, _NOT_READ) == _NOT_READ else CRITERIA_ALL


def _static_parts(project: Any) -> Dict[str, Optional[str]]:
    """What a static run depends on beyond the shared stamp. The ELF story forces it recomputes
    (``recompute_generated_loads``) read the mass source each centered struct_load ELF pattern names
    (``ElfInputs.mass_source_id``; None is the active source, or the §12.7.2 selection of the pattern's lists, built
    from the load patterns of the shared stamp),
    the modal case that gives its period (``ElfInputs.period_modal_case_id``) with that case's mass source, and the
    seismic criteria (site values, I_e, the system of each direction; ``criteria``). A model without such patterns
    reads none of the criteria (``criteria=-``): an imported ELF pattern keeps its loads, and the ELF drift checks of
    a cracked run need the patterns that ``apply_seismic_loads`` made."""
    from struct_core import ModalAnalysis

    from .generated_loads import _ELF_LISTS, _elf_groups

    model = project.model
    combinations = [c.model_dump_json() for c in getattr(model, "load_combinations", None) or []]
    sources: List[str] = []
    cases: List[str] = []
    roots, _, _, _ = _elf_groups(model)
    for lc in roots:
        inputs = lc.elf_record.inputs
        if inputs is None:
            continue
        if inputs.mass_source_id is not None:
            sources.append(f"{lc.id}:{inputs.mass_source_id}:{_named_mass_source(model, inputs.mass_source_id)}")
        elif not any(getattr(inputs, n) is not None for n in _ELF_LISTS):
            sources.append(f"{lc.id}:active:{_active_mass_source(model)}")
        if inputs.period_modal_case_id is not None:
            case = _stored_case(model, inputs.period_modal_case_id)
            cases.append(f"{lc.id}:{inputs.period_modal_case_id}:{_json(case)}")
            if isinstance(case, ModalAnalysis) and case.mass_source_id is not None:
                sources.append(f"{case.id}:{case.mass_source_id}:{_named_mass_source(model, case.mass_source_id)}")
            elif isinstance(case, ModalAnalysis):
                sources.append(f"{case.id}:active:{_active_mass_source(model)}")
    return {"combinations": "\x1e".join(combinations), "mass_source": "\x1e".join(sources),
            "case": "\x1e".join(cases), **_criteria_part(project, CRITERIA_ALL if roots else None)}


def _dynamic_parts(
    project: Any,
    stored_case_id: Optional[str],
    modal_case_id: Optional[str],
    requested_mass_source_id: Optional[str],
    mass_source: Any = None,
    paired_case_id: Optional[str] = None,
    *,
    criteria_read: Optional[str],
) -> Dict[str, Optional[str]]:
    """What a dynamic run depends on beyond the shared stamp: the stored case(s) it ran and the modal case a response
    spectrum used (their definitions), the mass source the run resolves (``resolve_dynamic_mass_source``: the
    source of the modal case that drives the run, else the requested source, else the active one), and what it read of the seismic criteria (``criteria_read``, recorded by the run: a modal or
    time history run reads none). ``mass_source``: the source object the run was given, when the model need not
    hold it (stamping only; a check finds ``requested_mass_source_id`` in the model)."""
    from struct_core import ModalAnalysis, ResponseSpectrumAnalysis

    from .analysis_cases import resolve_dynamic_mass_source

    model = project.model
    stored = _stored_case(model, stored_case_id)
    paired = _stored_case(model, paired_case_id)
    modal = _stored_case(model, modal_case_id)
    cases = []
    if stored_case_id is not None:
        cases.append(f"stored:{stored_case_id}:{_json(stored)}")
    if paired_case_id is not None:
        cases.append(f"paired:{paired_case_id}:{_json(paired)}")
    if modal_case_id is not None:
        cases.append(f"modal:{modal_case_id}:{_json(modal)}")

    if modal_case_id is not None:
        driving = modal
        missing_driver = not isinstance(driving, ModalAnalysis)
    elif stored_case_id is not None:
        if isinstance(stored, ModalAnalysis):
            driving = stored
            missing_driver = False
        elif isinstance(stored, ResponseSpectrumAnalysis):
            driving = None
            missing_driver = False
        else:
            driving = None
            missing_driver = True
    else:
        driving = None
        missing_driver = False

    if missing_driver or (paired_case_id is not None and not isinstance(paired, ResponseSpectrumAnalysis)):
        source = _MISSING  # the case that decides the mass source is gone (or no longer of the expected type)
    else:
        explicit = None
        if driving is None:
            explicit = mass_source if mass_source is not None else requested_mass_source_id
        try:
            obj, desc, _ = resolve_dynamic_mass_source(project, subject="stamp", stored_case=driving,
                                                       explicit_mass_source=explicit)
            source = f"{desc}:{_mass_source_text(obj)}"
        except Exception:  # the source cannot be resolved now: it differs from the one the run used
            source = _MISSING
    return {"case": "\x1e".join(cases), "mass_source": source, **_criteria_part(project, criteria_read)}


class ModelFingerprints:
    """The fingerprints of one state of a project, each computed once, for many ``is_current`` checks of its results
    (a view that marks each stored result as current or stale). ``model_fingerprints(project)`` computes the shared
    and design stamps and the static case parts at once; the dynamic case parts are computed per run reference
    (stored case, modal case, requested mass source) at their first check."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self._model: Optional[str] = None
        self._design: Optional[str] = None
        self._static: Optional[Dict[str, Optional[str]]] = None
        self._dynamic: Dict[Tuple[Optional[str], ...], Dict[str, Optional[str]]] = {}

    @property
    def model(self) -> str:
        """``model_fingerprint`` of the project."""
        if self._model is None:
            self._model = model_fingerprint(self.project)
        return self._model

    @property
    def design(self) -> str:
        """``design_fingerprint`` of the project."""
        if self._design is None:
            self._design = design_fingerprint(self.project)
        return self._design

    @property
    def static_parts(self) -> Dict[str, Optional[str]]:
        """The texts of the static case parts (hashed by ``case_fingerprint``)."""
        if self._static is None:
            self._static = _static_parts(self.project)
        return self._static

    def dynamic_parts(
        self,
        stored_case_id: Optional[str],
        modal_case_id: Optional[str],
        requested_mass_source_id: Optional[str],
        paired_case_id: Optional[str] = None,
        *,
        criteria_read: Optional[str],
    ) -> Dict[str, Optional[str]]:
        """The texts of the dynamic case parts of a run with these references and ``criteria_read``
        (``stamp_results``)."""
        key = (stored_case_id, paired_case_id, modal_case_id, requested_mass_source_id, criteria_read)
        if key not in self._dynamic:
            self._dynamic[key] = _dynamic_parts(
                self.project, stored_case_id, modal_case_id, requested_mass_source_id, paired_case_id=paired_case_id,
                criteria_read=criteria_read,
            )
        return self._dynamic[key]

    def case_fingerprint(self, result: Any) -> str:
        """The ``case_fingerprint`` that ``result`` would carry if its run were repeated on the project now. What a
        dynamic run read of the criteria is a property of the run (design level, design envelope), recorded by the
        name and value of its criteria part; a static run's follows from the model."""
        if _run_kind(result) == DYNAMIC:
            parts = dict(self.dynamic_parts(
                result.stored_case_id,
                result.modal_case_id,
                result.requested_mass_source_id,
                paired_case_id=getattr(result, "paired_case_id", None),
                criteria_read=_criteria_read_of(result.case_fingerprint or ""),
            ))
            comb_text = _rsa_combination_stamp_text(self.project, result)
            if comb_text is not None:
                parts["combinations"] = comb_text
        else:
            parts = self.static_parts
        expected = _join(parts)
        if result.stored_case_id is None:
            # Run arguments are immutable provenance, not properties of today's model. A retained
            # result can also be checked against the replacement stored under its own case ID.
            latest = self.project.analysis_results.get(result.analysis_case_id)
            reference = result if latest is None or latest.stored_case_id is not None else latest
            digest = _split(reference.case_fingerprint or "").get(RUN_INPUTS)
            if digest is not None:
                expected += f";{RUN_INPUTS}={digest}"
        return expected


def model_fingerprints(project: Any) -> ModelFingerprints:
    """The fingerprints of ``project`` as it stands, for many ``is_current`` checks of its results; the shared and
    design stamps and the static case parts are computed here, once."""
    fingerprints = ModelFingerprints(project)
    fingerprints.model, fingerprints.design, fingerprints.static_parts  # noqa: B018 (computed now)
    return fingerprints


def _run_kind(result: Any) -> str:
    kind = getattr(result, "run_kind", None)
    if kind is not None:
        return kind
    if getattr(result, "result_type", "") in DYNAMIC_RESULT_TYPES or getattr(result, "modal_result", None) is not None:
        return DYNAMIC
    return STATIC


def _is_analysis_result(result: Any) -> bool:
    from struct_core import AnalysisResult

    return isinstance(result, AnalysisResult)


def _flexibility_matches(
    actual: Optional[Dict[str, Dict[int, float]]],
    expected: Optional[Dict[str, Dict[int, float]]],
) -> bool:
    """Compare stored ``story_flexibility`` maps (None vs dict, directions, story indices, float values)."""
    if actual is None or expected is None:
        return actual is expected
    if set(actual) != set(expected):
        return False
    for direction, exp_stories in expected.items():
        act_stories = actual[direction]
        if set(act_stories) != set(exp_stories):
            return False
        for s_idx, exp_val in exp_stories.items():
            if not math.isclose(float(act_stories[s_idx]), float(exp_val), rel_tol=1e-12, abs_tol=1e-15):
                return False
    return True


def _check_reconstruction_basis(result: Any, fps: ModelFingerprints) -> Tuple[List[str], str]:
    """Verify every originating envelope basis recorded for zero-solve reconstruction (B9)."""
    bases = getattr(result, "reconstruction_basis", None)
    if not bases:
        return [], ""
    for basis in bases:
        env = fps.project.analysis_results.get(basis.envelope_key)
        if env is None:
            return [SOURCE_REMOVED], ""
        # Ignore COMBINATIONS_CHANGED on the envelope so factor edits can keep reusing raw results.
        reasons = [r for r in stale_reasons(fps.project, env, fps) if r != COMBINATIONS_CHANGED]
        if reasons:
            return [SOURCE_STALE], "; ".join(STALE_REASONS[r] for r in reasons)
        env_second = (env.story_flexibility is not None or bool(env.moment_magnified))
        if (
            env.run_kind != basis.run_kind
            or env.stiffness_basis != basis.stiffness_basis
            or env_second != basis.second_order
            or not _flexibility_matches(env.story_flexibility, basis.story_flexibility)
            or env.stored_case_id != basis.stored_case_id
            or env.paired_case_id != basis.paired_case_id
            or env.modal_case_id != basis.modal_case_id
            or env.requested_mass_source_id != basis.requested_mass_source_id
        ):
            return [SOURCE_RERUN], ""
    return [], ""


def _design_status(result: Any, fps: ModelFingerprints) -> Tuple[List[str], str]:
    """Check every combination and service result the footing check used."""
    from struct_core import AnalysisStamp

    stamps = result.source_analysis_stamps
    if not stamps:
        return [BEFORE_DESIGN_SOURCE], ""
    if result.model_fingerprint != fps.design:
        return [MODEL_CHANGED], ""
    for key in stamps:
        source = fps.project.analysis_results.get(key)
        if source is None:
            return [SOURCE_REMOVED], ""
        reasons = stale_reasons(fps.project, source, fps)
        if reasons:
            return [SOURCE_STALE], "; ".join(STALE_REASONS[r] for r in reasons)
        if AnalysisStamp.model_validate(source, from_attributes=True) != stamps[key]:
            return [SOURCE_RERUN], ""
    return _check_reconstruction_basis(result, fps)


def stale_reason_text(project: Any, result: Any, fingerprints: Optional[ModelFingerprints] = None) -> str:
    """The displayed reasons, including the underlying analysis reason for a stale source."""
    if _is_analysis_result(result):
        return "; ".join(STALE_REASONS[r] for r in stale_reasons(project, result, fingerprints))
    codes, reason = _design_status(result, fingerprints if fingerprints is not None else ModelFingerprints(project))
    return "; ".join(STALE_REASONS[r].format(reason=reason) for r in codes)


def stale_reasons(project: Any, result: Any, fingerprints: Optional[ModelFingerprints] = None) -> List[str]:
    """Why ``result`` no longer describes ``project`` (codes of ``STALE_REASONS``); empty when it is current, and for
    an analysis with no stamp (which passes, as before per-case staleness).

    A design or detailing needs its own stamp and current, matching sources. An analysis result is current when both
    parts of its stamp match. A result with a ``model_fingerprint`` but no ``case_fingerprint`` was stamped before
    per-case staleness: it is stale (``BEFORE_PER_CASE``), so that ``run_design`` refuses it. A result whose case
    stamp has no criteria part was stamped before C14, with the criteria in its shared stamp: it is stale
    (``BEFORE_CRITERIA_PART``), since the two recipes cannot be compared."""
    fps = fingerprints if fingerprints is not None else ModelFingerprints(project)
    if not _is_analysis_result(result):
        return _design_status(result, fps)[0]
    stamp = getattr(result, "model_fingerprint", None)
    if stamp is None:
        return []
    case_stamp = result.case_fingerprint
    if case_stamp is None:
        return [BEFORE_PER_CASE]
    if not any(name in _split(case_stamp) for name in _CRITERIA_PARTS):
        return [BEFORE_CRITERIA_PART]
    if result.stored_case_id is None and not _split(case_stamp).get(RUN_INPUTS):
        return [BEFORE_RUN_INPUTS]
    reasons = [] if stamp == fps.model else [MODEL_CHANGED]
    expected = fps.case_fingerprint(result)
    if case_stamp == expected:
        return reasons
    if _run_kind(result) == DYNAMIC:
        model = project.model
        if any(
            cid is not None and _stored_case(model, cid) is None
            for cid in (result.stored_case_id, getattr(result, "paired_case_id", None), result.modal_case_id)
        ):
            return reasons + [CASE_DELETED]
    now, then = _split(expected), _split(case_stamp)
    changed: List[str] = []
    if RUN_INPUTS in now and now[RUN_INPUTS] != then.get(RUN_INPUTS):
        changed.append(RUN_INPUTS_CHANGED)
    for name, reason in _REASON_OF_PART.items():
        if now.get(name) == then.get(name) or reason in changed:
            continue
        if name in _CRITERIA_PARTS and _NOT_READ in (now.get(name, _NOT_READ), then.get(name, _NOT_READ)):
            continue  # the run now reads the criteria and then did not, or the reverse: ELF patterns came or went
        changed.append(reason)
    return reasons + (changed or ([] if reasons else [CASE_CHANGED]))


def is_current(project: Any, result: Any, fingerprints: Optional[ModelFingerprints] = None) -> bool:
    """False when ``result`` was computed from an earlier state of the model (``stale_reasons``; unstamped analyses
    pass). ``fingerprints``: ``model_fingerprints(project)``, computed once by a caller that checks many results;
    None: computed here."""
    return not stale_reasons(project, result, fingerprints)


def _input_value(value: Any) -> Any:
    """Keep array values and precision, never an abbreviated array display or an object address."""
    import numpy as np
    from structdyn import GroundMotion

    if isinstance(value, GroundMotion):
        return {"dt": value.dt, "acc_g": value.acc_g.tolist(), "scale_factor": value.scale_factor}
    if isinstance(value, (np.ndarray, np.generic)):
        return value.tolist()
    raise TypeError(f"Unsupported run input type: {type(value).__name__}")


def new_results(project: Any, before: Dict[str, Any]) -> List[Any]:
    """All outputs of one run, once per object even when the result has multiple storage keys."""
    return list({id(r): r for key, r in project.analysis_results.items() if before.get(key) is not r}.values())


def stamp_results(
    project: Any,
    results: List[Any],
    run_kind: str,
    *,
    stored_case_id: Optional[str] = None,
    paired_case_id: Optional[str] = None,
    modal_case_id: Optional[str] = None,
    mass_source: Any = None,
    criteria_read: Optional[str],
    **run_inputs: Any,
) -> None:
    """Stamp ``results``, all produced by one run on ``project`` as it now stands, with both parts.

    ``run_kind``: ``"static"`` or ``"dynamic"``. For a dynamic run: ``stored_case_id``, the stored case it ran;
    ``paired_case_id``, the orthogonal stored RSA case of a paired run; ``modal_case_id``, the modal case a
    response spectrum used; ``mass_source``, the source it was given (an ID or a ``MassSource``; recorded only when
    no modal case or stored modal case decides the source); ``criteria_read``, what the run read of
    ``Project.seismic_criteria`` (``CRITERIA_ALL``, ``CRITERIA_COMBINATIONS``, or None for none of them). A static
    run's criteria part follows from the model (its struct_load ELF patterns): None.
    For an ad hoc run, ``run_inputs`` contains the resolved options outside the existing stamp parts."""
    from struct_core import ModalAnalysis

    if run_kind not in (STATIC, DYNAMIC):
        raise ValueError(f"run_kind must be 'static' or 'dynamic', got {run_kind!r}.")
    if run_kind == STATIC and criteria_read is not None:
        raise ValueError("A static run's criteria part follows from its model (its ELF patterns): criteria_read=None.")
    shared = model_fingerprint(project)
    requested: Optional[str] = None
    if run_kind == STATIC:
        stored_case_id = paired_case_id = modal_case_id = None
        case = _join(_static_parts(project))
    else:
        stored_obj = _stored_case(project.model, stored_case_id)
        if modal_case_id is None and not isinstance(stored_obj, ModalAnalysis) and mass_source is not None:
            requested = mass_source if isinstance(mass_source, str) else str(mass_source.id)
        obj = None if isinstance(mass_source, str) or requested is None else mass_source
        case = _join(_dynamic_parts(project, stored_case_id, modal_case_id, requested, obj,
                                    paired_case_id=paired_case_id, criteria_read=criteria_read))
    if stored_case_id is None:
        canonical = json.dumps(run_inputs, sort_keys=True, separators=(",", ":"), default=_input_value)
        case += ";" + _join({RUN_INPUTS: canonical})
    for res in results:
        res.model_fingerprint = shared
        res.run_kind = run_kind
        res.stored_case_id = stored_case_id
        res.paired_case_id = paired_case_id
        res.modal_case_id = modal_case_id
        res.requested_mass_source_id = requested
        res_case = case
        if run_kind == DYNAMIC and stored_case_id is not None:
            comb_text = _rsa_combination_stamp_text(project, res)
            if comb_text is not None:
                res_case = f"{case};{_join({'combinations': comb_text})}"
        res.case_fingerprint = res_case


def stamp_stored_rsa_results(
    project: Any,
    *,
    before: Dict[str, Any],
    stored_run: Dict[str, Any],
    mass_source: Any,
    criteria_read: Optional[str],
) -> None:
    """Stamp results created or replaced by a stored or paired RSA run with per-case provenance. ``criteria_read``:
    what the run read of ``Project.seismic_criteria`` (``stamp_results``)."""
    results = project.analysis_results
    primary_id = str(stored_run["primary"].id)
    paired_obj = stored_run["paired"]
    modal_id = stored_run["eff_modal_id"]

    new_items = {k: v for k, v in results.items() if before.get(k) is not v}
    if paired_obj is None:
        unique = list({id(v): v for v in new_items.values()}.values())
        stamp_results(
            project, unique, DYNAMIC, stored_case_id=primary_id, modal_case_id=modal_id, mass_source=mass_source,
            criteria_read=criteria_read,
        )
        return

    paired_id = str(paired_obj.id)
    p_dir = stored_run["primary"].direction.upper()
    q_dir = paired_obj.direction.upper()
    primary_keys = {f"{primary_id}_E{p_dir}", f"{primary_id}_E{p_dir}_CENTERED", f"{primary_id}_E{p_dir}_TORS"}
    paired_keys = {paired_id, f"{primary_id}_E{q_dir}", f"{primary_id}_E{q_dir}_CENTERED", f"{primary_id}_E{q_dir}_TORS"}

    primary_objs = list({id(v): v for k, v in new_items.items() if k in primary_keys}.values())
    paired_objs = list({id(v): v for k, v in new_items.items() if k in paired_keys}.values())
    combined_objs = list({id(v): v for k, v in new_items.items() if k not in primary_keys and k not in paired_keys}.values())
    if primary_objs:
        stamp_results(
            project, primary_objs, DYNAMIC, stored_case_id=primary_id, modal_case_id=modal_id, mass_source=mass_source,
            criteria_read=criteria_read,
        )
    if paired_objs:
        stamp_results(
            project, paired_objs, DYNAMIC, stored_case_id=paired_id, modal_case_id=modal_id, mass_source=mass_source,
            criteria_read=criteria_read,
        )
    if combined_objs:
        stamp_results(
            project,
            combined_objs,
            DYNAMIC,
            stored_case_id=primary_id,
            paired_case_id=paired_id,
            modal_case_id=modal_id,
            mass_source=mass_source,
            criteria_read=criteria_read,
        )
