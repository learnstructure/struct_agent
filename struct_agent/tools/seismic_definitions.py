"""
Refill one seismic definition of the model from ``Project.seismic_criteria`` (D27 decision 2, M11).

``set_seismic_criteria`` never changes a stored definition: it lists the ELF patterns, the ASCE 7-22 two-period
spectrum functions, and the design-level response spectrum cases whose parameters differ
(``struct_core.seismic_definition_differences``). ``fill_seismic_definition_from_criteria`` brings one of them into
agreement: it replaces only the seismic parameters, through the one mapping ``seismic_parameters_from_criteria``, and
keeps every other setting of the definition.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .base import AgentError, ToolResult, rounded_copy

_TOOL = "fill_seismic_definition_from_criteria"


class _Refused(ValueError):
    """The definition cannot be refilled; ``error_type`` is the refusal's kind."""

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


def _changes(before: Any, after: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The parameters whose value changes: ``{name: {"before": ..., "after": ...}}``."""
    from struct_core.seismic_criteria import parameter_values_differ

    return {name: {"before": getattr(before, name), "after": value} for name, value in after.items()
            if parameter_values_differ(getattr(before, name), value)}


def _elf_pattern(project: Any, pattern_id: str) -> Any:
    """The centered struct_load ELF pattern ``pattern_id``; any other pattern is refused with the reason."""
    pattern = next((lp for lp in project.model.load_patterns if str(lp.id) == pattern_id), None)
    if pattern is None:
        raise _Refused("unknown_definition", f"Load pattern {pattern_id!r} does not exist.")
    record = pattern.elf_record
    if record is None:
        raise _Refused("invalid_input", f"Load pattern {pattern_id!r} is not an ELF pattern.")
    if record.base_case_id is not None:
        raise _Refused("invalid_input", f"Load pattern {pattern_id!r} is an eccentric ELF pattern; it holds no "
                                        f"parameters. Fill its centered pattern {record.base_case_id!r}.")
    if record.inputs is None:
        raise _Refused("invalid_input", f"ELF pattern {pattern_id!r} holds no definition (source: {record.source}); "
                                        "its loads stay as imported.")
    return pattern


def _fill_elf_pattern(project: Any, pattern_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    from struct_core import SeismicDesignParameters

    from .generated_loads import elf_run_summary, redefine_elf_parameters
    from .spectrum_functions import resolve_seismic_parameters

    record = _elf_pattern(project, pattern_id).elf_record
    values, _ = resolve_seismic_parameters(project, record.direction, None)
    changed = _changes(record.inputs.parameters, values)
    if not changed:
        return changed, {}, []
    entry, messages = redefine_elf_parameters(project, pattern_id, SeismicDesignParameters(**values))
    return changed, {"elf_summary": rounded_copy(elf_run_summary(pattern_id, entry).model_dump()),
                     "eccentric_patterns": entry["eccentric_patterns"]}, messages


def _fill_spectrum_function(project: Any, function_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    from struct_core import TWO_PERIOD_SPECTRUM_PARAMETERS

    from .spectrum_functions import resolve_seismic_parameters

    model = project.model
    function = model.get_spectrum_function(function_id)
    if function is None:
        raise _Refused("unknown_definition", f"Response spectrum function {function_id!r} does not exist.")
    if function.kind != "asce7_22_two_period":
        raise _Refused("invalid_input", f"Response spectrum function {function_id!r} is a user function; it holds no "
                                        "seismic parameters.")
    values, _ = resolve_seismic_parameters(project, None, None, names=TWO_PERIOD_SPECTRUM_PARAMETERS)
    changed = _changes(function, values)
    if changed:
        filled = type(function)(**{**function.model_dump(), **values})
        model.response_spectrum_functions = [filled if f.id == function_id else f
                                             for f in model.response_spectrum_functions]
    return changed, {}, []


def _fill_response_spectrum_case(project: Any, case_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    from struct_core import ResponseSpectrumAnalysis, SeismicDesignParameters

    from .spectrum_functions import resolve_seismic_parameters

    model = project.model
    case = next((ac for ac in model.analysis_cases if str(ac.id) == case_id), None)
    if case is None:
        raise _Refused("unknown_definition", f"Analysis case {case_id!r} does not exist.")
    if not isinstance(case, ResponseSpectrumAnalysis) or case.design is None:
        raise _Refused("invalid_input", f"Analysis case {case_id!r} is not a design-level response spectrum case; it "
                                        "holds no seismic parameters.")
    values, _ = resolve_seismic_parameters(project, case.direction, None)
    changed = _changes(case.design, values)
    if changed:
        filled = case.model_copy(update={"design": SeismicDesignParameters(**values)})
        model.analysis_cases = [filled if str(ac.id) == case_id else ac for ac in model.analysis_cases]
    return changed, {}, []


_FILL = {
    "elf_pattern": _fill_elf_pattern,
    "spectrum_function": _fill_spectrum_function,
    "response_spectrum_case": _fill_response_spectrum_case,
}


def fill_seismic_definition_from_criteria(project: Any, definition_kind: str, definition_id: str) -> ToolResult:
    """Fill every seismic parameter of one definition of the model from ``Project.seismic_criteria``.

    ``definition_kind`` and ``definition_id`` are those of ``seismic_definition_differences``: ``"elf_pattern"`` (a
    centered ELF pattern; its story forces and eccentric patterns are recomputed in place, with its mass source,
    eccentricity, distribution, and period options kept), ``"spectrum_function"`` (an ASCE 7-22 two-period function;
    S_DS, S_D1, T_L), or ``"response_spectrum_case"`` (the design block of a case; every other setting and its pair
    kept). A required criteria value that is missing is refused (``missing_input``); S_1 and T_L not given in the
    criteria become None. An imported ELF pattern and a user function hold no parameters and are refused.

    ``data``: ``definition_kind``, ``definition_id``, ``changed`` (parameter: before and after; empty when the
    definition already agreed and nothing was written), and for an ELF pattern ``elf_summary`` and
    ``eccentric_patterns``.
    """
    from .generated_loads import GeneratedLoadsRefused

    def refuse(error_type: str, message: str) -> ToolResult:
        return ToolResult.failure(_TOOL, AgentError(error_type=error_type, message=message))

    if project is None or getattr(project, "model", None) is None:
        return refuse("missing_input", f"No valid Project provided to {_TOOL}.")
    if definition_kind not in _FILL:
        return refuse("invalid_input", f"definition_kind must be one of {list(_FILL)}, got {definition_kind!r}.")
    if not isinstance(definition_id, str) or not definition_id.strip():
        return refuse("invalid_input", f"definition_id must be a non-empty string, got {definition_id!r}.")
    did = definition_id.strip()
    try:
        changed, extra, messages = _FILL[definition_kind](project, did)
    except _Refused as exc:
        return refuse(exc.error_type, str(exc))
    except GeneratedLoadsRefused as exc:
        return refuse("generated_loads_refused", str(exc))
    except ValueError as exc:
        return refuse("missing_input" if "is not set" in str(exc) else "invalid_input", str(exc))
    what = f"{definition_kind.replace('_', ' ')} {did!r}"
    if changed:
        messages = [*messages, f"{what}: filled from Project.seismic_criteria: " + ", ".join(
            f"{name} = {row['after']!r} (was {row['before']!r})" for name, row in changed.items()) + "."]
    else:
        messages = [f"{what} already agrees with Project.seismic_criteria; nothing was changed."]
    return ToolResult.success(_TOOL, data={"definition_kind": definition_kind, "definition_id": did,
                                           "changed": changed, **extra, "messages": messages})
