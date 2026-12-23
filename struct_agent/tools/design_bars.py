"""
The coating of the reinforcing bars (ACI 318-25 Table 25.4.2.5 and Table 25.4.3.2): the project setting and its default.
``aci318`` does the calculation.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from struct_core import BAR_COATING_LABELS, AppliedDefault, BarCoating

from .. import defaults
from .base import AgentError, ToolResult


def set_bar_coating(project: Any, bar_coating: Optional[BarCoating]) -> ToolResult:
    """Set ``Project.design_preferences.bar_coating``: ``'uncoated'``, ``'zinc'``, ``'epoxy'`` or ``'zinc_and_epoxy'``.

    ``None`` means not stated: ``run_design`` then uses and reports its default. It applies to all bars, and changes their
    development and splice lengths. A change makes designs stale, never analysis results.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure("set_bar_coating", AgentError(
            error_type="missing_input", message="No Project supplied to set_bar_coating."))
    if bar_coating is not None and bar_coating not in BAR_COATING_LABELS:
        return ToolResult.failure("set_bar_coating", AgentError(
            error_type="invalid_input",
            message=f"bar_coating must be null or one of {list(BAR_COATING_LABELS)}, got {bar_coating!r}."))
    previous = project.design_preferences.bar_coating
    project.design_preferences.bar_coating = bar_coating
    return ToolResult.success("set_bar_coating", data={"bar_coating": bar_coating, "previous": previous})


def bar_coating_setting(project: Any) -> Tuple[BarCoating, List[AppliedDefault]]:
    """The stated coating, else the default with its record."""
    stated = project.design_preferences.bar_coating
    if stated is not None:
        return stated, []
    return defaults.BAR_COATING.value, [defaults.BAR_COATING.record()]
