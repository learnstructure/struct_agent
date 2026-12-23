"""C36b: the T_L of a spectrum function, the refusal texts for the engineer with the agent's tool in a separate field, and
the six digits of the ELF numbers in tool results."""

from __future__ import annotations

import re

import pytest

import struct_agent
from struct_agent import (
    apply_seismic_loads,
    define_modal_analysis,
    define_response_spectrum_function,
    run_design,
    set_seismic_criteria,
)
from struct_agent.llm import AgentRunner, serialize_tool_result
from test_d27_s3a import _frame, _ok
from test_schema_arguments import _NoModel

TWO_PERIOD = "asce7_22_two_period"


def _with_t_l(tl=8.0):
    project = _frame(elf=True, run=False)
    _ok(set_seismic_criteria(project, tl=tl))
    return project


def _stored_t_l(project, function_id="F"):
    return project.model.get_spectrum_function(function_id).tl


# ── T_L of a two-period function (ASCE 7-22 §11.4.5.2) ───────────────────────────────────────────────────────────────

def test_an_explicit_no_t_l_differs_from_an_omitted_one():
    project = _with_t_l()
    omitted = _ok(define_response_spectrum_function(project, "F", TWO_PERIOD)).data
    assert _stored_t_l(project) == 8.0 and omitted["parameters"]["filled_from_criteria"]["tl"] == 8.0
    stated = _ok(define_response_spectrum_function(project, "F", TWO_PERIOD, parameters={"tl": None})).data
    assert _stored_t_l(project) is None
    assert stated["parameters"] == {"filled_from_criteria": {"sds": 0.6, "sd1": 0.4}, "explicit": {"tl": None}}
    # Without criteria every value is stated, and "no T_L" is one of them
    project.seismic_criteria = None
    given = {"sds": 0.7, "sd1": 0.3, "tl": None}
    assert _ok(define_response_spectrum_function(project, "G", TWO_PERIOD, parameters=given)).data["tl"] is None
    refused = define_response_spectrum_function(project, "H", TWO_PERIOD, parameters={"sds": 0.7, "sd1": 0.3})
    assert not refused.ok and refused.error.error_type == "missing_input"


def test_the_agent_and_the_mcp_server_pass_a_null_t_l_through():
    """Both call AgentRunner.apply_tool_call with the JSON arguments of the one schema."""
    runner = AgentRunner(provider=_NoModel())
    runner.project = _with_t_l()
    schema = next(t["function"]["parameters"]["properties"] for t in runner.tools
                  if t["function"]["name"] == "define_response_spectrum_function")
    assert set(schema) == {"function_id", "kind", "parameters", "points", "damping_ratio"}
    assert set(schema["parameters"]["properties"]) == {"sds", "sd1", "tl"}
    assert schema["parameters"]["properties"]["tl"]["type"] == ["number", "null"]
    arguments = {"function_id": "F", "kind": TWO_PERIOD, "parameters": {"tl": None}}
    result = runner.apply_tool_call("define_response_spectrum_function", arguments)
    assert result.ok, result.error
    assert runner.project.model.get_spectrum_function("F").tl is None and runner.project.seismic_criteria.site.tl == 8.0


def test_parameters_of_the_other_kind_are_refused():
    project = _with_t_l()
    user = define_response_spectrum_function(project, "U", "user", parameters={"tl": None}, points=[[0.0, 1.0]],
                                             damping_ratio=0.05)
    assert not user.ok and "parameters belong to" in user.error.message
    unknown = define_response_spectrum_function(project, "F", TWO_PERIOD, parameters={"r_factor": 8.0})
    assert not unknown.ok and "r_factor" in unknown.error.message


# ── Refusal texts ────────────────────────────────────────────────────────────────────────────────────────────────────

def _assert_for_an_engineer(error, tool):
    """No tool or function name, field path, class name or schema name in the text; the tool is in its own field."""
    assert error.suggested_tool == tool and hasattr(struct_agent, tool)
    names = {n for n in struct_agent.__all__ if "_" in n or n[1:].lower() != n[1:]}
    assert [n for n in names if re.search(rf"\b{re.escape(n)}\b", error.message)] == []
    assert not re.search(r"\b[a-z][a-z0-9]*(_[a-z0-9]+){1,}\b", error.message.replace("E_v", "").replace("_e", ""))
    assert not re.search(r"\b[A-Za-z_]+\.[a-z_]+\b|validation error|ElfInputs|SeismicCriteria", error.message)


def test_a_modal_case_without_a_mass_source_says_so():
    project = _frame(elf=True, run=False)
    refused = define_modal_analysis(project, "M2", mass_source_id="")
    assert not refused.ok and "Modal case 'M2' has no mass source" in refused.error.message
    _assert_for_an_engineer(refused.error, "define_mass_source")


def test_seismic_loads_without_a_mass_source_say_what_to_choose():
    project = _frame(elf=True, run=False)
    before = project.model_dump()
    refused = apply_seismic_loads(project, direction="x")
    assert not refused.ok and refused.error.message == (
        "The seismic weight W is not defined. Choose a mass source, or state which storage live, partition and snow loads "
        "count in W (ASCE 7-22 §12.7.2).")
    _assert_for_an_engineer(refused.error, "define_mass_source")
    assert project.model_dump() == before


def test_a_design_refused_for_differing_parameters_reads_as_an_engineer_writes_them():
    project = _frame(elf=True)
    _ok(set_seismic_criteria(project, r_factor_x=7.0, sds=0.9))
    refused = run_design(project, design_case_id="D")
    assert not refused.ok and refused.error.error_type == "seismic_definition_differs"
    assert "EQ_X: S_DS = 0.6 (criteria 0.9) and R = 8 (criteria 7)" in refused.error.message
    assert "EQ_Y: S_DS = 0.6 (criteria 0.9)" in refused.error.message
    _assert_for_an_engineer(refused.error, "fill_seismic_definition_from_criteria")
    shown = serialize_tool_result(refused)["error"]  # what the agent reads
    assert shown["suggested_tool"] == "fill_seismic_definition_from_criteria"


# ── Tool results round their own copy ────────────────────────────────────────────────────────────────────────────────

def test_tool_results_show_six_digits_and_the_project_keeps_full_precision():
    project = _frame(elf=True)
    shown = _ok(struct_agent.run_analysis(project)).data["generated_loads"]["elf"]["EQ_X"]
    stored = project.analysis_results["EQ_X"].elf_summary
    assert shown["base_shear"] == float(f"{stored.base_shear:.6g}") != stored.base_shear
    applied = sum(pl.fx for lp in project.model.load_patterns if lp.id == "EQ_X" for pl in lp.point_loads)
    assert applied == pytest.approx(stored.base_shear, rel=1e-12)
    assert stored.base_shear == pytest.approx(0.6 / 8.0 * stored.seismic_weight, rel=1e-12)
