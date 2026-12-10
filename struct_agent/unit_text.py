"""
Unit labels, and the text of the default values that descriptions name, built from the values the tools apply
(``struct_agent.defaults``), so that a description and its value cannot drift (MCP_PLAN.md M2a). A description says
"trial size {value_text(defaults.TRIAL_COLUMN_SIZE)}" instead of writing the number by hand.

The module imports no tool, so that the tool schemas (``llm/schemas.py``) and the field descriptions of the drafting
schemas (``vision/schemas.py``, imported by ``tools/model.py``) can both use it. No model reads the drafting schemas'
descriptions; the model reads the ``create_model_from_plan_draft`` tool schema.
"""

from __future__ import annotations

from typing import Any, Dict, Union

from struct_core import conversion_factor, parse_units

from .defaults import EngineeringDefault

# Unit label -> a unit pair whose stress / pressure (force / length^2) unit it is
STRESS_UNITS: Dict[str, str] = {"kpa": "kN, m", "pa": "N, m", "mpa": "N, mm", "psf": "lbf, ft", "ksf": "kip, ft",
                                "psi": "lbf, in", "ksi": "kip, in"}
# Unit label -> a unit pair whose weight-density (force / length^3) unit it is
WEIGHT_DENSITY_UNITS: Dict[str, str] = {"kn/m3": "kN, m", "kn/m^3": "kN, m", "n/m3": "N, m", "n/m^3": "N, m",
                                        "pcf": "lbf, ft", "lb/ft3": "lbf, ft", "kcf": "kip, ft", "pci": "lbf, in",
                                        "kip/in3": "kip, in"}
_TABLES = {
    "stress": STRESS_UNITS,
    "pressure": STRESS_UNITS,
    "weight_density": WEIGHT_DENSITY_UNITS,
}


def unit_label(model_units: Any, quantity: str) -> str:
    """The model's unit label for ``quantity`` (e.g. 'kPa' for kN, m stress)."""
    if quantity == "length":
        return str(getattr(parse_units(model_units), "length", "m"))
    if quantity == "line_load":
        units = parse_units(model_units)
        return f"{units.force}/{units.length}"
    for label, pair in _TABLES[quantity].items():
        if abs(conversion_factor(pair, model_units, quantity) - 1.0) < 1e-12:
            return {"kpa": "kPa", "mpa": "MPa", "pa": "Pa", "kn/m3": "kN/m3", "n/m3": "N/m3"}.get(label, label)
    return f"{quantity} unit of {model_units}"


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


def sizing_minimum_text(metric: EngineeringDefault, us: EngineeringDefault) -> str:
    """A least dimension of ``preliminary_sizing`` in its metric and its US customary value, e.g. '0.25 m / 10 in'."""
    return f"{value_text(metric)} / {value_text(us)}"
