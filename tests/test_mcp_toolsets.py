"""
Tests of the MCP server's toolsets (``MCP_PLAN.md`` §3.2 and §4, milestones M0 and M2b): every name is a registry or
server tool, every registry and server tool is placed once, every tool of a toolset has a safety class, and the
closed mappings of path and filter arguments name parameters of their tools. No ``mcp`` package is needed.
"""

from __future__ import annotations

from collections import Counter

import pytest

from struct_agent.llm import AgentRunner, BaseLLMProvider, get_tool_schemas
from struct_agent.mcp_server.host_tools import HOST_TOOL_SCHEMAS, HOST_TOOLS
from struct_agent.mcp_server.output import FILTER_ARGUMENTS
from struct_agent.mcp_server.toolsets import (
    CHANGES_MODEL,
    CHANGES_PROJECT,
    NOT_OFFERED,
    READS,
    REPLACES_PROJECT,
    SELECTS,
    STARTS_PROGRAM,
    TOOL_CLASSES,
    TOOLSETS,
    WRITES_FILE,
)
from struct_agent.mcp_server.work_folder import READ_PATHS, RECORD_PATHS, WRITTEN_PATHS

REGISTRY = [t["function"]["name"] for t in get_tool_schemas()]
SERVER_TOOLS = ["save_project", "open_project", "list_programs"]  # MCP_PLAN.md §4, Q5, and §2.5 (M3)
PATH_TOOLS = ["save_project", "open_project"]  # the design toolset's server tools, with one parameter, path
SCHEMAS = {**{t["function"]["name"]: t["function"] for t in get_tool_schemas()},
           **{name: t["function"] for name, t in HOST_TOOL_SCHEMAS.items()}}


def test_every_name_is_a_registry_tool() -> None:
    named = [n for tools in TOOLSETS.values() for n in tools] + list(NOT_OFFERED) + list(TOOL_CLASSES)
    named += list(REPLACES_PROJECT)
    assert sorted(set(named) - set(REGISTRY) - set(SERVER_TOOLS)) == []


def test_the_server_tools_are_the_planned_ones_with_schemas_and_never_registry_tools() -> None:
    assert sorted(HOST_TOOLS) == sorted(HOST_TOOL_SCHEMAS) == sorted(SERVER_TOOLS)
    assert not set(SERVER_TOOLS) & set(REGISTRY)  # the agent's tool list does not change (Q5)
    assert set(PATH_TOOLS) <= set(TOOLSETS["design"]) and not set(PATH_TOOLS) & set(TOOLSETS["assistant"])
    assert "list_programs" in TOOLSETS["assistant"] and "list_programs" not in TOOLSETS["design"]
    for name, schema in HOST_TOOL_SCHEMAS.items():
        assert schema["function"]["name"] == name
    for name in PATH_TOOLS:
        assert HOST_TOOL_SCHEMAS[name]["function"]["parameters"]["required"] == ["path"]
        assert list(HOST_TOOL_SCHEMAS[name]["function"]["parameters"]["properties"]) == ["path"]
    assert HOST_TOOL_SCHEMAS["list_programs"]["function"]["parameters"] == {"type": "object", "properties": {}}


def test_every_registry_and_server_tool_is_placed_exactly_once() -> None:
    placed = Counter(n for tools in (*TOOLSETS.values(), NOT_OFFERED) for n in tools)
    assert sorted(n for n in REGISTRY + SERVER_TOOLS if placed[n] != 1) == []
    assert len(REGISTRY) == 60 and sum(placed.values()) == 60 + len(SERVER_TOOLS)  # C39: set_bar_coating
    for name in ("apply_roof_loads", "distribute_area_loads", "apply_aci_stiffness_modifiers", "select_design_combinations", "set_second_order_method",
                 "set_deflection_preferences", "set_beam_support_moment", "set_bar_coating"):
        assert name in TOOLSETS["design"] and TOOL_CLASSES[name] == CHANGES_PROJECT
    assert {"define_mass_source", "define_modal_analysis", "define_response_spectrum_analysis", "delete_analysis_case", "set_load_pattern_types"} <= set(TOOLSETS["design"])
    for name in ("define_mass_source", "define_modal_analysis", "define_response_spectrum_analysis", "delete_analysis_case", "set_load_pattern_types"):
        assert TOOL_CLASSES[name] == CHANGES_PROJECT
    # C8: the read-only case statuses sit with the other reads of the server's project
    assert "analysis_case_statuses" in TOOLSETS["design"] and TOOL_CLASSES["analysis_case_statuses"] == READS


def test_every_tool_of_a_toolset_has_a_class() -> None:
    classes = {READS, CHANGES_PROJECT, WRITES_FILE, SELECTS, STARTS_PROGRAM, CHANGES_MODEL}
    for tools in (*TOOLSETS.values(), NOT_OFFERED):
        for name in tools:
            assert TOOL_CLASSES[name] in classes, name
    assert sorted(TOOL_CLASSES) == sorted(REGISTRY + SERVER_TOOLS)
    assert (TOOL_CLASSES["save_project"], TOOL_CLASSES["open_project"]) == (WRITES_FILE, CHANGES_PROJECT)
    assert "open_project" in REPLACES_PROJECT and "save_project" not in REPLACES_PROJECT
    assert TOOL_CLASSES["list_programs"] == READS and "list_programs" not in REPLACES_PROJECT  # MCP_PLAN.md §2.5


@pytest.mark.parametrize("mapping", [WRITTEN_PATHS, READ_PATHS, RECORD_PATHS],
                         ids=["written", "read", "record"])
def test_every_mapped_path_parameter_is_in_its_tools_schema(mapping) -> None:
    for tool, parameter in mapping.items():
        assert parameter in SCHEMAS[tool]["parameters"]["properties"], (tool, parameter)


def test_every_tool_that_writes_a_file_has_a_written_path() -> None:
    writers = {n for n, c in TOOL_CLASSES.items() if c == WRITES_FILE}
    assert sorted(writers - set(WRITTEN_PATHS)) == []
    assert sorted(set(WRITTEN_PATHS) - writers) == []  # and nothing else writes through the mapping


def test_every_filter_argument_is_in_its_tools_schema() -> None:
    assert sorted(FILTER_ARGUMENTS) == ["inspect_analysis_results", "inspect_design_results",
                                        "inspect_detailing_results"]
    for tool, parameters in FILTER_ARGUMENTS.items():
        for parameter in parameters:
            assert parameter in SCHEMAS[tool]["parameters"]["properties"], (tool, parameter)


def test_v1_offers_no_tool_that_would_change_the_engineers_model() -> None:
    offered = {n for tools in TOOLSETS.values() for n in tools}
    assert not any(TOOL_CLASSES[n] == CHANGES_MODEL for n in offered)
    assert {n for n in REGISTRY if TOOL_CLASSES[n] == CHANGES_MODEL} == set(NOT_OFFERED)


def test_the_assistant_toolset_never_runs_the_solvers_or_builds_a_model() -> None:
    # The agent's prompt forbids analysing or designing a model read from the program (MCP_PLAN.md §3.3, P2)
    assistant = set(TOOLSETS["assistant"])
    assert not assistant & set(TOOLSETS["design"])
    assert not {n for n in assistant if n.startswith(("run_", "create_")) or n == "modify_project"}


class _NoModel(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="none")

    def generate(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")

    def generate_stream(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")


def test_a_project_replacing_tool_replaces_the_project_and_modify_project_does_not() -> None:
    # AgentRunner.apply_tool_call takes the result's data["project"] as the server's project
    assert all(TOOL_CLASSES[n] == CHANGES_PROJECT for n in REPLACES_PROJECT)
    runner = AgentRunner(provider=_NoModel())
    assert runner.apply_tool_call("create_frame_model", {"num_bays": 1, "bay_width": 5.0, "num_stories": 1,
                                                         "story_height": 3.0, "fc": 30000.0}).ok
    first = runner.project
    assert runner.apply_tool_call("create_frame_model", {"num_bays": 2, "bay_width": 5.0, "num_stories": 1,
                                                         "story_height": 3.0, "fc": 30000.0}).ok
    assert runner.project is not first and "create_frame_model" in REPLACES_PROJECT
    second = runner.project
    section = second.model.sections[0].id
    assert runner.apply_tool_call("modify_project", {"sections": [{"id": section, "b": 0.5, "h": 0.5}]}).ok
    assert runner.project is second and "modify_project" not in REPLACES_PROJECT  # changed in place
