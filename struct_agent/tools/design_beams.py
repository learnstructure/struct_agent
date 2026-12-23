"""
Where the flexural design takes the moments of the beams at their supports (ACI 318-25 §9.4.2.1): the project setting
and its default. ``aci318`` does the calculation.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from struct_core import BEAM_SUPPORT_MOMENT_LABELS, AppliedDefault, BeamSupportMoment

from .. import defaults
from .base import AgentError, ToolResult


def set_beam_support_moment(project: Any, beam_support_moment: Optional[BeamSupportMoment]) -> ToolResult:
    """Set ``Project.design_preferences.beam_support_moment``: ``'joint_center'``, or ``'support_face'`` for the moments at
    the face of the support (ACI 318-25 §9.4.2.1).

    ``None`` means not stated: ``run_design`` then uses and reports its default. It applies to the flexural design of
    every beam; shear, torsion, joint shear, columns and the service moments of the deflections do not depend on it. A
    change makes designs stale, never analysis results.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure("set_beam_support_moment", AgentError(
            error_type="missing_input", message="No Project supplied to set_beam_support_moment."))
    if beam_support_moment is not None and beam_support_moment not in BEAM_SUPPORT_MOMENT_LABELS:
        return ToolResult.failure("set_beam_support_moment", AgentError(
            error_type="invalid_input",
            message=f"beam_support_moment must be null or one of {list(BEAM_SUPPORT_MOMENT_LABELS)}, got "
                    f"{beam_support_moment!r}."))
    previous = project.design_preferences.beam_support_moment
    project.design_preferences.beam_support_moment = beam_support_moment
    return ToolResult.success("set_beam_support_moment",
                              data={"beam_support_moment": beam_support_moment, "previous": previous})


def beam_support_moment_setting(project: Any) -> Tuple[BeamSupportMoment, List[AppliedDefault]]:
    """The stated option, else the default with its record."""
    stated = project.design_preferences.beam_support_moment
    if stated is not None:
        return stated, []
    return defaults.BEAM_SUPPORT_MOMENT.value, [defaults.BEAM_SUPPORT_MOMENT.record()]
