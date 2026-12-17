"""
Inputs of RC05 (:mod:`.results_stability_check`): P_x of ASCE 7-22 §12.8.6.1 from the gravity cases, and the elastic
drift ratio Delta_xe / h_sx with the story shear V_x of an auto seismic case at the location of §12.8.6.5.

- P_x per story: the program's story force P at the top of the story (ETABS 'Story Forces'; SAP2000 computed from the
  column end forces) of the linear static case of each gravity pattern, times its factor: 1.0 for Dead and Super Dead
  (D), 0.5 x 0.8 or 0.5 x 0.4 for Live and Reducible Live (L_0, by the intensity of the pattern's uniform area loads,
  above 100 psf and 4.79 kN/m2 or not), Roof Live left out (plan §7 Q3).
- Delta_xe / h_sx: at the center of mass where the program reports it (ETABS 'Diaphragm Center Of Mass
  Displacements', one diaphragm per story; the base displacement is zero where every joint at the base elevation is
  restrained along the axis), per step with the story shear of that step. Elsewhere, and at the edges of a story whose
  TIR exceeds 1.2 (§12.8.6.5 for SDC C to F), the largest drift ratio of the story, an upper bound of the
  center-of-mass drift, with the smallest story shear over the steps.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from struct_core import Project, ResultsReadReport, conversion_factor, node_elevation, parse_units

from .results_common import fmt, pattern_cases, story_label

_HEAVY_LIVE_PSF = 100.0     # §12.8.6.1 (p. 126)
_HEAVY_LIVE_KPA = 4.79      # the same limit as the clause states it in SI
_TIR_EDGE = 1.2             # Table 12.3-1 Type 1; §12.8.6.5 drift at the edges
_D_TYPES = ("dead", "super_dead")
_L0_TYPES = ("live",)
_LATERAL_TYPES = ("seismic", "wind")

StepKey = Tuple[Optional[str], Optional[float]]


def _dropped_loads_of(project: Project, pattern: str) -> bool:
    """Whether a dropped load names ``pattern``, or names no load pattern of the inventory (so it may be one)."""
    names = {p.name for p in project.read_report.inventory.load_patterns}
    for d in project.read_report.dropped_items:
        if d.kind != "load":
            continue
        stated = [o for o in d.object_ids if o in names]
        if not stated or pattern in stated:
            return True
    return False


def _live_factor(project: Project, name: str) -> Tuple[Optional[float], str, Optional[str]]:
    """(factor on the pattern's P, text, None) or (None, '', reason); factor None with no reason: no loads."""
    lc = next((c for c in project.model.load_cases if str(c.id) == name), None)
    if lc is None:
        return None, "", f"live load pattern '{name}' is not in the read model, so its intensity (§12.8.6.1) is not known"
    if _dropped_loads_of(project, name):
        return None, "", (f"loads of live load pattern '{name}' were dropped from the read, so its intensity "
                          "(§12.8.6.1) is not known")
    if lc.point_loads or lc.element_loads or lc.element_point_loads or lc.self_weight_multiplier:
        return None, "", (f"live load pattern '{name}' has loads other than uniform area loads, so the intensity that "
                          "sets 0.8 L_0 or 0.4 L_0 (§12.8.6.1) is not stated")
    pressures = [abs(s.pressure) for s in lc.shell_loads] + [abs(a.pressure) for a in lc.area_loads]
    if not pressures:
        return None, "no loads", None
    units = parse_units(project.metadata.units if project.metadata.units is not None else project.model.units)
    psf = [q * conversion_factor(units, "kip, ft", "pressure") * 1000.0 for q in pressures]
    kpa = [q * conversion_factor(units, "kN, m", "pressure") for q in pressures]
    heavy = [a > _HEAVY_LIVE_PSF and b > _HEAVY_LIVE_KPA for a, b in zip(psf, kpa)]
    if any(heavy) and not all(heavy):
        return None, "", (f"live load pattern '{name}' has uniform area loads both above and not above 100 psf "
                          f"(4.79 kN/m2) ({fmt(min(psf))} to {fmt(max(psf))} psf), so one factor 0.8 L_0 or 0.4 L_0 "
                          "(§12.8.6.1) does not apply to its case")
    share = 0.8 if all(heavy) else 0.4
    return 0.5 * share, (f"L_0 with L = {share:g} L_0, uniform area loads of {fmt(min(psf))} to {fmt(max(psf))} psf "
                         f"{'above' if share == 0.8 else 'not above'} 100 psf"), None


def gravity_patterns(project: Project) -> Tuple[Optional[List[Tuple[str, str, float]]], str, Optional[str]]:
    """([(pattern, case, factor)], text, None) of the gravity patterns of P_x, or (None, '', reason)."""
    from struct_link.backends.csi.mapping import load_type_from_csi

    inventory = project.read_report.inventory
    rr: ResultsReadReport = project.results_read_report
    terms: List[Tuple[str, str, float]] = []
    parts: List[str] = []
    left_out: List[str] = []
    for p in inventory.load_patterns:
        load_type, recognized = load_type_from_csi(p.program_type)
        if recognized and load_type in _LATERAL_TYPES:
            continue
        if not recognized or load_type not in _D_TYPES + _L0_TYPES:
            left_out.append(f"'{p.name}' ({p.program_type or 'no type'})")
            continue
        factor, text, why = (1.0, "D", None) if load_type in _D_TYPES else _live_factor(project, p.name)
        if why is not None:
            return None, "", why
        if factor is None:
            left_out.append(f"'{p.name}' ({text})")
            continue
        cases, why = pattern_cases(inventory, rr, p)
        if not cases:
            return None, "", f"P_x needs the results of load pattern '{p.name}': {why}"
        terms.append((p.name, cases[0], factor))
        parts.append(f"{fmt(factor)} x case '{cases[0]}' ({text})")
    if not any(f == 1.0 for _, _, f in terms):
        return None, "", "the model has no Dead or Super Dead load pattern with a linear static case for P_x"
    text = " + ".join(parts) + " (§12.8.6.1: 1.0 D + 0.5 L; Dead and Super Dead as D, Live and Reducible Live as L_0)"
    if left_out:
        text += f"; not included: {', '.join(left_out)}"
    return terms, text, None


def _story_reason(rr: ResultsReadReport, case: str) -> str:
    for entry in rr.not_read:
        if entry.item == "story_forces" and entry.name == case:
            return entry.reason()
    return f"the program reports no story forces of case '{case}'"


def story_px(rr: ResultsReadReport, terms: List[Tuple[str, str, float]],
             text: str) -> Tuple[Dict[str, float], str, Optional[str]]:
    """(P_x by story, text, None) from the story force P at the top of each story, or ({}, '', reason)."""
    px: Dict[str, float] = {}
    for _, case, factor in terms:
        rows = [f for f in rr.story_forces if f.name == case and f.location == "top"]
        if not rows:
            return {}, "", f"P_x not known: {_story_reason(rr, case)}"
        per_story: Dict[str, float] = {}
        for f in rows:
            label = story_label(f)
            per_story[label] = max(per_story[label], f.p) if label in per_story else f.p
        for label, p in per_story.items():
            px[label] = px[label] + factor * p if label in px else factor * p
    return px, text, None


def _base_restrained(project: Project, axis: str) -> bool:
    model = project.model
    base = model.base_elevation if model.base_elevation is not None else min(node_elevation(model, n) for n in model.nodes)
    at_base = {str(n.id) for n in model.nodes if abs(node_elevation(model, n) - base) <= 1e-6}
    restrained = {str(s.node_id) for s in model.supports if (s.ux if axis == "X" else s.uy)}
    return bool(at_base) and at_base <= restrained


def _cm_ratios(project: Project, case: str, axis: str) -> Dict[str, Dict[StepKey, float]]:
    """Center-of-mass drift ratio by story and step (ETABS), for stories with one diaphragm and a known displacement
    below."""
    rr: ResultsReadReport = project.results_read_report
    model = project.model
    rows = [d for d in rr.diaphragm_displacements if d.name == case]
    diaphragms: Dict[str, set] = {}
    disp: Dict[Tuple[str, StepKey], float] = {}
    for d in rows:
        diaphragms.setdefault(d.story, set()).add(d.diaphragm)
        disp[(d.story, (d.step_type, d.step_num))] = d.ux if axis == "X" else d.uy
    single = {s for s, ds in diaphragms.items() if len(ds) == 1}
    stories = sorted(model.stories, key=lambda s: s.elevation)
    base = model.base_elevation if model.base_elevation is not None else 0.0
    out: Dict[str, Dict[StepKey, float]] = {}
    for i, story in enumerate(stories):
        below = stories[i - 1] if i else None
        if story.name not in single or (below is not None and below.name not in single):
            continue
        if below is None and not _base_restrained(project, axis):
            continue
        h = story.elevation - (below.elevation if below is not None else base)
        steps = {k for (s, k) in disp if s == story.name}
        out[story.name] = {k: abs(disp[(story.name, k)] - (disp[(below.name, k)] if below is not None else 0.0)) / h
                           for k in steps if below is None or (below.name, k) in disp}
    return out


def story_drift_ratios(project: Project, case: str,
                       axis: str) -> Tuple[Dict[str, List[Tuple[float, float]]], str, Optional[str]]:
    """({story: [(Delta_xe / h_sx, V_x)]}, text, None) of ``case`` along ``axis``, or ({}, '', reason)."""
    rr: ResultsReadReport = project.results_read_report
    shears: Dict[str, Dict[StepKey, float]] = {}
    for f in rr.story_forces:
        if f.name == case and f.location == "top":
            shears.setdefault(story_label(f), {})[(f.step_type, f.step_num)] = f.vx if axis == "X" else f.vy
    if not shears:
        return {}, "", f"V_x not known: {_story_reason(rr, case)}"
    edges = {story_label(r) for r in rr.max_avg_drifts
             if r.name == case and r.direction == axis and (r.ratio is None or r.ratio > _TIR_EDGE)}
    cm = _cm_ratios(project, case, axis)
    largest: Dict[str, float] = {}
    for d in rr.story_drifts:
        if d.name == case and d.direction == axis:
            label = story_label(d)
            largest[label] = max(largest[label], d.drift_ratio) if label in largest else d.drift_ratio
    out: Dict[str, List[Tuple[float, float]]] = {}
    at_cm: List[str] = []
    bound: List[str] = []
    for story, by_step in shears.items():
        if story in cm and story not in edges and set(by_step) <= set(cm[story]):
            out[story] = [(cm[story][k], v) for k, v in by_step.items()]
            at_cm.append(story)
        elif story in largest:
            out[story] = [(largest[story], min(by_step.values(), key=abs))]
            bound.append(story)
    if not out:
        return {}, "", f"the program reports no story drifts of case '{case}' along {axis}"
    parts = []
    if at_cm:
        parts.append(f"at the center of mass (the program's diaphragm displacements) at {', '.join(at_cm)}")
    if bound:
        parts.append(f"as the largest drift of the story, an upper bound of the center-of-mass drift, at "
                     f"{', '.join(bound)}" + (f" (at {', '.join(s for s in bound if s in edges)} the edges govern: "
                                               "TIR > 1.2, §12.8.6.5)" if edges & set(bound) else ""))
    return out, "; ".join(parts), None
