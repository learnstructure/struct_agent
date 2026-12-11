"""
The SAP2000 and ETABS instances that the MCP server starts (``MCP_PLAN.md`` §3.4, milestone M4): the record file in
the work folder, the kill at shutdown (only the recorded processes, without COM), the console control handler, and
the listing at the next start.

No test starts a CSI program. Where a test needs a running "started instance", it is a Python child process that
sleeps, started through a SAP2000 session whose program and helper are fakes, so that the real record, the real
process identity, and the real ``kill_process_tree`` act on it. A second child stands for an instance that the
engineer runs: it must survive. The test kills every child it started.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

import struct_link.backends.csi.com as csi_com  # noqa: E402
import struct_link.backends.csi.live_session as csi_live  # noqa: E402
from struct_link.backends.csi.com import process_identity  # noqa: E402
from struct_link.backends.csi.live_session import StartedProcess  # noqa: E402
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession  # noqa: E402

from struct_agent.mcp_server import started  # noqa: E402
from struct_agent.mcp_server.work_folder import WorkFolder  # noqa: E402

from test_mcp_server import make_host  # noqa: E402,F401

WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="process identities and taskkill exist only on Windows")
SLEEPER = [sys.executable, "-c", "import time; time.sleep(300)"]
WAIT = 60.0
# 1 January 2026, 00:00 UTC as a Windows creation time: 100-ns intervals since 1 January 1601 (hand count: 425 years,
# 103 leap days)
NEW_YEAR_2026 = (425 * 365 + 103) * 86_400 * 10_000_000


def _until(condition, what: str) -> None:
    deadline = time.monotonic() + WAIT
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)


@pytest.fixture
def no_client_job(monkeypatch):
    """The SDK's stdio client puts the server in a Windows Job Object that kills the server's whole process tree when
    the client stops it, which would also end a program the server started. Without the job, only the server's own
    shutdown can end it: that is what the tests check. Real clients differ, and the server must not rely on any."""
    import mcp.os.win32.utilities as win32_utilities

    monkeypatch.setattr(win32_utilities, "_create_job_object", lambda: None)


@pytest.fixture
def children():
    """Child processes of the test (sleeping Pythons); each is killed at the end."""
    started_children = []

    def spawn() -> subprocess.Popen:
        started_children.append(subprocess.Popen(SLEEPER))
        _until(lambda: process_identity(started_children[-1].pid) is not None, "a child process")
        return started_children[-1]

    yield spawn
    for child in started_children:
        child.kill()
        child.wait(30)


# The record file ------------------------------------------------------------------------------------------------

class _FakeApp:
    SapModel = object()

    def ApplicationStart(self, Visible: bool = False) -> int:
        return 0

    def ApplicationExit(self, save: bool) -> int:
        return 0


def _fake_program(monkeypatch, new_pids: set) -> None:
    """SAP2000 sessions start a fake program whose processes ``new_pids`` appear at CreateObject; the process
    identity of a pid in ``new_pids`` is (SAP2000.exe, NEW_YEAR_2026)."""
    running: set = set()

    class Helper:
        def CreateObject(self, path):
            running.update(new_pids)
            return _FakeApp()

    monkeypatch.setattr(Sap2000LiveSession, "_helper", lambda self: Helper())
    monkeypatch.setattr(csi_live, "program_pids", lambda image: set(running))
    monkeypatch.setattr(csi_live, "wait_for_exit", lambda pid, image, timeout: running.discard(pid) is None)
    monkeypatch.setattr(csi_live, "process_identity", lambda pid: ("SAP2000.exe", NEW_YEAR_2026) if pid in running else None)
    monkeypatch.setattr(Sap2000LiveSession, "_started_pid",
                        lambda self, before: csi_live.CsiLiveSession._started_pid(self, before, timeout=0.0))


def test_the_record_file_lists_a_started_instance_while_it_runs(make_host, monkeypatch, tmp_path) -> None:
    _fake_program(monkeypatch, {4321})
    host = make_host("design")
    record = tmp_path / "mcp_started_processes" / f"server_{os.getpid()}.json"
    session = Sap2000LiveSession(program_path=tmp_path / "SAP2000.exe", model_dir=tmp_path / "model")
    try:
        session.start()
        written = json.loads(record.read_text(encoding="utf-8"))
    finally:
        session.close()
    assert written["server"]["pid"] == os.getpid()
    assert written["server"]["image_name"].lower() == Path(sys.executable).name.lower()
    assert written["processes"] == [{"pid": 4321, "image_name": "SAP2000.exe", "start_time": NEW_YEAR_2026,
                                     "started_at": started.start_time_text(NEW_YEAR_2026), "program": "SAP2000"}]
    assert not record.exists()  # nothing recorded: the file is deleted
    assert host.started.path == record


def test_a_start_without_a_process_id_writes_no_record_and_is_logged(make_host, monkeypatch, tmp_path,
                                                                     caplog) -> None:
    _fake_program(monkeypatch, {4321, 4322})  # two new processes at once: _started_pid finds none
    make_host("design")
    session = Sap2000LiveSession(program_path=tmp_path / "SAP2000.exe", model_dir=tmp_path / "model")
    try:
        with caplog.at_level(logging.WARNING, logger=started.__name__):
            session.start()
    finally:
        session.close()
    assert not (tmp_path / "mcp_started_processes").exists()
    (message,) = [r.getMessage() for r in caplog.records if r.name == started.__name__]
    assert message.startswith("SAP2000 was started, but its process ID is unknown") and "cannot close it" in message


def test_start_time_text_reads_the_windows_creation_time() -> None:
    assert datetime.fromisoformat(started.start_time_text(NEW_YEAR_2026)) == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert started.start_time_text(None) is None


# The kill at shutdown --------------------------------------------------------------------------------------------

def test_kill_started_kills_only_the_recorded_processes_that_run_as_recorded(monkeypatch) -> None:
    identities = {101: ("SAP2000.exe", 1), 102: ("SAP2000.exe", 9), 104: ("ETABS.exe", 4), 900: ("SAP2000.exe", 5)}
    record = (StartedProcess(101, "SAP2000", "SAP2000.exe", 1),   # runs as recorded: killed
              StartedProcess(102, "SAP2000", "SAP2000.exe", 2),   # its ID now belongs to a later process
              StartedProcess(103, "SAP2000", "SAP2000.exe", 3),   # ended
              StartedProcess(104, "ETABS", "ETABS.exe", 4),       # runs as recorded: killed
              StartedProcess(105, "ETABS", "ETABS.exe", None))    # had ended when it was read
    killed = []
    monkeypatch.setattr(csi_live, "started_processes", lambda: record)
    monkeypatch.setattr(csi_com, "process_identity", identities.get)
    monkeypatch.setattr(csi_com, "kill_process_tree", killed.append)
    assert [p.pid for p in started.kill_started()] == [101, 104]
    assert killed == [101, 104]  # 900, the engineer's, is not in the record and never touched


def test_a_console_event_kills_the_started_instances_and_passes_the_event_on(monkeypatch) -> None:
    killed = []
    monkeypatch.setattr(csi_live, "started_processes", lambda: (StartedProcess(101, "SAP2000", "SAP2000.exe", 1),))
    monkeypatch.setattr(csi_com, "process_identity", {101: ("SAP2000.exe", 1)}.get)
    monkeypatch.setattr(csi_com, "kill_process_tree", killed.append)
    for event in (0, 1, 2):  # Ctrl+C, Ctrl+Break, the console window closed
        assert started.on_console_event(event) is False  # the next handler still acts (Python's, or the default)
    assert killed == [101, 101, 101]


@WINDOWS
def test_the_console_handler_is_registered() -> None:
    assert started.install_console_handler() is not None


_SERVER_THAT_STARTS_AN_INSTANCE = """
import os
import subprocess
import sys
import time

import struct_link.backends.csi.live_session as live
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession
from struct_agent.llm import runner
import struct_agent.mcp_server.server as server

server.SHUTDOWN_WAIT_S = 1.0  # the call below never ends


class App:
    SapModel = object()

    def ApplicationStart(self, Visible=False):
        return 0


class Helper:
    def CreateObject(self, path):  # the "program" is a sleeping Python
        Session.child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        time.sleep(0.5)
        return App()


class Session(Sap2000LiveSession):
    IMAGE_NAME = os.path.basename(sys.executable)
    child = None

    def _helper(self):
        return Helper()


live.program_pids = lambda image: {Session.child.pid} if Session.child is not None else set()


def long_call(project=None):  # starts an instance, as verify_with_csi does, and runs on
    Session(program_path=sys.executable).start()
    time.sleep(300)


runner.inspect_project = long_call
sys.exit(server.main(sys.argv[1:]))
"""


@WINDOWS
def test_closing_the_stdio_stream_kills_the_started_instance_and_nothing_else(tmp_path, children,
                                                                             no_client_job) -> None:
    engineer = children()  # stands for an instance the engineer runs
    errlog_path = tmp_path / "server_stderr.txt"
    params = StdioServerParameters(
        command=sys.executable, args=["-c", _SERVER_THAT_STARTS_AN_INSTANCE, "--toolset", "design", "--work-dir",
                                      str(tmp_path)], env=dict(os.environ))
    folder = tmp_path / "mcp_started_processes"

    async def go():
        with anyio.fail_after(WAIT), open(errlog_path, "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                async with anyio.create_task_group() as group:
                    group.start_soon(client.call_tool, "inspect_project", {})
                    while not list(folder.glob("server_*.json")):  # the instance runs and is recorded
                        await anyio.sleep(0.05)
                    group.cancel_scope.cancel()
            # leaving the client closes the server's stdin

    anyio.run(go)
    (record,) = folder.glob("server_*.json")
    (instance,) = json.loads(record.read_text(encoding="utf-8"))["processes"]
    try:
        _until(lambda: process_identity(instance["pid"]) is None, "the started instance to end")
    finally:
        if started.runs_as_recorded(instance["pid"], instance["image_name"], instance["start_time"]):
            csi_com.kill_process_tree(instance["pid"])  # the test's own child, if the server left it
    assert process_identity(engineer.pid) is not None  # the engineer's instance still runs
    stderr = errlog_path.read_text(encoding="utf-8")
    assert stderr.count(f"Shutdown: killed SAP2000 (process ID {instance['pid']})") == 1, stderr


# The listing at the next start -----------------------------------------------------------------------------------

def _entry(process: subprocess.Popen, start_time=None) -> dict:
    name, created = process_identity(process.pid)
    return {"pid": process.pid, "image_name": name, "start_time": created if start_time is None else start_time,
            "started_at": started.start_time_text(created), "program": "SAP2000"}


@WINDOWS
def test_the_next_start_lists_a_running_process_that_an_ended_server_recorded(tmp_path, children) -> None:
    left, reused, other = children(), children(), children()
    ended_server = children()
    dead = _entry(ended_server)
    ended_server.kill()
    ended_server.wait(30)
    folder = tmp_path / "mcp_started_processes"
    folder.mkdir()
    files = {
        "left": {"server": dead, "processes": [_entry(left), _entry(reused, start_time=1)]},
        "ended": {"server": dead, "processes": [{**dead, "program": "ETABS"}]},  # nothing of it runs
        "running": {"server": _entry(other), "processes": [_entry(left)]},   # a server that still runs
    }
    for name, record in files.items():
        (folder / f"server_{name}.json").write_text(json.dumps(record), encoding="utf-8")

    done = subprocess.run([sys.executable, "-m", "struct_agent.mcp_server", "--toolset", "design", "--work-dir",
                           str(tmp_path)], capture_output=True, text=True, timeout=120, env=dict(os.environ),
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 0 and done.stdout == "", done.stderr
    listed = [line for line in done.stderr.splitlines() if "was started by an earlier struct-agent-mcp server" in line]
    assert len(listed) == 1, done.stderr
    assert f"SAP2000 (process ID {left.pid}," in listed[0] and str(folder / "server_left.json") in listed[0]
    assert sorted(p.name for p in folder.iterdir()) == ["server_left.json", "server_running.json"]
    assert all(process_identity(p.pid) is not None for p in (left, reused, other))  # listed, never killed


_SERVER = {"pid": 11, "image_name": "python.exe", "start_time": 5, "started_at": None}
_PROCESS = {"pid": 22, "image_name": "SAP2000.exe", "start_time": 7, "started_at": None, "program": "SAP2000"}


def _without(entry: dict, key: str) -> dict:
    return {k: v for k, v in entry.items() if k != key}


@pytest.mark.parametrize("record", [
    {"server": _without(_SERVER, "pid"), "processes": [_PROCESS]},
    {"server": _without(_SERVER, "image_name"), "processes": [_PROCESS]},
    {"server": _SERVER, "processes": [_without(_PROCESS, "pid")]},
    {"server": _SERVER, "processes": [_without(_PROCESS, "start_time")]},
    {"server": _SERVER, "processes": [_without(_PROCESS, "program")]},
    {"server": _SERVER, "processes": [_without(_PROCESS, "started_at")]},
    {"server": _SERVER, "processes": [{**_PROCESS, "pid": "22"}]},
    {"server": _SERVER, "processes": {"pid": 22}},
    {"server": _SERVER, "processes": [22]},
], ids=["server-pid", "server-image", "process-pid", "process-start", "process-program", "process-started-at",
        "pid-text", "processes-object", "process-number"])
def test_a_record_file_that_lacks_a_field_is_logged_and_left_alone(tmp_path, monkeypatch, caplog, record) -> None:
    """M4 review: a record file whose JSON lacks a field, or gives it the wrong type, must not stop the server at
    start. It is logged and left as it is, as an unreadable file is. The server of the record has ended and its
    process still runs, so every field would be read."""
    monkeypatch.setattr(started, "runs_as_recorded", lambda pid, image_name, start_time: pid == _PROCESS["pid"])
    folder = tmp_path / started.RECORD_FOLDER
    folder.mkdir()
    path = folder / "server_11.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger=started.__name__):
        assert started.report_left_running(WorkFolder(tmp_path)) == []
    assert path.read_text(encoding="utf-8") == json.dumps(record)
    assert [r.getMessage() for r in caplog.records] == [
        f"The record file {path} could not be read ({caplog.records[0].args[1]}); it is left as it is."]


def test_a_complete_record_file_is_still_listed(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(started, "runs_as_recorded", lambda pid, image_name, start_time: pid == _PROCESS["pid"])
    folder = tmp_path / started.RECORD_FOLDER
    folder.mkdir()
    (folder / "server_11.json").write_text(json.dumps({"server": _SERVER, "processes": [_PROCESS]}), encoding="utf-8")
    assert started.report_left_running(WorkFolder(tmp_path)) == [
        {**_PROCESS, "record_file": str(folder / "server_11.json")}]
