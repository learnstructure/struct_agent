"""
T10 of the MCP server (``MCP_PLAN.md`` §5, milestone M4): progress and cancellation of long calls.

The slow tool is a registry tool of the host's runner replaced by a function that waits on an event (``_Gate``).
Every wait is bounded, and the progress interval is shortened through ``long_calls.PROGRESS_INTERVAL_S``. The tests
run in process with the SDK's in-memory client, in its default (direct) mode, whose cancellation is structural,
and, where the wire matters, in its ``legacy`` mode, which speaks JSON-RPC: there the client's cancellation is the
``notifications/cancelled`` that a stdio client sends, and progress travels as ``notifications/progress``.
"""

from __future__ import annotations

import functools
import json
import re
import threading
from datetime import datetime

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
import mcp_types as types  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.server.session import ServerSession  # noqa: E402

import struct_agent.mcp_server.long_calls as long_calls  # noqa: E402
from struct_agent.mcp_server.server import build_server  # noqa: E402
from struct_agent.tools.base import AgentError, ToolResult  # noqa: E402

from test_mcp_assistant import _open_etabs, _running, e2k_read  # noqa: E402,F401
from test_mcp_server import FRAME, make_host  # noqa: E402,F401

INTERVAL = 0.05  # seconds between progress notifications in these tests
WAIT = 30.0      # the bound of every wait
SLOW = "inspect_dynamic_results"
RUNNING = re.compile(rf"{SLOW}: running, \d+ s")
# Before the worker thread takes the call up, it waits in the queue behind nothing
REPORTED = re.compile(rf"{SLOW}: (running|waiting in the queue), \d+ s")


class _Gate:
    """A slow call: ``started`` is set when it runs, and it returns once ``release`` is set."""

    def __init__(self) -> None:
        self.started, self.release, self.ran = threading.Event(), threading.Event(), []

    def hold(self, arguments: dict) -> None:
        self.started.set()
        assert self.release.wait(WAIT), "the slow call was never released"
        self.ran.append(arguments)


def _slow(host, gate: _Gate, ok: bool) -> None:
    """Replace ``inspect_dynamic_results`` by a slow tool that succeeds or fails with ``stale_result``."""

    def fake(project=None, analysis_case_id=None):
        gate.hold({"analysis_case_id": analysis_case_id})
        if ok:
            return ToolResult.success(SLOW, {"tag": analysis_case_id})
        return ToolResult.failure(SLOW, AgentError(error_type="stale_result", message="Run the analysis again."))

    host.runner._tool_map[SLOW] = fake


def _slowed(host, tool: str, gate: _Gate) -> None:
    """Make the real ``tool`` of the runner wait on ``gate`` before it runs (same signature, so the runner passes the
    same arguments)."""
    real = host.runner._tool_map[tool]

    @functools.wraps(real)
    def slowed(*args, **kwargs):
        gate.hold(kwargs)
        return real(*args, **kwargs)

    host.runner._tool_map[tool] = slowed


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(long_calls, "PROGRESS_INTERVAL_S", INTERVAL)


@pytest.fixture
def abandoned(monkeypatch):
    """Set once the server has handled a cancellation (``CallQueue._abandon``), so a test releases the slow call only
    after the server knows it was cancelled."""
    event = threading.Event()
    original = long_calls.CallQueue._abandon

    def spy(self, name, future):
        original(self, name, future)
        event.set()

    monkeypatch.setattr(long_calls.CallQueue, "_abandon", spy)
    return event


def run(host, body, mode: str, **client_options):
    """``await body(client)`` with the SDK's in-memory client in ``mode``, bounded by :data:`WAIT`."""

    async def go():
        with anyio.fail_after(WAIT):
            async with Client(build_server(host), mode=mode, **client_options) as client:
                return await body(client)

    return anyio.run(go)


async def _wait(event: threading.Event) -> None:
    assert await anyio.to_thread.run_sync(event.wait, WAIT), "a bounded wait expired"


async def _cancelled_call(client, name: str, arguments: dict, started: threading.Event) -> list:
    """Call ``name``, then cancel the call from the client once ``started`` is set; returns what the call returned
    (nothing, when the cancellation works)."""
    received, scope = [], anyio.CancelScope()

    async def call():
        with scope:
            received.append(await client.call_tool(name, arguments))

    async with anyio.create_task_group() as group:
        group.start_soon(call)
        await _wait(started)
        scope.cancel()
    assert scope.cancelled_caught
    return received


def _notes(result) -> list:
    """The host notes of a result, checked to be the same in the structured content and the text."""
    assert json.loads(result.content[0].text) == result.structured_content
    return result.structured_content["host_notes"]


# Progress --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_t10_a_long_call_with_a_progress_token_reports_the_elapsed_seconds(make_host, fast, mode) -> None:
    host = make_host("design")
    gate = _Gate()
    _slow(host, gate, ok=True)
    seen = []

    async def on_progress(progress, total, message):
        seen.append((progress, total, message))
        if len(seen) == 3:
            gate.release.set()

    result = run(host, lambda client: client.call_tool(SLOW, {"analysis_case_id": "a"}, progress_callback=on_progress),
                 mode)
    assert result.is_error is False and result.structured_content["data"] == {"tag": "a"}
    assert len(seen) >= 3
    progress = [p for p, _, _ in seen]
    assert all(later > earlier > 0 for earlier, later in zip(progress, progress[1:]))  # the spec: it MUST increase
    assert all(total is None for _, total, _ in seen)
    assert all(REPORTED.fullmatch(message) for _, _, message in seen) and RUNNING.fullmatch(seen[-1][2]), seen


def test_t10_without_a_progress_token_nothing_is_sent(make_host, fast, monkeypatch) -> None:
    """Over JSON-RPC: the server reports progress through the SDK's report_progress (counted), and the client
    receives a progress notification only for the call that carried a token."""
    host = make_host("design")
    reports, notifications = [], []
    original = ServerSession.report_progress

    async def counted(self, progress, total=None, message=None):
        reports.append(message)
        await original(self, progress, total, message)

    async def on_message(message) -> None:
        if isinstance(message, types.ProgressNotification):
            notifications.append(message.params.message)

    monkeypatch.setattr(ServerSession, "report_progress", counted)

    async def body(client):
        for token in (False, True):
            gate = _Gate()
            _slow(host, gate, ok=True)
            async with anyio.create_task_group() as group:
                if token:
                    group.start_soon(functools.partial(client.call_tool, SLOW, {"analysis_case_id": "t"},
                                                       progress_callback=lambda *a: anyio.sleep(0)))
                else:
                    group.start_soon(client.call_tool, SLOW, {"analysis_case_id": "n"})
                await _wait(gate.started)
                while len(reports) < 3:  # three reports for this call
                    await anyio.sleep(INTERVAL)
                gate.release.set()
            if not token:
                assert notifications == [] and reports, "report_progress ran, and nothing reached the client"
                reports.clear()

    run(host, body, "legacy", message_handler=on_message)
    assert any(RUNNING.fullmatch(message) for message in notifications)
    assert all(REPORTED.fullmatch(message) for message in notifications), notifications


def test_t10_a_call_waiting_in_the_queue_reports_the_call_it_waits_for(make_host, fast) -> None:
    host = make_host("design")
    gate = _Gate()
    _slow(host, gate, ok=True)
    seen = []

    async def on_progress(progress, total, message):
        seen.append(message)
        gate.release.set()

    async def body(client):
        async with anyio.create_task_group() as group:
            group.start_soon(client.call_tool, SLOW, {"analysis_case_id": "a"})
            await _wait(gate.started)
            return await client.call_tool("inspect_project", {}, progress_callback=on_progress)

    result = run(host, body, "auto")
    assert result.structured_content["tool"] == "inspect_project"
    assert re.fullmatch(rf"inspect_project: waiting for {SLOW}, \d+ s", seen[0]), seen


# Cancellation ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("ok", [True, False], ids=["succeeds", "fails"])
def test_t10_a_cancelled_call_finishes_and_the_next_result_carries_its_note_once(
        make_host, fast, abandoned, mode, ok) -> None:
    host = make_host("design")
    gate = _Gate()
    _slow(host, gate, ok=ok)

    async def body(client):
        received = await _cancelled_call(client, SLOW, {"analysis_case_id": "c"}, gate.started)
        await _wait(abandoned)
        gate.release.set()
        return received, await client.call_tool("inspect_project", {}), await client.call_tool("inspect_project", {})

    received, following, last = run(host, body, mode)
    assert received == []  # the cancelled call's result never reached the client
    assert gate.ran == [{"analysis_case_id": "c"}]  # it ran to its end
    (note,) = _notes(following)
    assert {key: note[key] for key in ("kind", "tool", "status", "error_type")} == {
        "kind": "cancelled_call_finished", "tool": SLOW, "status": "success" if ok else "failed",
        "error_type": None if ok else "stale_result"}
    assert datetime.fromisoformat(note["finished_at"]).tzinfo is not None
    assert note["message"].startswith(f"The cancelled call {SLOW} could not be stopped")
    assert ("succeeded" in note["message"]) is ok
    assert following.structured_content["tool"] == "inspect_project"
    assert "host_notes" not in last.structured_content  # given once


def test_t10_a_cancelled_call_that_succeeds_changes_the_project_as_any_call(make_host, fast, abandoned) -> None:
    host = make_host("design")
    gate = _Gate()
    _slowed(host, "create_frame_model", gate)

    async def body(client):
        received = await _cancelled_call(client, "create_frame_model", FRAME, gate.started)
        await _wait(abandoned)
        gate.release.set()
        return received, await client.call_tool("inspect_project", {})

    received, inspected = run(host, body, "legacy")
    assert received == [] and inspected.is_error is False
    assert host.runner.project is not None  # the runner replaced the project, as for any create_frame_model
    assert inspected.structured_content["data"]["n_elements"] == len(host.runner.project.model.elements) > 0
    assert [(e["tool"], e["status"]) for e in host.runner.state.tool_log] == [
        ("create_frame_model", "success"), ("inspect_project", "success")]
    (note,) = _notes(inspected)
    assert (note["tool"], note["status"]) == ("create_frame_model", "success") and "binding" not in note


def test_t10_a_cancelled_import_open_model_sets_the_binding(make_host, fast, abandoned, monkeypatch, tmp_path,
                                                            e2k_read) -> None:
    sessions = _open_etabs(monkeypatch, tmp_path, e2k_read)
    _running(monkeypatch, {"ETABS.exe": {4242}})
    host = make_host("assistant")
    gate = _Gate()
    _slowed(host, "import_open_model", gate)

    async def body(client):
        received = await _cancelled_call(client, "import_open_model", {"program": "etabs"}, gate.started)
        await _wait(abandoned)
        gate.release.set()
        return received, await client.call_tool("describe_model", {"topic": "sections"})

    received, described = run(host, body, "legacy")
    assert received == [] and described.is_error is False
    assert host.binding.bound == ("etabs", 4242) and sessions[-1].attached_pid == 4242
    (note,) = _notes(described)
    assert (note["tool"], note["status"]) == ("import_open_model", "success")
    assert note["binding"] == {"program": "etabs", "process_id": 4242}


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_t10_a_call_cancelled_in_the_queue_never_runs(make_host, fast, abandoned, mode) -> None:
    host = make_host("design")
    gate, queued = _Gate(), _Gate()
    _slow(host, gate, ok=True)
    _slowed(host, "inspect_project", queued)
    queued.release.set()  # inspect_project would run at once, if it ran

    async def body(client):
        first = []

        async def call_first():
            first.append(await client.call_tool(SLOW, {"analysis_case_id": "first"}))

        async with anyio.create_task_group() as group:
            group.start_soon(call_first)
            await _wait(gate.started)
            received = await _cancelled_call(client, "inspect_project", {}, _Queued(host))
            await _wait(abandoned)
            gate.release.set()
        return received, first[0], await client.call_tool(SLOW, {"analysis_case_id": "next"})

    received, first, following = run(host, body, mode)
    assert received == [] and queued.ran == []  # removed from the queue: it never ran
    assert gate.ran == [{"analysis_case_id": "first"}, {"analysis_case_id": "next"}]
    # The next result the client receives is the one of the call that held the worker
    (note,) = _notes(first)
    assert (note["kind"], note["tool"]) == ("cancelled_call_not_run", "inspect_project")
    assert "before it ran" in note["message"]
    assert "host_notes" not in following.structured_content


class _Queued:
    """Waits (as ``threading.Event.wait``) until the host's queue holds a second unfinished call: the one to cancel
    while the first holds the worker."""

    def __init__(self, host) -> None:
        self.host = host

    def wait(self, timeout: float) -> bool:
        pause = threading.Event()
        for _ in range(int(timeout / 0.01)):
            if len(self.host.calls._names) >= 2:
                return True
            pause.wait(0.01)
        return False
