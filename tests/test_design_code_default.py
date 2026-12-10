"""The default design code is defined once, in ``defaults.DESIGN_CODE`` (struct_gui IMPLEMENTATION_PLAN.md §1.1 B16):
``run_design`` and its tool schema read it, and the value is the one they had before (ACI 318-25)."""

from __future__ import annotations

import inspect

from struct_agent import defaults, run_design
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS


def test_run_design_and_its_schema_default_to_defaults_design_code() -> None:
    assert defaults.DESIGN_CODE == "ACI 318-25"
    assert inspect.signature(run_design).parameters["design_code"].default == defaults.DESIGN_CODE
    schema = next(s for s in ENGINEERING_TOOL_SCHEMAS if s["function"]["name"] == "run_design")
    props = schema["function"]["parameters"]["properties"]
    assert props["design_code"]["default"] == "ACI 318-25"
    # design_case_id is required: it has no default (an example default read as a value the tool applies)
    assert "design_case_id" in schema["function"]["parameters"]["required"]
    assert "default" not in props["design_case_id"]
