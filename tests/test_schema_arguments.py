"""
Arguments are checked against the offered schema, not the tool function's signature (``MCP_PLAN.md`` §3.3, P18; M2b
review follow-up, 10 December 2026). A parameter of the function that the schema does not offer stays for direct
Python calls: through ``AgentRunner.apply_tool_call`` (the agent, the studio, the MCP server) it is refused with
``invalid_arguments``, as is ``project`` itself and any name outside the schema of a function with ``**kwargs``.
No test starts SAP2000 or ETABS.
"""

from __future__ import annotations

import inspect

import pytest

from struct_agent.llm import AgentRunner, BaseLLMProvider, get_tool_schemas
from struct_agent.mcp_server.host_tools import HOST_TOOL_SCHEMAS, HOST_TOOLS

FRAME = {"num_bays": 1, "bay_width": 5.0, "num_stories": 1, "story_height": 3.0, "fc": 30000.0}


class _NoModel(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="none")

    def generate(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")

    def generate_stream(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")


def _runner_with_host_tools() -> AgentRunner:
    """A runner offering every registry tool and the MCP server's tools."""
    runner = AgentRunner(provider=_NoModel())
    runner.add_host_tools(HOST_TOOLS)
    runner.tools = [*runner.tools, *HOST_TOOL_SCHEMAS.values()]
    return runner


def _hidden_parameters():
    """(tool, parameter) for every named parameter of a tool function that its schema does not offer, from the
    signatures (``project`` is the runner's to fill, and ``**kwargs`` is no name)."""
    runner = _runner_with_host_tools()
    hidden = []
    for schema in runner.tools:
        name = schema["function"]["name"]
        offered = schema["function"]["parameters"]["properties"]
        for parameter, spec in inspect.signature(runner._tool_map[name]).parameters.items():
            if parameter != "project" and parameter not in offered and spec.kind not in (
                    inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL):
                hidden.append((name, parameter))
    return hidden


HIDDEN = _hidden_parameters()


@pytest.fixture
def no_program(monkeypatch):
    """Record and refuse any start of, or attach to, SAP2000 or ETABS, and any check of their executables."""
    import struct_link.compare as compare
    from struct_link.backends.csi import live_session

    started = []

    def refuse(*args, **kwargs):
        started.append((args, kwargs))
        raise RuntimeError("a CSI program would start")

    for name in ("start", "attach", "_helper"):
        monkeypatch.setattr(live_session.CsiLiveSession, name, refuse)
    for name in ("sap2000_availability", "etabs_availability"):
        monkeypatch.setattr(compare, name, refuse)
    return started


def _refused(result, parameter: str) -> bool:
    return (not result.ok and result.error.error_type == "invalid_arguments"
            and f"no parameter {parameter!r}" in result.error.message)


def test_verify_with_csi_with_program_path_is_refused_and_starts_no_program(no_program) -> None:
    runner = AgentRunner(provider=_NoModel())
    assert runner.apply_tool_call("create_frame_model", dict(FRAME)).ok
    result = runner.apply_tool_call("verify_with_csi", {"program": "sap2000", "program_path": "C:/Temp/other.exe"})
    assert _refused(result, "program_path") and no_program == []


def test_verify_with_csi_with_program_path_is_refused_through_the_mcp_server(no_program, tmp_path) -> None:
    pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")
    import anyio
    from mcp import Client

    from struct_agent.mcp_server.server import ToolHost, build_server

    host = ToolHost("design", tmp_path)

    async def body():
        async with Client(build_server(host)) as client:
            assert (await client.call_tool("create_frame_model", FRAME)).is_error is False
            return await client.call_tool("verify_with_csi", {"program": "sap2000",
                                                              "program_path": "C:/Temp/other.exe"})

    try:
        result = anyio.run(body)
    finally:
        host.close()
    assert result.is_error is True
    assert result.structured_content["error"]["error_type"] == "invalid_arguments"
    assert "no parameter 'program_path'" in result.structured_content["error"]["message"] and no_program == []


def test_project_passed_as_an_argument_is_refused() -> None:
    runner = AgentRunner(provider=_NoModel())
    assert runner.apply_tool_call("create_frame_model", dict(FRAME)).ok
    held = runner.project
    for name in ("inspect_project", "create_frame_model"):
        result = runner.apply_tool_call(name, {**(FRAME if name == "create_frame_model" else {}), "project": None})
        assert _refused(result, "project"), name
    assert runner.project is held


def test_a_name_outside_the_schema_of_a_function_with_kwargs_is_refused() -> None:
    runner = AgentRunner(provider=_NoModel())
    arguments = {"x_grids": [0.0, 6.0], "y_grids": [0.0, 6.0], "stories": [{"name": "L1", "height": 3.0}],
                 "fc": 30000.0, "wind_speed": 50.0}
    result = runner.apply_tool_call("create_model_from_plan_draft", arguments)
    assert _refused(result, "wind_speed") and runner.project is None


def test_the_hint_and_the_parameter_list_come_from_the_schema() -> None:
    runner = AgentRunner(provider=_NoModel())
    result = runner.apply_tool_call("verify_with_csi", {"program_pth": "sap2000"})
    assert result.error.error_type == "invalid_arguments"
    assert "'program_pth' (did you mean 'program'?)" in result.error.message
    assert result.error.message.endswith("Its parameters are: program, include_modal.")
    assert "program_path" not in result.error.message


@pytest.mark.parametrize("tool, parameter", HIDDEN, ids=[f"{t}.{p}" for t, p in HIDDEN])
def test_a_function_parameter_outside_the_schema_is_refused(no_program, tool, parameter) -> None:
    runner = _runner_with_host_tools()
    result = runner.apply_tool_call(tool, {parameter: None})
    assert _refused(result, parameter), (tool, parameter, result.error)
    assert no_program == []
