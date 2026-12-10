"""
Live tests L2 and L3 of the MCP server (``MCP_PLAN.md`` §5, milestone M4), run only with ``pytest --csi``.

Both build a one-bay, one-story 2D frame with ``create_frame_model`` and its self-weight (``apply_self_weight``) on a
``design`` server whose work folder is the test's temporary folder, then call ``verify_with_csi`` on SAP2000, which
starts its own hidden SAP2000 instance.

- L2, in process (the SDK's in-memory client): the call reports progress and succeeds, the instance it started was
  recorded and then closed by the tool, the record is empty, and the record file is gone.
- L3, the server as a subprocess over stdio (the SDK's stdio client): the test closes the stream while
  ``verify_with_csi`` runs. The server kills the started instance, and nothing else. The SDK's client puts the
  server in a Job Object that would kill the instance too (``test_mcp_started.no_client_job``); the test removes it,
  so that only the server's shutdown can end the instance.

Rule 11: the SAP2000 and ETABS processes that run before a test are the engineer's. They are never attached to,
closed, or killed, and each test checks that they still run. A test kills only the instance that the server
recorded as started, and only if it still runs as recorded (same image name and creation time).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from struct_link.backends.csi.com import kill_process_tree, program_pids  # noqa: E402
from struct_link.backends.csi.live_session import (  # noqa: E402
    RECORDED,
    REMOVED,
    started_processes,
    watch_started_processes,
)
from struct_link.compare import sap2000_availability  # noqa: E402

from struct_agent.mcp_server.server import ToolHost  # noqa: E402
from struct_agent.mcp_server.started import runs_as_recorded  # noqa: E402

from test_mcp_server import FRAME, run_client  # noqa: E402
from test_mcp_started import no_client_job  # noqa: E402,F401

pytestmark = pytest.mark.live
IMAGES = ("SAP2000.exe", "ETABS.exe")
MODEL = (("create_frame_model", FRAME), ("apply_self_weight", {}))
VERIFY = ("verify_with_csi", {"program": "sap2000"})
WAIT = 600.0


@pytest.fixture
def engineers_instances():
    """The SAP2000 and ETABS processes that run before the test (the engineer's); checked to run after it."""
    available, reason = sap2000_availability()
    if not available:
        pytest.skip(f"SAP2000 is not available: {reason}")
    before = {image: program_pids(image) for image in IMAGES}
    print(f"before: {before}")
    yield before
    after = {image: program_pids(image) for image in IMAGES}
    print(f"after: {after}")
    for image in IMAGES:
        assert before[image] <= after[image], f"an instance of the engineer's {image} no longer runs"


def _kill_if_left(process: dict) -> bool:
    """Kill the recorded instance if it still runs as recorded (rule 11: only the test's own); returns whether."""
    if runs_as_recorded(process["pid"], process["image_name"], process["start_time"]):
        kill_process_tree(process["pid"])
        return True
    return False


def test_l2_verify_with_csi_through_the_server_leaves_no_started_instance(tmp_path, engineers_instances) -> None:
    changes, progress = [], []
    unwatch = watch_started_processes(lambda kind, program, process: changes.append((kind, process)))
    host = ToolHost("design", tmp_path)

    async def on_progress(value, total, message):
        progress.append(message)

    async def body(client):
        for name, arguments in MODEL:
            assert (await client.call_tool(name, arguments)).is_error is False, name
        return await client.call_tool(*VERIFY, progress_callback=on_progress)

    started = time.perf_counter()
    try:
        result = run_client(host, body)
    finally:
        host.close()
        unwatch()
        left = [p for kind, p in changes if kind == RECORDED and _kill_if_left(asdict(p))]
    elapsed = time.perf_counter() - started
    assert left == [], f"the server left {left} running (killed by the test)"
    assert result.is_error is False, result.structured_content["error"]
    data = result.structured_content["data"]
    assert data["program"] == "SAP2000" and data["overall_status"] == "agree", data
    (recorded,) = [p for kind, p in changes if kind == RECORDED]
    assert changes == [(RECORDED, recorded), (REMOVED, recorded)]
    assert started_processes() == () and list((tmp_path / "mcp_started_processes").iterdir()) == []  # file deleted
    assert recorded.pid not in program_pids("SAP2000.exe")
    assert progress and all(re.fullmatch(r"verify_with_csi: running, \d+ s", m) for m in progress), progress
    print(f"L2: started SAP2000 {recorded.pid}, closed by the tool; {len(progress)} progress notifications in "
          f"{elapsed:.0f} s; overall_status {data['overall_status']}")


def test_l3_closing_the_stream_during_verify_with_csi_kills_the_started_instance(
        tmp_path, engineers_instances, no_client_job) -> None:
    errlog_path = tmp_path / "server_stderr.txt"
    folder = tmp_path / "mcp_started_processes"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "struct_agent.mcp_server", "--toolset", "design", "--work-dir", str(tmp_path)],
        env=dict(os.environ))
    record = {}

    async def go():
        with anyio.fail_after(WAIT), open(errlog_path, "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                for name, arguments in MODEL:
                    assert (await client.call_tool(name, arguments)).is_error is False, name
                async with anyio.create_task_group() as group:
                    group.start_soon(client.call_tool, *VERIFY)
                    while not record:  # SAP2000 runs, and the server recorded it
                        for path in folder.glob("server_*.json"):
                            record.update(json.loads(path.read_text(encoding="utf-8")), file=path)
                        await anyio.sleep(0.1)
                    await anyio.sleep(2.0)  # the call goes on inside SAP2000
                    group.cancel_scope.cancel()
            # leaving the client closes the server's stdin

    instance = None
    try:
        anyio.run(go)
        (instance,) = record["processes"]
        deadline = time.monotonic() + 60
        while instance["pid"] in program_pids("SAP2000.exe") and time.monotonic() < deadline:
            time.sleep(0.2)
        ended = instance["pid"] not in program_pids("SAP2000.exe")
    finally:
        killed_by_test = instance is not None and _kill_if_left(instance)
    stderr = errlog_path.read_text(encoding="utf-8")
    assert ended and not killed_by_test, stderr
    assert f"Shutdown: killed SAP2000 (process ID {instance['pid']})" in stderr, stderr
    left = program_pids("SAP2000.exe") - engineers_instances["SAP2000.exe"]
    assert left == set(), f"SAP2000 processes {left} appeared during the test and still run (not killed)"
    print(f"L3: server {record['server']['pid']} started SAP2000 {instance['pid']} (started "
          f"{instance['started_at']}); record file {Path(record['file']).name}; killed at shutdown")
