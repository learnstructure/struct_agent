"""
Response spectrum functions and the seismic parameters of the seismic definitions (D27 S3a, decisions 2 and 3).

Each ELF load pattern, ASCE 7-22 two-period design spectrum function, and design-level response spectrum case holds
its own seismic parameters, as in ETABS. When the user gives none (or only some), the tools fill the rest from
``Project.seismic_criteria`` through the one mapping of struct_core (``seismic_parameters_from_criteria``) and
report "filled from Project.seismic_criteria" with the values. An explicit value is kept; where it differs from the
criteria, the model check lists it (``seismic_definition_differences``) and ``run_design`` refuses a design that
combines that case.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .base import AgentError, ToolResult

FILLED_FROM_CRITERIA = "filled from Project.seismic_criteria"


def resolve_seismic_parameters(
    project: Any,
    direction: Optional[str],
    explicit: Optional[Dict[str, Any]],
    *,
    names: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The parameters ``names`` (default: every ``SeismicDesignParameters`` field) of a seismic definition in
    ``direction``: the explicit values kept, the others filled from ``Project.seismic_criteria`` by
    ``struct_core.seismic_parameters_from_criteria`` (a required criteria value that is missing raises
    ``ValueError`` naming it; no defaults). Returns ``(values, report)``; the report lists ``filled_from_criteria``
    (name: value) and ``explicit`` (name: value)."""
    from struct_core import SEISMIC_PARAMETER_PATHS, seismic_parameters_from_criteria

    wanted = list(SEISMIC_PARAMETER_PATHS) if names is None else list(names)
    given = dict(explicit or {})
    unknown = sorted(set(given) - set(wanted))
    if unknown:
        raise ValueError(f"{unknown} are not parameters of this definition; use {wanted}.")
    missing = [n for n in wanted if n not in given]
    filled = seismic_parameters_from_criteria(getattr(project, "seismic_criteria", None), direction, missing) \
        if missing else {}
    values = {n: given[n] if n in given else filled[n] for n in wanted}
    return values, {"filled_from_criteria": filled, "explicit": given}


def parameters_message(subject: str, report: Dict[str, Any]) -> str:
    """The report line of a definition's parameters: which were filled from the criteria, with their values."""
    filled = report["filled_from_criteria"]
    given = report["explicit"]
    parts = []
    if filled:
        parts.append(f"{FILLED_FROM_CRITERIA}: " + ", ".join(f"{k} = {v!r}" for k, v in filled.items()))
    if given:
        parts.append("given: " + ", ".join(f"{k} = {v!r}" for k, v in given.items()))
    return f"{subject}: " + "; ".join(parts) + "."


def define_response_spectrum_function(
    project: Any,
    function_id: str,
    kind: str,
    *,
    sds: Optional[float] = None,
    sd1: Optional[float] = None,
    tl: Optional[float] = None,
    points: Optional[Any] = None,
    damping_ratio: Optional[float] = None,
) -> ToolResult:
    """Create or replace a response spectrum function on ``project.model.response_spectrum_functions``.

    - ``kind='asce7_22_two_period'``: the ASCE 7-22 two-period design spectrum (§11.4.5 Exception 2, §11.4.5.2),
      5%-damped, from S_DS, S_D1, and T_L (g, s). The values not given are filled from
      ``Project.seismic_criteria.site`` and reported; T_L not given in the criteria stays None (periods above 4 s,
      the smallest mapped T_L, are then refused). A case that names it needs a design block.
    - ``kind='user'``: ``points`` [(period [s], S_a/g), ...] strictly increasing in period, and ``damping_ratio``
      (the damping the curve was generated for; required, no default). The curve is used as given.

    A replaced function keeps the cases that name it; their results become stale (case fingerprint).
    """
    from pydantic import ValidationError
    from struct_core import Asce7TwoPeriodSpectrumFunction, TWO_PERIOD_SPECTRUM_PARAMETERS, UserSpectrumFunction

    def refuse(message: str, error_type: str = "invalid_input") -> ToolResult:
        return ToolResult.failure("define_response_spectrum_function",
                                  AgentError(error_type=error_type, message=message))

    if project is None or getattr(project, "model", None) is None:
        return refuse("No valid Project provided to define_response_spectrum_function.", "missing_input")
    fid = function_id.strip() if isinstance(function_id, str) else ""
    if not fid:
        return refuse(f"function_id must be a non-empty string, got {function_id!r}.")
    data: Dict[str, Any] = {"function_id": fid, "kind": kind}
    messages: List[str] = []
    try:
        if kind == "asce7_22_two_period":
            if points is not None or damping_ratio is not None:
                raise ValueError("points and damping_ratio belong to a 'user' function; the ASCE 7-22 two-period "
                                 "design spectrum is defined by sds, sd1, and tl (5%-damped).")
            explicit = {k: v for k, v in (("sds", sds), ("sd1", sd1), ("tl", tl)) if v is not None}
            values, report = resolve_seismic_parameters(project, None, explicit, names=TWO_PERIOD_SPECTRUM_PARAMETERS)
            function = Asce7TwoPeriodSpectrumFunction(id=fid, **values)
            data.update(values)
            data["parameters"] = report
            messages.append(parameters_message(f"Response spectrum function {fid!r}", report))
        elif kind == "user":
            if any(v is not None for v in (sds, sd1, tl)):
                raise ValueError("sds, sd1, and tl belong to an 'asce7_22_two_period' function; a 'user' function is "
                                 "defined by points and damping_ratio.")
            if points is None or damping_ratio is None:
                raise ValueError("A 'user' function needs points [[period, Sa/g], ...] and damping_ratio (the damping "
                                 "the curve was generated for).")
            function = UserSpectrumFunction(id=fid, points=[tuple(p) for p in points], damping_ratio=damping_ratio)
            data.update(n_points=len(function.points), damping_ratio=function.damping_ratio)
        else:
            raise ValueError(f"kind must be 'asce7_22_two_period' or 'user', got {kind!r}.")
    except ValidationError as exc:
        return refuse("; ".join(str(e["msg"]) for e in exc.errors()))
    except ValueError as exc:
        missing = "is not set" in str(exc)
        return refuse(str(exc), "missing_input" if missing else "invalid_input")

    model = project.model
    functions = list(model.response_spectrum_functions)
    index = next((i for i, f in enumerate(functions) if f.id == fid), None)
    if index is None:
        functions.append(function)
        data["action"] = "created"
    else:
        functions[index] = function
        data["action"] = "replaced"
    try:
        model.response_spectrum_functions = functions
    except ValidationError as exc:
        return refuse("; ".join(str(e["msg"]) for e in exc.errors()))
    if messages:
        data["messages"] = messages
    return ToolResult.success("define_response_spectrum_function", data=data)


def delete_response_spectrum_function(project: Any, function_id: str) -> ToolResult:
    """Remove a response spectrum function from ``project.model.response_spectrum_functions``.

    Refused while a response spectrum case names it (``ResponseSpectrumAnalysis.function_id``); the refusal names
    every case, also in ``data["references"]`` (kind, id, field), as ``delete_analysis_case`` does.
    """
    from struct_core import ResponseSpectrumAnalysis

    def refuse(error_type: str, message: str, data: Optional[Dict[str, Any]] = None) -> ToolResult:
        return ToolResult.failure("delete_response_spectrum_function",
                                  AgentError(error_type=error_type, message=message), data=data)

    if project is None or getattr(project, "model", None) is None:
        return refuse("missing_input", "No valid Project provided to delete_response_spectrum_function.")
    model = project.model
    defined = [f.id for f in model.response_spectrum_functions]
    fid = function_id.strip() if isinstance(function_id, str) else function_id
    if fid not in defined:
        return refuse("unknown_function",
                      f"Response spectrum function {fid!r} does not exist (defined: {defined or 'none'}).")
    references = [{"kind": "response_spectrum", "id": str(ac.id), "field": "function_id"}
                  for ac in model.analysis_cases
                  if isinstance(ac, ResponseSpectrumAnalysis) and ac.function_id == fid]
    if references:
        cases = ", ".join(repr(r["id"]) for r in references)
        return refuse("invalid_input", f"Cannot delete response spectrum function {fid!r}: the response spectrum "
                                       f"cases {cases} name it (function_id). Give them another function or delete "
                                       "them first.", {"function_id": fid, "references": references})
    model.response_spectrum_functions = [f for f in model.response_spectrum_functions if f.id != fid]
    return ToolResult.success("delete_response_spectrum_function", data={
        "function_id": fid, "remaining_function_ids": [f.id for f in model.response_spectrum_functions]})
