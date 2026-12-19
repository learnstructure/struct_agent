"""
Tests of the MCP server's assistant toolset (``MCP_PLAN.md`` §5, milestone M3): T11 the assistant on a read model, T12
the binding to one SAP2000 or ETABS instance, T14 the prompts and the instructions, and the server tool
``list_programs``.

All run in process, through the SDK's in-memory client. No program is started or attached to: the instances are
monkeypatched (``program_pids``, ``list_instances``, and ``read_instance`` of ``struct_link.backends.csi.instances``),
and the open model
is a fake session that returns the project read from the ETABS reference file with its read report.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

from mcp.shared.exceptions import MCPError  # noqa: E402

import struct_link.backends.csi.instances as csi_instances  # noqa: E402
from struct_link.backends.csi.etabs.file_reader import EtabsFileReader  # noqa: E402
from struct_link.backends.csi.instances import ProgramInstance  # noqa: E402

from struct_agent.llm import AgentRunner  # noqa: E402
from struct_agent.llm.prompts import (  # noqa: E402
    BINDING_RULE,
    DEFAULT_SYSTEM_PROMPT,
    NO_INVENTED_NUMBERS,
    NO_INVENTED_STORIES,
    NO_SIZING_WHEN_GIVEN,
    NUMBERS_FROM_TOOLS,
    OPEN_MODEL_READ,
    OPEN_RESULTS_READ,
    READ_WITHOUT_CHANGE,
    SELECT_OBJECTS,
    SLAB_TYPE_RULE,
    build_assistant_prompt,
    build_system_prompt,
)
from struct_agent.model_check import VALID_TOPICS  # noqa: E402
from struct_agent.testing.edit_fakes import FakeModel, FakeSession  # noqa: E402
from struct_agent.tools.base import AgentError, ToolResult  # noqa: E402

from test_mcp_server import _NoModel, make_host, run_client, runner_json  # noqa: E402,F401

E2K = Path(__file__).resolve().parents[2] / "struct_link/examples/output/etabs_sap_files/reference_etabs_model.e2k"
# SHA-256 of DEFAULT_SYSTEM_PROMPT (UTF-8): the benchmark's system prompt changes only with a decision (MCP_PLAN.md
# §3.3). Computed on 10 December 2026; renewed on 12 December 2026 for C2/C3; renewed on 13 December 2026 for
# set_load_pattern_types (ROADMAP.md §2 P1) and C7a define_modal_analysis / delete_analysis_case (research_paper/experiment_run.md),
# and again on 13 December 2026 for the RSA seismic_weight source (C7a follow-up, research_paper/experiment_run.md)
# and for the analysis_case_statuses line (C8 per-case staleness, approved by the user)
# and on 15 December 2026 for the mass source of the ELF and response spectrum W (C15a, decision D17: the active
# source, no run-time automatic source; research_paper/experiment_run.md)
# C24 (18 December 2026) adds the time-history amplitude rule to the shared design prompt.
SYSTEM_PROMPT_SHA256 = "75b04b7d03a9a023681f1574335d9bd241278e56488164899f73fe4e369d9dd3"

SAP = {"SAP2000.exe": {11, 12}}  # two SAP2000 instances, no ETABS
INSTANCES = [
    ProgramInstance(program="SAP2000", key="sap2000", process_id=11, version="27.1.0", model_file="C:\\m\\a.sdb",
                    problem=None),
    ProgramInstance(program="SAP2000", key="sap2000", process_id=12, version="27.1.0", model_file=None, problem=None),
    ProgramInstance(program="ETABS", key="etabs", process_id=21, version=None, model_file=None,
                    problem="Call was rejected by callee."),
]
BY_PID = {i.process_id: i for i in INSTANCES}


def _call(host, name: str, arguments: dict):
    return run_client(host, lambda client: client.call_tool(name, arguments))


def _running(monkeypatch, pids_by_image: dict) -> None:
    """The running instances, by executable name (``program_pids``), the list of ``list_instances``, and the read of
    one instance (``read_instance``): no test attaches to a program."""
    monkeypatch.setattr(csi_instances, "program_pids", lambda image: set(pids_by_image.get(image, ())))
    monkeypatch.setattr(csi_instances, "list_instances", lambda: list(INSTANCES))
    monkeypatch.setattr(csi_instances, "read_instance", lambda key, pid: BY_PID[pid])


def _recording(host, tool: str, received: list, ok: bool = True) -> None:
    """Replace ``tool`` in the host's runner by a function that records the arguments it receives."""

    def fake(project=None, **arguments):
        received.append(arguments)
        if ok:
            return ToolResult.success(tool, {"received": True})
        return ToolResult.failure(tool, AgentError(error_type="csi_attach_or_read_failure", message="busy"))

    host.runner._tool_map[tool] = fake


# T11 ------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def e2k_read():
    reader = EtabsFileReader()
    project = reader.read_project(E2K, allow_partial_import=True)
    return project, reader.read_report


class _OpenEtabs(FakeSession):
    """The open ETABS model of the fake program: read_model returns a copy of the reference file's project."""

    PROGRAM = "ETABS"
    IMAGE_NAME = "ETABS.exe"

    def __init__(self, folder: Path, read) -> None:
        super().__init__(FakeModel(folder, name="frame.EDB", text_suffix=".$et"))
        project, report = read
        self._project, self.read_report = project.model_copy(deep=True), report.model_copy(deep=True)
        self.dropped_items, self.messages, self.ignored_tables = list(report.dropped_items), [], []

    def read_model(self, allow_partial_import: bool = False):
        assert self.connected and allow_partial_import
        return self._project


def _open_etabs(monkeypatch, tmp_path: Path, e2k_read) -> list:
    sessions = []

    def session(key: str) -> _OpenEtabs:
        assert key == "etabs"
        sessions.append(_OpenEtabs(tmp_path / "program", e2k_read))
        return sessions[-1]

    monkeypatch.setattr("struct_link.registry.get_live_session", session)
    return sessions


def test_t11_the_assistant_checks_and_describes_the_read_model_as_the_registry_does(
        make_host, monkeypatch, tmp_path, e2k_read) -> None:
    sessions = _open_etabs(monkeypatch, tmp_path, e2k_read)
    _running(monkeypatch, {"ETABS.exe": {4242}})
    host = make_host("assistant")
    calls = [("import_open_model", {"program": "etabs"}), ("check_model", {})]
    calls += [("describe_model", {"topic": topic}) for topic in VALID_TOPICS]

    async def body(client):
        return [await client.call_tool(name, arguments) for name, arguments in calls]

    results = run_client(host, body)
    assert host.binding.bound == ("etabs", 4242)  # the one ETABS instance, filled in by the server
    # the server counted the instances without attaching; the read attached to the filled-in process only
    assert [s.attached_pid for s in sessions] == [None, 4242]

    direct = AgentRunner(provider=_NoModel())
    for result, (name, arguments) in zip(results, calls):
        arguments = {**arguments, "process_id": 4242} if name == "import_open_model" else arguments
        expected = runner_json(direct, name, arguments)
        assert result.is_error is False, (name, result.structured_content)
        assert result.content[0].text == expected, name
        assert result.structured_content == json.loads(expected), name


# T12 ------------------------------------------------------------------------------------------------------------

def test_t12_a_read_without_process_id_among_several_instances_is_refused_with_the_list(make_host, monkeypatch) -> None:
    _running(monkeypatch, {"SAP2000.exe": {11, 12}, "ETABS.exe": {21}})
    read = []  # (key, process ID) of each instance attached to and read
    monkeypatch.setattr(csi_instances, "read_instance", lambda key, pid: read.append((key, pid)) or BY_PID[pid])

    def every_instance():
        raise AssertionError("list_instances attaches to the instances of both programs")

    monkeypatch.setattr(csi_instances, "list_instances", every_instance)
    host = make_host("assistant")
    received = []
    _recording(host, "import_open_model", received)
    result = _call(host, "import_open_model", {"program": "sap2000"})
    reply = result.structured_content
    assert result.is_error is True and reply["error"]["error_type"] == "several_program_instances"
    assert reply["data"] == {"program": "sap2000", "instances": [asdict(i) for i in INSTANCES[:2]]}
    assert "11, 12" in reply["error"]["message"] and "process_id" in reply["error"]["message"]
    assert read == [("sap2000", 11), ("sap2000", 12)]  # exactly the counted ones; ETABS 21 is not attached to
    assert received == [] and host.binding.bound is None


@pytest.mark.parametrize("tool", ["import_open_model", "import_open_results"])
def test_t12_the_one_running_instance_is_filled_in_and_binds_the_server(make_host, monkeypatch, tool) -> None:
    _running(monkeypatch, {"SAP2000.exe": {11}, "ETABS.exe": {21}})
    host = make_host("assistant")
    received = []
    _recording(host, tool, received)
    assert _call(host, tool, {"program": "sap2000"}).is_error is False
    assert received == [{"program": "sap2000", "process_id": 11}]
    assert host.binding.bound == ("sap2000", 11)


def test_t12_a_read_without_a_running_instance_is_refused(make_host, monkeypatch) -> None:
    _running(monkeypatch, {"SAP2000.exe": {11}})
    host = make_host("assistant")
    received = []
    _recording(host, "import_open_results", received)
    result = _call(host, "import_open_results", {"program": "etabs"})
    error = result.structured_content["error"]
    assert result.is_error is True and error["error_type"] == "no_program_instance"
    assert "No ETABS instance is running" in error["message"] and "import_open_results again" in error["message"]
    assert received == [] and host.binding.bound is None


def test_t12_a_named_process_passes_unchanged_and_select_objects_acts_on_the_bound_process(
        make_host, monkeypatch) -> None:
    _running(monkeypatch, SAP)
    host = make_host("assistant")
    reads, selections = [], []
    _recording(host, "import_open_model", reads)
    _recording(host, "select_objects", selections)
    objects = [{"kind": "frame", "id": "B1"}]
    assert _call(host, "import_open_model", {"program": "sap2000", "process_id": 12}).is_error is False
    assert reads == [{"program": "sap2000", "process_id": 12}] and host.binding.bound == ("sap2000", 12)

    assert _call(host, "select_objects", {"objects": objects}).is_error is False
    assert _call(host, "select_objects", {"objects": objects, "process_id": 12}).is_error is False
    assert selections == [{"objects": objects, "process_id": 12}] * 2

    other = _call(host, "select_objects", {"objects": objects, "process_id": 11})
    error = other.structured_content["error"]
    assert other.is_error is True and error["error_type"] == "process_not_read"
    assert "import_open_model" in error["message"] and "process_id=11" in error["message"]
    assert len(selections) == 2  # the refused call never reached the tool


def test_t12_select_objects_before_any_read_is_refused(make_host, monkeypatch) -> None:
    _running(monkeypatch, SAP)
    host = make_host("assistant")
    selections = []
    _recording(host, "select_objects", selections)
    for arguments in ({}, {"process_id": 11}):
        result = _call(host, "select_objects", {"objects": [{"kind": "joint", "id": "1"}], **arguments})
        error = result.structured_content["error"]
        assert result.is_error is True and error["error_type"] == "no_model_read"
        assert "read the model first with import_open_model" in error["message"].lower()
    assert selections == []


def test_t12_a_failed_read_keeps_the_binding_and_omitted_values_count_as_omitted(make_host, monkeypatch) -> None:
    _running(monkeypatch, SAP)
    host = make_host("assistant")
    reads = []
    _recording(host, "import_open_model", reads)
    assert _call(host, "import_open_model", {"program": "sap2000", "process_id": "11"}).is_error is False
    assert host.binding.bound == ("sap2000", 11)  # the integer the tool received
    _recording(host, "import_open_model", reads, ok=False)
    assert _call(host, "import_open_model", {"program": "sap2000", "process_id": 12}).is_error is True
    assert host.binding.bound == ("sap2000", 11)
    # "null" is an omitted process_id for the runner, so the server counts the instances: two, refused
    refused = _call(host, "import_open_model", {"program": "sap2000", "process_id": "null"})
    assert refused.structured_content["error"]["error_type"] == "several_program_instances"
    assert [r["process_id"] for r in reads] == [11, 12]


def test_t12_a_malformed_read_reaches_the_tools_own_refusal(make_host, monkeypatch) -> None:
    _running(monkeypatch, SAP)
    host = make_host("assistant")
    for arguments in ({"program": "ansys"}, {"program": "sap2000", "process_id": -5}):
        result = _call(host, "import_open_model", arguments)
        assert result.structured_content["error"]["error_type"] == "invalid_input", arguments
    assert host.binding.bound is None


# list_programs --------------------------------------------------------------------------------------------------

def test_list_programs_returns_the_running_instances_as_data(make_host, monkeypatch) -> None:
    _running(monkeypatch, SAP)
    result = _call(make_host("assistant"), "list_programs", {})
    assert result.is_error is False and result.structured_content["tool"] == "list_programs"
    assert result.structured_content["data"] == {"instances": [
        {"program": "SAP2000", "key": "sap2000", "process_id": 11, "version": "27.1.0", "model_file": "C:\\m\\a.sdb",
         "problem": None},
        {"program": "SAP2000", "key": "sap2000", "process_id": 12, "version": "27.1.0", "model_file": None,
         "problem": None},
        {"program": "ETABS", "key": "etabs", "process_id": 21, "version": None, "model_file": None,
         "problem": "Call was rejected by callee."},
    ]}


# T14 ------------------------------------------------------------------------------------------------------------

EXPECTED_INSTRUCTIONS = {
    "design": (
        "Modeling, analysis, design, and exchange on the server's own project.\n"
        f"- {NO_INVENTED_NUMBERS} {NUMBERS_FROM_TOOLS}\n"
        f"- {SLAB_TYPE_RULE}\n"
        f"- Floor plans (create_model_from_plan_draft): {NO_INVENTED_STORIES}\n"
        f"- {NO_SIZING_WHEN_GIVEN}\n"
        "The full workflow is the MCP prompt 'design'."),
    "assistant": (
        "Reads and checks the model that the engineer has open in SAP2000 or ETABS.\n"
        f"- {NO_INVENTED_NUMBERS} {NUMBERS_FROM_TOOLS}\n"
        f"- {READ_WITHOUT_CHANGE}\n"
        f"- {BINDING_RULE}\n"
        "The full guidance is the MCP prompt 'assistant'."),
}


def test_t14_the_system_prompt_is_unchanged_and_holds_each_shared_line_once() -> None:
    assert hashlib.sha256(DEFAULT_SYSTEM_PROMPT.encode("utf-8")).hexdigest() == SYSTEM_PROMPT_SHA256
    assert build_system_prompt() == DEFAULT_SYSTEM_PROMPT
    for line in (NO_INVENTED_NUMBERS, NO_INVENTED_STORIES, NO_SIZING_WHEN_GIVEN, SLAB_TYPE_RULE, OPEN_MODEL_READ,
                 OPEN_RESULTS_READ, SELECT_OBJECTS):
        assert DEFAULT_SYSTEM_PROMPT.count(line) == 1, line
    assert "{" + "select_objects}" not in build_system_prompt(allow_resizing=False)  # every placeholder filled


@pytest.mark.parametrize("toolset, text", [("design", DEFAULT_SYSTEM_PROMPT), ("assistant", build_assistant_prompt())],
                         ids=["design", "assistant"])
def test_t14_each_toolset_lists_its_prompt_and_sends_its_instructions(make_host, toolset, text) -> None:
    async def body(client):
        listed = await client.list_prompts()
        prompt = await client.get_prompt(toolset)
        other = "assistant" if toolset == "design" else "design"
        refusals = []
        for name, arguments in ((other, None), (toolset, {"x": "1"})):
            with pytest.raises(MCPError) as refused:
                await client.get_prompt(name, arguments)
            refusals.append(refused.value.message)
        return listed, prompt, client.instructions, refusals

    listed, prompt, instructions, refusals = run_client(make_host(toolset), body)
    assert [p.name for p in listed.prompts] == [toolset] and listed.prompts[0].description
    assert [(m.role, m.content.type) for m in prompt.messages] == [("user", "text")]
    assert prompt.messages[0].content.text == text
    assert instructions == EXPECTED_INSTRUCTIONS[toolset]
    assert "offers the prompt" in refusals[0] and "takes no arguments" in refusals[1]


def test_t14_the_assistant_prompt_has_the_open_model_lines_and_the_binding_rule_and_no_edit_line() -> None:
    prompt = build_assistant_prompt()
    for line in (NO_INVENTED_NUMBERS, NUMBERS_FROM_TOOLS, READ_WITHOUT_CHANGE, OPEN_MODEL_READ, OPEN_RESULTS_READ,
                 SELECT_OBJECTS, BINDING_RULE):
        assert prompt.count(line) == 1, line
    assert "propose_" not in prompt and "confirm" not in prompt
