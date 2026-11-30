"""
Codes the checks apply (``RESULTS_QUESTIONS_PLAN.md`` §7 Q4, approved 29 November 2026; Stage 1 and Stage 2).

The ecosystem checks ASCE 7-22 and, for concrete, ACI 318-19 and ACI 318-25. A check that applies a code limit runs
only where the values it uses come from a supported code; where the model states another code, the check is "not
checked" with the stated code. Where the model states no code, the check runs against ASCE 7-22 (ACI 318-25) and the
finding says so. Results are read and reported whatever the code, and checks that use no code always run.

:data:`CODE_LABELS` is the one closed mapping from the code labels the programs write to a code key. A label outside
it is unclassified and treated as unsupported (rule 13 of ``.agents/rules/update_rule.md``). Labels of the user
models: ETABS ``SEISMIC "EQx" "ASCE 7-16"``, ``SPECTYPE "ASCE716"``, ``CONCRETEPREFERENCE CODE "ACI 318-19"``;
SAP2000 ``AutoLoad="ASCE 7-22"``, the table 'FUNCTION - RESPONSE SPECTRUM - ASCE 7-22', ``ConcCode="ACI 318-25"``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import ProgramAnalysisCase, ProgramInventory, ProgramLoadPattern

NO_CODE = "no code"            # the label states no code (a user spectrum, a spectrum from a file)
UNCLASSIFIED = "unclassified"  # a label outside CODE_LABELS

# Upper-case program label -> code key. Auto seismic patterns: SAP2000 AutoLoad and ETABS SEISMIC (the code token).
# Response spectrum functions: SAP2000 table name suffix ('FUNCTION - RESPONSE SPECTRUM - <type>') and ETABS SPECTYPE
# (the readers' function_type). Concrete design: SAP2000 ConcCode and ETABS CONCRETEPREFERENCE CODE; the older ACI
# editions are those of the API documentation (DesignConcrete.SetCode).
CODE_LABELS: Dict[str, str] = {
    "ASCE 7-22": "ASCE 7-22",
    "ASCE722": "ASCE 7-22",
    "ASCE 7-16": "ASCE 7-16",
    "ASCE716": "ASCE 7-16",
    "USER": NO_CODE,
    "FROM FILE": NO_CODE,
    "FROM_FILE": NO_CODE,
    "ACI 318-25": "ACI 318-25",
    "ACI 318-19": "ACI 318-19",
    "ACI 318-14": "ACI 318-14",
    "ACI 318-11": "ACI 318-11",
    "ACI 318-08": "ACI 318-08",
    "ACI 318-08/IBC2009": "ACI 318-08",
    "ACI 318-08/IBC 2009": "ACI 318-08",
}
SUPPORTED_SEISMIC_CODES: Tuple[str, ...] = ("ASCE 7-22",)
SUPPORTED_CONCRETE_CODES: Tuple[str, ...] = ("ACI 318-19", "ACI 318-25")

CodeSource = Tuple[str, Optional[str]]  # (place in the model, stated label or None when the place states no code)


@dataclass(frozen=True)
class CodeGate:
    """Whether a check runs on values from these places, the note its findings carry, or why it does not run."""

    runs: bool
    note: str = ""
    reason: str = ""


def code_key(label: Optional[str]) -> str:
    """Code key of a program label: a code, :data:`NO_CODE` (no label or a code-free label), or
    :data:`UNCLASSIFIED`."""
    if label is None or not label.strip():
        return NO_CODE
    key = label.strip().upper()
    return CODE_LABELS[key] if key in CODE_LABELS else UNCLASSIFIED


def _gate(sources: Sequence[CodeSource], supported: Tuple[str, ...], checked_against: str, kind: str) -> CodeGate:
    keyed = [(place, label, code_key(label)) for place, label in sources]
    other = [(place, label, key) for place, label, key in keyed if key not in supported and key != NO_CODE]
    allowed = " or ".join(supported)
    if other:
        stated = "; ".join(
            f"{place} states the code label '{label}', which is not classified" if key == UNCLASSIFIED
            else f"{place} uses {key}" for place, label, key in other)
        return CodeGate(runs=False, reason=f"{stated}; the ecosystem checks {allowed} only")
    no_code = [place for place, _, key in keyed if key == NO_CODE]
    if not no_code:
        return CodeGate(runs=True)
    return CodeGate(runs=True, note=(f" The model states no {kind} code for {', '.join(no_code)}; checked against "
                                     f"{checked_against}."))


def seismic_gate(sources: Sequence[CodeSource]) -> CodeGate:
    """Gate of a seismic check on the values of ``sources`` (ASCE 7-22 only)."""
    return _gate(sources, SUPPORTED_SEISMIC_CODES, "ASCE 7-22", "seismic")


def concrete_gate(inventory: ProgramInventory) -> CodeGate:
    """Gate of a concrete check on the concrete design code of the design preferences (ACI 318-19 or 318-25)."""
    prefs = inventory.design_preferences
    label = prefs.concrete_code if prefs is not None else None
    return _gate([("the concrete design preferences", label)], SUPPORTED_CONCRETE_CODES, "ACI 318-25", "concrete design")


def design_code_gate(program: str, label: Optional[str]) -> CodeGate:
    """Gate of a check on the program's concrete frame design results, by the code the program states it designed to
    (``DesignConcrete.GetCode``): ACI 318-19 or 318-25."""
    return _gate([(f"the {program} concrete frame design (DesignConcrete.GetCode)", label)], SUPPORTED_CONCRETE_CODES,
                 "ACI 318-25", "concrete design")


def pattern_source(pattern: ProgramLoadPattern) -> CodeSource:
    return f"auto seismic pattern '{pattern.name}'", pattern.auto_load


def function_sources(case: Optional[ProgramAnalysisCase]) -> List[CodeSource]:
    """The spectrum functions of a response spectrum case (its loads, or the function the case states)."""
    if case is None:
        return []
    if case.rs_loads:
        seen: Dict[str, Optional[str]] = {}
        for load in case.rs_loads:
            seen.setdefault(load.function, load.function_type)
        return [(f"response spectrum function '{f}' of case '{case.name}'", t) for f, t in seen.items()]
    if case.rsa_function is not None:
        return [(f"response spectrum function '{case.rsa_function}' of case '{case.name}'", case.rsa_function_type)]
    return []


def model_seismic_sources(inventory: ProgramInventory) -> List[CodeSource]:
    """Every seismic code statement of the model: the seismic load patterns (their auto load; none for a pattern of
    user loads) and the functions of the response spectrum cases."""
    from struct_link.backends.csi.mapping import load_type_from_csi

    sources: List[CodeSource] = []
    for p in inventory.load_patterns:
        if p.program_type and load_type_from_csi(p.program_type) == ("seismic", True):
            sources.append((f"seismic load pattern '{p.name}'", p.auto_load))
    for case in inventory.analysis_cases:
        if case.rs_loads is not None or case.rsa_function is not None:
            sources.extend(function_sources(case))
    return sources


def model_seismic_gate(inventory: ProgramInventory) -> CodeGate:
    """Gate of the seismic parts of the model checks (MC06, MC08, MC10): every stated seismic code is ASCE 7-22. A
    model with no seismic pattern and no response spectrum case states no seismic code."""
    sources = model_seismic_sources(inventory)
    if not sources:
        return CodeGate(runs=True, note=" The model states no seismic code; checked against ASCE 7-22.")
    return seismic_gate(sources)


def with_note(findings: List[Any], note: str) -> List[Any]:
    """The findings with the code note appended to their messages."""
    if not note:
        return list(findings)
    return [f.model_copy(update={"message": f.message + note}) for f in findings]
