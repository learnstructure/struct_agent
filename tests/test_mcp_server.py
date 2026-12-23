"""
Tests of the MCP server (``MCP_PLAN.md`` §5): T1 tool list, T3 a call, T4 refusals, T5 toolset enforcement, T7 stdout
guard, T8 encoding, T9 one thread, and the required ``--toolset`` and ``--work-dir`` (milestone M1); T6 size limit,
T13 file policy, and the server tools ``save_project`` and ``open_project`` (milestone M2b).

All but T7 and the module entry point run in process, through the SDK's in-memory client. T7 must see the real stdio
stream, so it starts the server as a subprocess over stdio (no network). No test starts SAP2000 or ETABS.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from struct_agent.llm import AgentRunner, BaseLLMProvider, get_tool_schemas, serialize_tool_result  # noqa: E402
from struct_agent.mcp_server.server import ToolHost, build_server, main  # noqa: E402
from struct_agent.mcp_server.toolsets import TOOLSETS  # noqa: E402
from struct_agent.tools.base import AgentError, ToolResult  # noqa: E402

FRAME = {"num_bays": 1, "bay_width": 5.0, "num_stories": 1, "story_height": 3.0, "fc": 30000.0}
PATH_TOOLS = {"save_project", "open_project"}  # MCP_PLAN.md §4: server tools of the design toolset

# MCP_PLAN.md §3.2 and Q8, written out so that the test does not restate toolsets.py
READ_ONLY = {
    "design": {"inspect_project", "validate_model", "inspect_analysis_results", "inspect_dynamic_results",
               "analysis_case_statuses", "inspect_design_results", "inspect_detailing_results"},
    "assistant": {"describe_model", "describe_results", "describe_edits", "list_programs"},
}
DESTRUCTIVE = {
    "design": {"create_project", "create_frame_model", "create_model_from_plan_draft", "import_from_sap2000",
               "import_from_etabs", "open_project"},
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
        if tool.name == "run_analysis":
            assert "analysis_case_id" not in tool.input_schema["required"]
        if tool.name == "run_time_history":
            properties = tool.input_schema["properties"]
            assert properties["envelope_member_forces"]["default"] is True
            assert "scale_factor" not in properties
            assert "acceleration_scale_factor" in properties["record_scale"]["description"]
        if tool.name in PATH_TOOLS:  # MCP_PLAN.md §2.5: one required string parameter, path
            assert tool.input_schema["required"] == ["path"] and list(tool.input_schema["properties"]) == ["path"]
            assert tool.input_schema["properties"]["path"]["type"] == "string" and tool.description
        elif tool.name == "list_programs":  # MCP_PLAN.md §2.5 (M3): a server tool without parameters
            assert tool.input_schema == {"type": "object", "properties": {}} and tool.description
        else:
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
        return (await client.call_tool("apply_seismic_loads", {}),
                await client.call_tool("create_frame_model", {**FRAME, "num_bay": 2}))

    lateral, misspelt = run_client(host, body)
    direct = AgentRunner(provider=_NoModel())
    direct.apply_tool_call("create_frame_model", dict(FRAME))
    expected = json.loads(runner_json(direct, "apply_seismic_loads", {}))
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

    def inspect_dynamic_results(project=None, analysis_case_id=None):  # the tag passes as a schema property
        tag = analysis_case_id
        events.append((tag, "start", threading.get_ident(), _apartment_type()))
        if tag == "a":
            first_running.set()
            time.sleep(0.3)
        events.append((tag, "end", threading.get_ident(), None))
        return ToolResult.success("inspect_dynamic_results", {"tag": tag})

    host.runner._tool_map["inspect_dynamic_results"] = inspect_dynamic_results

    async def body(client):
        results = {}

        async def call(tag):
            results[tag] = await client.call_tool("inspect_dynamic_results", {"analysis_case_id": tag})

        async with anyio.create_task_group() as group:
            group.start_soon(call, "a")
            assert await anyio.to_thread.run_sync(first_running.wait, 30), "call a never started"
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


# T6 -------------------------------------------------------------------------------------------------------------

LIMIT = 40_000  # characters of the JSON text the server sends (MCP_PLAN.md §2.6, Q6)
INSPECTOR_FILTERS = ["element_ids", "stories", "member_types", "max_items"]  # §2.6, details of 10 December 2026
# The frame of MCP_PLAN.md §2.6 (as in tests/test_inspector_filters.py): 3D, 4 x 4 bays, 8 stories, so 200 columns,
# 320 beams, and 25 footings: 545 designed members
DESIGNED_FRAME = (
    ("create_frame_model", {"dimension": "3d", "bays_x": 4, "bays_y": 4, "bay_width": 6.0, "num_stories": 8,
                            "story_height": 3.5, "fc": 27580.0, "slab_type": "concrete_slab"}),
    ("apply_gravity_loads", {"occupancy": "office", "superimposed_dead": 1.5}),
    ("generate_load_combinations", {}),
    ("apply_aci_stiffness_modifiers", {"mode": "aci_cracked"}),
    ("run_analysis", {}),
    ("run_design", {"design_case_id": "D"}),
)
RESULT_FILE = re.compile(r"(?P<tool>[a-z_]+)_\d{8}-\d{6}-\d{6}\.json")


def test_t6_a_result_above_the_limit_goes_to_a_new_file_and_the_reply_summarizes_it(make_host, tmp_path) -> None:
    host = make_host("design")
    whole_detailing = {"design_case_id": "D", "max_items": 545}

    async def body(client):
        for name, arguments in DESIGNED_FRAME:
            assert (await client.call_tool(name, arguments)).is_error is False, name
        return [await client.call_tool("inspect_detailing_results", arguments)
                for arguments in ({"design_case_id": "D"}, whole_detailing, whole_detailing)]

    started = time.perf_counter()
    default, large, again = run_client(host, body)
    elapsed = time.perf_counter() - started
    full_text = runner_json(host.runner, "inspect_detailing_results", whole_detailing)
    full = json.loads(full_text)
    assert len(full_text) > LIMIT

    # Under the limit: whole and unchanged
    assert default.is_error is False and len(default.content[0].text) <= LIMIT
    assert default.content[0].text == runner_json(host.runner, "inspect_detailing_results", {"design_case_id": "D"})
    assert "output_too_large" not in default.structured_content

    # Above the limit: the summary
    summary = large.structured_content
    assert large.is_error is False and json.loads(large.content[0].text) == summary
    assert len(large.content[0].text) <= LIMIT
    assert summary["output_too_large"] is True and summary["size"] == len(full_text) and summary["limit"] == LIMIT
    assert {key: summary[key] for key in ("status", "tool", "error", "next_suggested_stage")} == {
        key: full[key] for key in ("status", "tool", "error", "next_suggested_stage")}
    assert sorted(summary["data"]) == ["anchorage", "bar_system", "design_case_id", "length_unit", "n_schedule_items",
                                       "total_weight", "units", "weight_unit"]  # the scalars
    assert all(summary["data"][key] == full["data"][key] for key in summary["data"])
    omitted = {entry["key"]: entry for entry in summary["omitted"]}
    assert sorted(omitted) == ["elements", "filter", "weight_by_bar_size"]
    assert omitted["elements"]["items"] == 545 and omitted["filter"]["items"] == len(full["data"]["filter"])
    for key, entry in omitted.items():
        assert entry["characters"] == len(json.dumps(full["data"][key])), key
    assert summary["filter_arguments"] == INSPECTOR_FILTERS

    # The full result, in a new file in the work folder each time
    paths = [Path(summary["path"]), Path(again.structured_content["path"])]
    assert paths[0] != paths[1] and all(p.parent == tmp_path.resolve() / "mcp_results" for p in paths)
    assert all(RESULT_FILE.fullmatch(p.name)["tool"] == "inspect_detailing_results" for p in paths)
    assert all(json.loads(p.read_text(encoding="utf-8")) == full for p in paths)
    print(f"T6: the 4 x 4 x 8 frame and three inspections through the server took {elapsed:.1f} s")


def _large_inspection(project=None, **arguments):
    """A design inspection above the limit with every kept list (MCP_PLAN.md §2.6) and one large list."""
    return ToolResult.success("inspect_design_results", {
        "governing_dcr": 0.93, "passed": True, "saved_state": "saved", "units": "kN, m",
        "defaults_applied": [{"name": "fy", "value": 420.0}], "not_checked": ["shells"], "not_read": ["tendons"],
        "messages": ["a message"], "warnings": ["a warning"], "notes": ["a note"],
        "rows": [{"id": i, "dcr": 0.5} for i in range(2000)], "by_story": {"S1": [1, 2]},
        **arguments})


def test_t6_the_summary_keeps_the_scalars_and_the_listed_keys_whole(make_host) -> None:
    host = make_host("design")
    host.runner._tool_map["inspect_design_results"] = _large_inspection
    result = run_client(host, lambda client: client.call_tool("inspect_design_results", {}))
    summary = result.structured_content
    assert summary["output_too_large"] is True and result.is_error is False
    assert summary["data"] == {
        "governing_dcr": 0.93, "passed": True, "saved_state": "saved", "units": "kN, m",
        "defaults_applied": [{"name": "fy", "value": 420.0}], "not_checked": ["shells"], "not_read": ["tendons"],
        "messages": ["a message"], "warnings": ["a warning"], "notes": ["a note"]}
    rows = [{"id": i, "dcr": 0.5} for i in range(2000)]
    assert summary["omitted"] == [{"key": "rows", "characters": len(json.dumps(rows)), "items": 2000},
                                  {"key": "by_story", "characters": len('{"S1": [1, 2]}'), "items": 1}]
    assert summary["filter_arguments"] == INSPECTOR_FILTERS
    assert json.loads(Path(summary["path"]).read_text(encoding="utf-8"))["data"]["rows"] == rows


def test_t6_when_even_the_summary_is_above_the_limit_only_the_path_and_counts_remain(make_host) -> None:
    host = make_host("design")
    long_notes = ["n" * 100] * 500  # a kept list of 51 000 characters

    def inspection(project=None, **arguments):
        return ToolResult.failure("inspect_design_results",
                                  AgentError(error_type="stale_result", message="Run design again."),
                                  data={"notes": long_notes, "governing_dcr": 1.2})

    host.runner._tool_map["inspect_design_results"] = inspection
    result = run_client(host, lambda client: client.call_tool("inspect_design_results", {}))
    reply = result.structured_content
    assert result.is_error is True and len(result.content[0].text) <= LIMIT
    assert sorted(reply) == ["error", "filter_arguments", "limit", "omitted", "output_too_large", "path", "size"]
    assert reply["error"]["error_type"] == "stale_result" and reply["filter_arguments"] == INSPECTOR_FILTERS
    assert reply["omitted"] == [{"key": "notes", "characters": len(json.dumps(long_notes)), "items": 500},
                                {"key": "governing_dcr", "characters": 3}]
    assert json.loads(Path(reply["path"]).read_text(encoding="utf-8"))["data"]["notes"] == long_notes


# T13 ------------------------------------------------------------------------------------------------------------

def _call(host: ToolHost, name: str, arguments: dict):
    return run_client(host, lambda client: client.call_tool(name, arguments))


@pytest.fixture
def frame_host(make_host):
    host = make_host("design")
    assert _call(host, "create_frame_model", FRAME).is_error is False
    return host


@pytest.mark.parametrize("output_path", ["{outside}/model.s2k", "../model.s2k", "sub/../../model.s2k"],
                         ids=["absolute", "dot-dot", "dot-dot-inside"])
def test_t13_an_export_that_leaves_the_work_folder_is_refused(frame_host, tmp_path, output_path) -> None:
    path = output_path.format(outside=tmp_path.parent)  # make_host's work folder is tmp_path
    result = _call(frame_host, "export_to_sap2000", {"output_path": path})
    error = result.structured_content["error"]
    assert result.is_error is True and error["error_type"] == "path_not_allowed"
    assert str(tmp_path.resolve()) in error["message"] and "Choose a new file name inside the work folder" in (
        error["message"])
    assert not (tmp_path.parent / "model.s2k").exists()


def test_t13_an_existing_file_the_server_did_not_write_is_never_overwritten(frame_host, tmp_path) -> None:
    engineer = tmp_path / "engineer.s2k"
    engineer.write_text("the engineer's model", encoding="utf-8")
    for name in ("export_to_sap2000", "export_to_etabs", "generate_drawings"):
        result = _call(frame_host, name, {"output_path": "engineer.s2k"})
        assert result.structured_content["error"]["error_type"] == "path_not_allowed", name
        assert str(engineer.resolve()) in result.structured_content["error"]["message"]
    assert engineer.read_text(encoding="utf-8") == "the engineer's model"


def test_t13_the_assistants_report_export_follows_the_same_rules(make_host, tmp_path) -> None:
    host = make_host("assistant")
    (tmp_path / "check.md").write_text("the engineer's notes", encoding="utf-8")
    for path in ("check.md", "../check.md"):
        result = _call(host, "export_model_check_report", {"path": path, "format": "markdown"})
        assert result.structured_content["error"]["error_type"] == "path_not_allowed", path
    assert (tmp_path / "check.md").read_text(encoding="utf-8") == "the engineer's notes"


def test_t13_a_relative_path_resolves_against_the_work_folder_and_a_file_the_server_wrote_may_be_written_again(
        frame_host, tmp_path, monkeypatch) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # not the work folder
    first = _call(frame_host, "export_to_sap2000", {"output_path": "frame.s2k"})
    second = _call(frame_host, "export_to_sap2000", {"output_path": "frame.s2k"})
    expected = str((tmp_path / "frame.s2k").resolve())
    assert [r.is_error for r in (first, second)] == [False, False]
    assert first.structured_content["data"]["output_path"] == expected == second.structured_content["data"]["output_path"]
    assert not (elsewhere / "frame.s2k").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="directory junctions exist only on Windows")
def test_t13_a_written_path_through_a_junction_out_of_the_work_folder_is_refused(make_host, tmp_path) -> None:
    work, outside = tmp_path / "work", tmp_path / "outside"
    work.mkdir(), outside.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(work / "link"), str(outside)], check=True, capture_output=True)
    host = ToolHost("design", work)
    try:
        assert _call(host, "create_frame_model", FRAME).is_error is False
        result = _call(host, "export_to_sap2000", {"output_path": "link/model.s2k"})
        assert result.structured_content["error"]["error_type"] == "path_not_allowed"
        assert not (outside / "model.s2k").exists()
    finally:
        host.close()
        os.rmdir(work / "link")  # the junction only, never its target


def _recording(received: list, tool: str):
    def fake(project=None, **arguments):
        received.append(arguments)
        return ToolResult.success(tool, {"received": True})
    return fake


@pytest.mark.parametrize("tool", ["run_time_history", "run_response_spectrum"])
def test_t13_a_relative_record_file_resolves_against_the_work_folder_and_an_event_name_passes_unchanged(
        make_host, tmp_path, tool) -> None:
    host = make_host("design")
    received = []
    host.runner._tool_map[tool] = _recording(received, tool)
    for ground_motion in ("records/RSN6.AT2", "gm.csv", "elcentro", "loma_prieta:hor2"):
        assert _call(host, tool, {"ground_motion": ground_motion}).is_error is False
    assert [r["ground_motion"] for r in received] == [
        str((tmp_path / "records" / "RSN6.AT2").resolve()), str((tmp_path / "gm.csv").resolve()),
        "elcentro", "loma_prieta:hor2"]


def test_t13_a_read_path_may_lie_outside_the_work_folder(make_host, tmp_path) -> None:
    host = make_host("design")
    received = []
    host.runner._tool_map["import_from_sap2000"] = _recording(received, "import_from_sap2000")
    outside = tmp_path.parent / "engineer_models" / "frame.s2k"
    for path in (str(outside), "frame.s2k"):
        assert _call(host, "import_from_sap2000", {"s2k_path": path}).is_error is False
    assert [r["s2k_path"] for r in received] == [str(outside.resolve()), str((tmp_path / "frame.s2k").resolve())]


def test_t13_a_path_that_is_not_a_string_is_refused(frame_host) -> None:
    result = _call(frame_host, "export_to_sap2000", {"output_path": ["a.s2k"]})
    assert result.structured_content["error"]["error_type"] == "invalid_arguments"


# Server tools save_project and open_project (MCP_PLAN.md §2.5, Q5) -------------------------------------------------

def test_save_project_and_open_project_round_trip_the_project_through_the_runner(frame_host, tmp_path) -> None:
    host = frame_host
    saved_project = host.runner.project
    saved = _call(host, "save_project", {"path": "frame.json"})
    assert saved.is_error is False and (tmp_path / "frame.json").is_file()
    assert _call(host, "save_project", {"path": "frame.json"}).is_error is False  # a file the server wrote
    assert _call(host, "create_frame_model", {**FRAME, "num_bays": 3}).is_error is False
    assert host.runner.project is not saved_project

    opened = _call(host, "open_project", {"path": "frame.json"})
    assert opened.is_error is False and opened.structured_content["tool"] == "open_project"
    assert host.runner.project is not saved_project  # open_project replaced the project with the file's
    assert host.runner.project.model_dump(mode="json") == saved_project.model_dump(mode="json")
    assert opened.structured_content["next_suggested_stage"] == "MODEL_CREATED"
    assert [(e["tool"], e["status"]) for e in host.runner.state.tool_log][-2:] == [
        ("create_frame_model", "success"), ("open_project", "success")]  # the runner's workflow state


def test_save_project_follows_the_written_path_rules(frame_host, tmp_path) -> None:
    (tmp_path / "engineer.json").write_text("{}", encoding="utf-8")
    for path in ("engineer.json", str(tmp_path.parent / "frame.json")):
        result = _call(frame_host, "save_project", {"path": path})
        assert result.structured_content["error"]["error_type"] == "path_not_allowed", path
    assert (tmp_path / "engineer.json").read_text(encoding="utf-8") == "{}"


def test_the_server_tools_get_the_runners_argument_checks_and_error_conversion(make_host) -> None:
    host = make_host("design")
    misspelt = _call(host, "save_project", {"paths": "frame.json"})
    assert misspelt.structured_content["error"]["error_type"] == "invalid_arguments"
    assert "'paths' (did you mean 'path'?)" in misspelt.structured_content["error"]["message"]
    missing = _call(host, "open_project", {})  # no path: the call raises inside the runner
    assert missing.structured_content["error"]["error_type"] == "tool_execution_error"
    nothing = _call(host, "save_project", {"path": "empty.json"})
    assert nothing.structured_content["error"]["error_type"] == "missing_input"


@pytest.mark.parametrize("name", ["save_project", "open_project"])
def test_the_server_tools_are_refused_by_name_on_an_assistant_server(make_host, tmp_path, name) -> None:
    host = make_host("assistant")
    result = _call(host, name, {"path": "frame.json"})
    assert result.is_error is True and result.structured_content["error"]["error_type"] == "tool_not_available"
    assert not (tmp_path / "frame.json").exists() and host.runner.project is None
