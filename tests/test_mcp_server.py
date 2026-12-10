"""
Tests of the MCP server core (``MCP_PLAN.md`` §5, milestone M1): T1 tool list, T3 a call, T4 refusals, T5 toolset
enforcement, T7 stdout guard, T8 encoding, T9 one thread; and the required ``--toolset`` and ``--work-dir``.

All but T7 and the module entry point run in process, through the SDK's in-memory client. T7 must see the real stdio
stream, so it starts the server as a subprocess over stdio (no network). No test starts SAP2000 or ETABS.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import subprocess
import sys
import threading
import time

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from struct_agent.llm import AgentRunner, BaseLLMProvider, get_tool_schemas, serialize_tool_result  # noqa: E402
from struct_agent.mcp_server.server import ToolHost, build_server, main  # noqa: E402
from struct_agent.mcp_server.toolsets import TOOLSETS  # noqa: E402
from struct_agent.tools.base import ToolResult  # noqa: E402

FRAME = {"num_bays": 1, "bay_width": 5.0, "num_stories": 1, "story_height": 3.0, "fc": 30000.0}

# MCP_PLAN.md §3.2 and Q8, written out so that the test does not restate toolsets.py
READ_ONLY = {
    "design": {"inspect_project", "validate_model", "inspect_analysis_results", "inspect_dynamic_results",
               "inspect_design_results", "inspect_detailing_results"},
    "assistant": {"describe_model", "describe_results", "describe_edits"},
}
DESTRUCTIVE = {
    "design": {"create_project", "create_frame_model", "create_model_from_plan_draft", "import_from_sap2000",
               "import_from_etabs"},
    "assistant": {"import_open_model", "import_open_results"},
}


class _NoModel(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="none")

    def generate(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")

    def generate_stream(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")


@pytest.fixture
def make_host(tmp_path):
    hosts = []

    def make(toolset: str) -> ToolHost:
        hosts.append(ToolHost(toolset, tmp_path))
        return hosts[-1]

    yield make
    for host in hosts:
        host.close()


def run_client(host: ToolHost, body):
    """``await body(client)`` with the SDK's in-memory client connected to the host's server."""

    async def go():
        async with Client(build_server(host)) as client:
            return await body(client)

    return anyio.run(go)


def runner_json(runner: AgentRunner, name: str, arguments: dict) -> str:
    """What the agent's runner gives its language model for the same call."""
    return json.dumps(serialize_tool_result(runner.apply_tool_call(name, dict(arguments)).to_dict()))


# T1 -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("toolset", ["assistant", "design"])
def test_t1_each_toolset_lists_its_tools_with_the_registry_schemas_and_the_hints(make_host, toolset) -> None:
    tools = run_client(make_host(toolset), lambda client: client.list_tools()).tools
    registry = {t["function"]["name"]: t["function"] for t in get_tool_schemas()}
    assert sorted(t.name for t in tools) == sorted(TOOLSETS[toolset])
    for tool in tools:
        assert tool.input_schema == registry[tool.name]["parameters"], tool.name
        assert tool.description == registry[tool.name]["description"], tool.name
        assert tool.annotations.open_world_hint is False, tool.name
    assert {t.name for t in tools if t.annotations.read_only_hint} == READ_ONLY[toolset]
    assert {t.name for t in tools if t.annotations.read_only_hint is False} == set(TOOLSETS[toolset]) - READ_ONLY[toolset]
    assert {t.name for t in tools if t.annotations.destructive_hint} == DESTRUCTIVE[toolset]
    assert {t.name for t in tools if t.annotations.destructive_hint is False} == (
        set(TOOLSETS[toolset]) - DESTRUCTIVE[toolset])


# T3 -------------------------------------------------------------------------------------------------------------

def test_t3_calls_return_the_runners_json_and_the_project_persists_between_calls(make_host) -> None:
    host = make_host("design")

    async def body(client):
        return [await client.call_tool("create_frame_model", FRAME), await client.call_tool("inspect_project", {})]

    created, inspected = run_client(host, body)
    direct = AgentRunner(provider=_NoModel())
    for result, (name, arguments) in zip((created, inspected), (("create_frame_model", FRAME), ("inspect_project", {}))):
        expected = runner_json(direct, name, arguments)
        assert result.is_error is False, name
        assert [c.type for c in result.content] == ["text"]
        assert result.content[0].text == expected, name
        assert result.structured_content == json.loads(expected), name
    assert created.structured_content["data"]["defaults_applied"]
    assert host.runner.project is not None  # inspect_project read the project that create_frame_model made


# T4 -------------------------------------------------------------------------------------------------------------

def test_t4_a_tool_refusal_and_an_unknown_argument_are_errors_with_the_runners_message(make_host) -> None:
    host = make_host("design")

    async def body(client):
        await client.call_tool("create_frame_model", FRAME)
        return (await client.call_tool("apply_lateral_loads", {}),
                await client.call_tool("create_frame_model", {**FRAME, "num_bay": 2}))

    lateral, misspelt = run_client(host, body)
    direct = AgentRunner(provider=_NoModel())
    direct.apply_tool_call("create_frame_model", dict(FRAME))
    expected = json.loads(runner_json(direct, "apply_lateral_loads", {}))
    assert lateral.is_error is True
    assert lateral.structured_content == expected
    assert expected["status"] == "failed" and "seismic" in expected["error"]["message"].lower()
    assert json.loads(lateral.content[0].text)["error"] == expected["error"]

    assert misspelt.is_error is True
    error = misspelt.structured_content["error"]
    assert error["error_type"] == "invalid_arguments"
    assert "'num_bay' (did you mean 'num_bays'?)" in error["message"]


# T5 -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("toolset, name", [("assistant", "run_analysis"), ("assistant", "create_frame_model"),
                                           ("design", "import_open_model"), ("design", "propose_fix")])
def test_t5_a_tool_outside_the_toolset_is_refused_when_called_by_name(make_host, toolset, name) -> None:
    host = make_host(toolset)
    arguments = FRAME if name == "create_frame_model" else {}
    result = run_client(host, lambda client: client.call_tool(name, arguments))
    assert result.is_error is True
    assert result.structured_content["error"]["error_type"] == "tool_not_available"
    assert host.runner.project is None


# T7 -------------------------------------------------------------------------------------------------------------

_NOISY_SERVER = """
import os
import sys

from struct_agent.llm import runner
from struct_agent.tools.base import ToolResult


def noisy_inspect_project(project=None):
    print("PRINTED-BY-A-TOOL")
    os.write(1, b"WRITTEN-TO-DESCRIPTOR-1\\n")
    return ToolResult.success("inspect_project", {"quiet": True})


runner.inspect_project = noisy_inspect_project
from struct_agent.mcp_server.server import main

sys.exit(main(sys.argv[1:]))
"""


def test_t7_output_of_a_tool_goes_to_stderr_and_never_into_the_stdio_stream(tmp_path) -> None:
    errlog_path = tmp_path / "server_stderr.txt"
    transport_errors = []

    async def on_message(message) -> None:
        if isinstance(message, Exception):  # a line on stdout that is not a protocol message
            transport_errors.append(message)

    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", _NOISY_SERVER, "--toolset", "design", "--work-dir", str(tmp_path)],
        env=dict(os.environ),
    )

    async def go():
        with open(errlog_path, "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(params, errlog=errlog), message_handler=on_message) as client:
                return [await client.call_tool("inspect_project", {}) for _ in range(2)]

    results = anyio.run(go)
    assert [r.is_error for r in results] == [False, False]
    assert all(r.structured_content["data"] == {"quiet": True} for r in results)
    assert transport_errors == []
    stderr = errlog_path.read_text(encoding="utf-8")
    assert stderr.count("PRINTED-BY-A-TOOL") == 2 and stderr.count("WRITTEN-TO-DESCRIPTOR-1") == 2


# T8 -------------------------------------------------------------------------------------------------------------

def test_t8_non_finite_numbers_are_encoded_as_valid_json(make_host) -> None:
    host = make_host("design")

    def inspect_project(project=None):
        return ToolResult.success("inspect_project", {"values": [math.inf, -math.inf, math.nan, 1.5],
                                                      "nested": {"ratio": math.nan}})

    host.runner._tool_map["inspect_project"] = inspect_project
    result = run_client(host, lambda client: client.call_tool("inspect_project", {}))

    def refuse(token):
        raise ValueError(f"invalid JSON constant {token}")

    data = json.loads(result.content[0].text, parse_constant=refuse)
    assert data["data"] == {"values": ["Infinity", "-Infinity", "NaN", 1.5], "nested": {"ratio": "NaN"}}
    assert result.structured_content == data and result.is_error is False


# T9 -------------------------------------------------------------------------------------------------------------

SINGLE_THREADED = {0, 3}  # APTTYPE_STA, and APTTYPE_MAINSTA for the first single-threaded apartment of the process


def _apartment_type():
    """The COM apartment type of the calling thread, or None when COM is not initialized on it."""
    kind, qualifier = ctypes.c_int(), ctypes.c_int()
    status = ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind), ctypes.byref(qualifier))
    return kind.value if status == 0 else None


@pytest.mark.skipif(sys.platform != "win32", reason="COM exists only on Windows")
def test_t9_every_call_runs_on_one_com_thread_and_concurrent_calls_run_in_order(make_host) -> None:
    host = make_host("design")
    events = []
    first_running = threading.Event()

    def inspect_project(project=None, **arguments):
        tag = arguments["tag"]
        events.append((tag, "start", threading.get_ident(), _apartment_type()))
        if tag == "a":
            first_running.set()
            time.sleep(0.3)
        events.append((tag, "end", threading.get_ident(), None))
        return ToolResult.success("inspect_project", {"tag": tag})

    host.runner._tool_map["inspect_project"] = inspect_project

    async def body(client):
        results = {}

        async def call(tag):
            results[tag] = await client.call_tool("inspect_project", {"tag": tag})

        async with anyio.create_task_group() as group:
            group.start_soon(call, "a")
            await anyio.to_thread.run_sync(first_running.wait)
            group.start_soon(call, "b")  # arrives while "a" runs
        return results

    results = run_client(host, body)
    assert [r.structured_content["data"]["tag"] for r in (results["a"], results["b"])] == ["a", "b"]
    assert [event[:2] for event in events] == [("a", "start"), ("a", "end"), ("b", "start"), ("b", "end")]
    assert {event[2] for event in events} == {host.worker.thread_id} != {threading.get_ident()}
    assert {event[3] for event in events if event[1] == "start"} <= SINGLE_THREADED


# Required arguments (MCP_PLAN.md §2.1, Q7) ----------------------------------------------------------------------

@pytest.mark.parametrize("argv, missing", [
    ([], "--toolset and --work-dir are required"),
    (["--toolset", "design"], "--work-dir is required"),
    (["--work-dir", "."], "--toolset is required"),
])
def test_the_server_refuses_to_start_without_its_toolset_or_work_folder(argv, missing, capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        main(argv)
    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert missing in captured.err and captured.out == ""
    assert '"args": ["--toolset", "design", "--work-dir",' in captured.err  # how to set them in the client


def test_the_server_refuses_a_work_folder_that_does_not_exist(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--toolset", "design", "--work-dir", str(tmp_path / "missing")])
    assert stop.value.code == 2
    assert "is not an existing folder" in capsys.readouterr().err


def test_python_dash_m_starts_the_same_command_line() -> None:
    done = subprocess.run([sys.executable, "-m", "struct_agent.mcp_server", "--toolset", "design"],
                          capture_output=True, text=True, timeout=120, env=dict(os.environ), stdin=subprocess.DEVNULL)
    assert done.returncode == 2 and done.stdout == ""
    assert "--work-dir is required" in done.stderr
