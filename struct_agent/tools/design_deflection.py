"""
Beam deflections in the design (ACI 318-25 §24.2): the project settings, the service load cases they need, and their
summary for the agent. ``aci318`` does the calculation.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from struct_core import AppliedDefault, DeflectionCategory

from .. import defaults
from .base import AgentError, ToolResult

_SETTINGS = ("deflection_category", "sustained_live_fraction", "attachment_months")

# One row per checked limit, and one per load level of it, in the units of the design result
DEFLECTION_COLUMNS = ("row", "load", "deflection", "limit_divisor", "limit", "ratio")
DEFLECTION_LEVEL_COLUMNS = ("row", "level", "ma", "ie", "deflection")


def set_deflection_preferences(
    project: Any,
    *,
    deflection_category: Optional[DeflectionCategory],
    sustained_live_fraction: Optional[float],
    attachment_months: Optional[int],
) -> ToolResult:
    """Set the inputs of the beam deflection check on ``Project.design_preferences``.

    All three are required, because the call states the complete setting. ``None`` means not stated:
    ``run_design`` then uses and reports its default category and sustained live load share, and deducts nothing for the
    time before the nonstructural elements are attached. ``attachment_months`` is 3, 6 or 12 (ACI 318-25 Table
    24.2.4.1.3). A change makes designs stale, never analysis results.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure("set_deflection_preferences", AgentError(
            error_type="missing_input", message="No Project supplied to set_deflection_preferences."))
    from struct_core import DesignPreferences

    previous = {name: getattr(project.design_preferences, name) for name in _SETTINGS}
    values = {"deflection_category": deflection_category, "sustained_live_fraction": sustained_live_fraction,
              "attachment_months": attachment_months}
    try:
        project.design_preferences = DesignPreferences.model_validate({**project.design_preferences.model_dump(), **values})
    except ValueError as exc:
        return ToolResult.failure("set_deflection_preferences", AgentError(error_type="invalid_input", message=str(exc)))
    return ToolResult.success("set_deflection_preferences", data={**values, "previous": previous})


def deflection_settings(project: Any) -> Tuple[Dict[str, Any], List[AppliedDefault]]:
    """The settings of the deflection check: the stated values, else the defaults, with the records of those used."""
    preferences = project.design_preferences
    settings = {"category": preferences.deflection_category,
                "sustained_live_fraction": preferences.sustained_live_fraction,
                "attachment_months": preferences.attachment_months}
    applied = []
    for name, default in (("category", defaults.DEFLECTION_CATEGORY),
                          ("sustained_live_fraction", defaults.SUSTAINED_LIVE_FRACTION)):
        if settings[name] is None:
            settings[name] = default.value
            applied.append(default.record())
    return settings, applied


def current_gravity_results(project: Any, fingerprints: Any) -> Tuple[Dict[str, Any], Tuple[Any, ...]]:
    """The current first-order result of every gravity load pattern that the deflection check and the capacity shear of the
    beams read, by pattern ID, and the analyses that are missing or stale."""
    from aci318.adapters import gravity_patterns

    from .combination_evaluation import static_sources

    needed = {pid for ids in gravity_patterns(project.model).values() for pid in ids}
    cases, _, required = static_sources(project, needed, fingerprints)
    return {str(pid): result for pid, result in cases.items()}, tuple(required)


def deflection_summary(design_res: Any, settings: Dict[str, Any], applied: List[AppliedDefault]) -> Dict[str, Any]:
    """The settings used and the governing beam span; spans without a result are listed in ``not_checked``."""
    spans = {tuple(r.deflection.element_ids): r.deflection for r in design_res.element_results.values()
             if r.deflection is not None}
    summary: Dict[str, Any] = {
        **settings, "defaults_applied": [d.model_dump() for d in applied], "n_spans_checked": len(spans),
        "n_spans_failing": sum(1 for d in spans.values() if d.checks[0].ratio > 1.0),
    }
    if spans:
        governing = max(spans.values(), key=lambda d: d.checks[0].ratio)
        summary["governing_span"] = {"element_ids": [str(i) for i in governing.element_ids],
                                     **deflection_entry(governing)}
        summary["columns"] = list(DEFLECTION_COLUMNS)
        summary["level_columns"] = list(DEFLECTION_LEVEL_COLUMNS)
        summary["messages"] = list(dict.fromkeys(m for d in spans.values() for m in d.messages))
    return summary


def deflection_entry(result: Any) -> Dict[str, Any]:
    """The deflection of one beam span: its limits (``DEFLECTION_COLUMNS``), load levels (``DEFLECTION_LEVEL_COLUMNS``)
    and section values, in the units of the design result."""
    entry = {
        "span": round(result.span, 2), "support_condition": result.support_condition,
        "limits": [[c.row, c.load, round(c.deflection, 4), c.limit_divisor, round(c.limit, 4), round(c.ratio, 3)]
                   for c in result.checks],
        "levels": [[c.row, lv.level, round(lv.ma, 1), round(lv.ie, 1), round(lv.deflection, 4)]
                   for c in result.checks for lv in c.levels],
        "ig": round(result.ig, 1), "mcr": round(result.mcr, 1),
        "min_depth": round(result.min_depth, 2), "min_depth_met": result.min_depth_met,
    }
    if result.lambda_delta is not None:
        entry["lambda_delta"] = round(result.lambda_delta, 3)
    return entry
