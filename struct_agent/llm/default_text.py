"""
Text of the default values that tool schema descriptions name, built from the values the tools apply
(``struct_agent.defaults`` and the sizing rules), so that a description and its value cannot drift (MCP_PLAN.md M2a).
A description says "trial size {value_text(defaults.TRIAL_COLUMN_SIZE)}" instead of writing the number by hand.
"""

from __future__ import annotations

from typing import Union

from struct_core import conversion_factor

from ..defaults import EngineeringDefault
from ..tools.sizing import _METRIC_RULES, _US_RULES
from ..tools.units_input import unit_label


def _number(value: Union[float, int, str]) -> str:
    """A value as a description writes it: a string quoted, a number in its shortest form."""
    if isinstance(value, str):
        return f"'{value}'"
    return f"{value:g}"


def value_text(default: EngineeringDefault, *also_in: str) -> str:
    """The value of ``default`` in its reference unit, then in each unit system of ``also_in`` (4 significant
    digits), e.g. ``value_text(COVER, "kN, m")`` gives '1.5 in = 0.0381 m'."""
    text = _number(default.value) + (f" {default.unit}" if default.unit else "")
    for units in also_in:
        text += f" = {float(default.in_units(units)):.4g} {unit_label(units, default.quantity)}"
    return text


def sizing_minimum_text(rule_index: int) -> str:
    """The least beam width (1) or column dimension (3) of ``preliminary_sizing``: its metric rule in m and its US
    rule in inches, e.g. '0.25 m / 10 in'."""
    to_in = conversion_factor("kN, m", "kip, in", "length")
    return f"{_METRIC_RULES[rule_index]:g} m / {_US_RULES[rule_index] * to_in:.4g} in"
