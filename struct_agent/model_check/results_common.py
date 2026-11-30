"""
Shared helpers of the results checks RC01-RC05 (``RESULTS_QUESTIONS_PLAN.md`` R2 and R2b): the program's results
(:class:`struct_core.ResultsReadReport`) and the seismic values of the inventory, looked up by case and direction.

Every value comes from the results report or the inventory. A value that is missing gives a reason, which the
checks turn into a "not checked" entry (``MODEL_CHECK_PLAN.md`` §2 Rule 8); nothing is assumed.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import (
    ProgramAnalysisCase,
    ProgramInventory,
    ProgramLoadPattern,
    ProgramResponseSpectrumLoad,
    ResultsReadReport,
)

# eLoadCaseType names of ResultsCaseStatus.case_type (struct_link.results_read.CASE_TYPES)
RESPONSE_SPECTRUM = "ResponseSpectrum"

# Program load direction of a response spectrum load -> global horizontal axis (U3 is vertical)
_RS_AXES: Dict[str, str] = {"U1": "X", "U2": "Y"}


def fmt(value: float) -> str:
    """A number for messages: four significant digits."""
    return f"{value:.4g}"


def response_spectrum_cases(rr: ResultsReadReport) -> List[str]:
    """Names of the response spectrum cases of the program, by the case type it reports."""
    return [s.name for s in rr.case_status if s.case_type == RESPONSE_SPECTRUM]


def inventory_case(inventory: ProgramInventory, name: str) -> Optional[ProgramAnalysisCase]:
    for case in inventory.analysis_cases:
        if case.name == name:
            return case
    return None


def load_axis(load: ProgramResponseSpectrumLoad) -> Optional[str]:
    """Global axis 'X' or 'Y' of a response spectrum load along U1 or U2 in global coordinates with no angle; None
    for any other load (vertical, rotated, or in another coordinate system)."""
    if load.direction not in _RS_AXES:
        return None
    if load.coordinate_system not in (None, "GLOBAL") or load.angle not in (None, 0.0):
        return None
    return _RS_AXES[load.direction]


def single_axis_load(
    case: Optional[ProgramAnalysisCase], name: str
) -> Tuple[Optional[ProgramResponseSpectrumLoad], Optional[str], Optional[str]]:
    """(load, axis, None) of a response spectrum case with exactly one load, along a global horizontal axis;
    otherwise (None, None, reason)."""
    if case is None or case.rs_loads is None:
        return None, None, f"the model does not state the loads of response spectrum case '{name}'"
    if len(case.rs_loads) != 1:
        return None, None, (f"response spectrum case '{name}' has {len(case.rs_loads)} loads; the check compares a "
                            "case with one load along a global horizontal axis")
    load = case.rs_loads[0]
    axis = load_axis(load)
    if axis is None:
        return None, None, (f"the load of response spectrum case '{name}' ({load.direction}, coordinate system "
                            f"{load.coordinate_system or 'not stated'}, angle {load.angle if load.angle is not None else 'not stated'}) "
                            "is not along global X or Y")
    return load, axis, None


def pattern_axes(pattern: ProgramLoadPattern) -> List[str]:
    """Global axes ('X', 'Y') of an auto seismic pattern's directions (X, X+ECC, X-ECC load along X)."""
    return sorted({d[0] for d in (pattern.seismic_directions or [])})


def seismic_patterns(inventory: ProgramInventory, axis: Optional[str] = None) -> List[ProgramLoadPattern]:
    """Auto seismic patterns (those that state their directions), all or those that load along ``axis``."""
    return [p for p in inventory.load_patterns
            if p.seismic_directions and (axis is None or axis in pattern_axes(p))]


LINEAR_STATIC = "LinearStatic"  # eLoadCaseType name of ResultsCaseStatus.case_type


def pattern_cases(inventory: ProgramInventory, rr: ResultsReadReport,
                  pattern: ProgramLoadPattern) -> Tuple[List[str], Optional[str]]:
    """(names, None) of the linear static cases whose loads are ``pattern`` alone at scale factor 1.0 (the inventory's
    case loads; the case type the program reports), or ([], reason)."""
    linear = {s.name for s in rr.case_status if s.case_type == LINEAR_STATIC}
    names: List[str] = []
    unstated: List[str] = []
    for case in inventory.analysis_cases:
        if case.name not in linear:
            continue
        if case.loads is None:
            unstated.append(case.name)
            continue
        if (len(case.loads) == 1 and case.loads[0].load_type == "load_pattern" and case.loads[0].name == pattern.name
                and math.isclose(case.loads[0].scale_factor, 1.0, rel_tol=0.0, abs_tol=1e-9)):
            names.append(case.name)
    if names:
        return names, None
    why = f"no linear static case applies load pattern '{pattern.name}' alone at scale factor 1.0"
    if unstated:
        why += f" (the model does not state the loads of {', '.join(repr(n) for n in unstated)})"
    return [], why


def case_results_reason(rr: ResultsReadReport, name: str) -> str:
    """Why the results of case ``name`` are not in the report, from its structured not-read entry."""
    for entry in rr.not_read:
        if entry.item == "analysis_case" and entry.name == name:
            return entry.reason()
    if name not in {s.name for s in rr.case_status}:
        return f"'{name}' is not an analysis case of the program"
    return f"no results of case '{name}' were read"


def base_shear(rr: ResultsReadReport, name: str, axis: str) -> Tuple[Optional[float], Optional[str]]:
    """(largest magnitude of the base reaction of case ``name`` along ``axis`` over its rows, None) or (None, reason).
    A response spectrum case has one row (its envelope); a multi-direction auto seismic pattern has one per step."""
    rows = [b for b in rr.base_reactions if b.name == name and b.item == "analysis_case"]
    if not rows:
        return None, case_results_reason(rr, name)
    return max(abs(b.fx if axis == "X" else b.fy) for b in rows), None


def stated_values(pairs: Sequence[Tuple[str, Optional[object]]]) -> Dict[object, List[str]]:
    """Distinct stated values with the places that state them (``pairs``: (place, value or None))."""
    out: Dict[object, List[str]] = {}
    for place, value in pairs:
        if value is not None:
            out.setdefault(value, []).append(place)
    return out


def positive(value: Optional[float]) -> bool:
    return value is not None and math.isfinite(value) and value > 0.0


def story_label(row: Any) -> str:
    """The program's story name of a results row (ETABS), else its elevations (computed rows)."""
    if row.story:
        return row.story
    return f"story from {fmt(row.bottom_elevation)} to {fmt(row.top_elevation)}"


def sentence(text: str) -> str:
    """A reason as a sentence: first letter upper case, final period."""
    return text[0].upper() + text[1:] + ("" if text.endswith(".") else ".")


# ── mass source of a case (RESULTS_QUESTIONS_PLAN.md R3, follow-up of R2b) ──────────────────────────────────────────

def case_mass_source(inventory: ProgramInventory, name: str) -> Tuple[Optional[str], str]:
    """(mass source, how it was found) of analysis case ``name``, or (None, reason).

    The mass source the program states for the case (:attr:`ProgramAnalysisCase.mass_source`); else, by CSI Analysis
    Reference Manual §17.21.3 (p. 17-13; SAP2000 27 and ETABS): the default mass source for a case that starts from
    zero initial conditions, and the mass source of the case whose stiffness it uses otherwise."""
    from struct_link.backends.csi.case_inventory import (
        ETABS_PRESET_INITIAL_CONDITION,
        ETABS_ZERO_INITIAL_CONDITION,
        SAP_ZERO_INITIAL_CONDITION,
    )

    chain: List[str] = []
    current = name
    while True:
        case = inventory_case(inventory, current)
        via = f" (case '{name}' uses the stiffness of case '{current}')" if chain else ""
        if case is None:
            return None, f"case '{current}' is not among the analysis cases read{via}"
        if case.mass_source:
            return case.mass_source, f"the mass source the program states for case '{current}'{via}"
        init = case.initial_condition
        if init is None:
            return None, f"case '{current}' states neither a mass source nor an initial condition{via}"
        key = init.strip().upper()
        if key in (SAP_ZERO_INITIAL_CONDITION, ETABS_ZERO_INITIAL_CONDITION):
            defaults = [ms.name for ms in inventory.mass_sources if ms.is_default]
            if len(defaults) != 1:
                return None, (f"case '{current}' starts from zero initial conditions, and the model states "
                              + ("no default mass source" if not defaults else f"{len(defaults)} default mass sources"))
            return defaults[0], (f"the default mass source: case '{current}' starts from zero initial conditions "
                                 f"(CSI Analysis Reference Manual §17.21.3){via}")
        if key == ETABS_PRESET_INITIAL_CONDITION:
            return None, (f"case '{current}' states no mass source and starts from the preset P-delta stiffness "
                          f"(INITCOND PRESET), for which CSI Analysis Reference Manual §17.21.3 names no mass source")
        chain.append(current)
        if init in chain:
            return None, f"the initial conditions of case '{name}' form a cycle ({' -> '.join(chain + [init])})"
        current = init


def modal_mass_source(inventory: ProgramInventory, name: str) -> Tuple[Optional[str], str]:
    """(mass source, text naming it) of the modal case of response spectrum case ``name`` (§17.21.3: a response
    spectrum case uses the mass source of its modal case), or (None, reason). A mass source that the read does not
    hold is a reason."""
    case = inventory_case(inventory, name)
    if case is None or not case.modal_case:
        return None, f"response spectrum case '{name}' states no modal case"
    source, how = case_mass_source(inventory, case.modal_case)
    if source is None:
        return None, f"the mass source of modal case '{case.modal_case}' is not known: {how}"
    if source.upper() not in {ms.name.upper() for ms in inventory.mass_sources}:
        return None, (f"modal case '{case.modal_case}' uses mass source '{source}' ({how}), which is not among the "
                      "mass sources read")
    return source, f"mass source '{source}' of modal case '{case.modal_case}' ({how})"
