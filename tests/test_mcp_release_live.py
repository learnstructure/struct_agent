"""
Live test L4 (``MCP_PLAN.md`` §5, milestone M5a): L1 and L2 repeated with the release's ``python.exe``, run only with
``pytest --csi --release <folder>``. comtypes generates its COM wrappers at run time, and must be able to do so from
the release folder.

- L1: each test starts its own SAP2000 27 or ETABS 23 instance and builds, saves, and analyses the frame of L1
  (``test_results_read_live.build_and_run``). The release's ``python.exe`` serves the ``assistant`` toolset over stdio,
  with the SDK's client, in an environment without conda (as T16), and runs ``list_programs``, ``import_open_model``,
  ``check_model``, ``import_open_results``, ``check_results``, ``select_objects``, and ``import_open_model`` again.
  As in L1, ``struct_link.backends.csi.instances.program_pids`` returns only the test's process ID, so the server never
  attaches to an engineer's instance: the server runs through a short ``-c`` wrapper that sets it and calls
  ``server.main``. Checked unchanged: the model files, the lock and the case status, and the model read back.
- L2: the release's ``design`` server runs ``verify_with_csi`` on SAP2000. The instance it starts is recorded and
  closed by the tool; none is left, and the engineer's instances still run.
- The wrappers: after each test, the program's type library module (``SAP2000v1``, ``ETABSv1``) is in the release's
  ``Lib/site-packages/comtypes/gen``, and comtypes' fallback folder under ``%APPDATA%`` gained nothing.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

pytest.importorskip("mcp", reason="the SDK's client needs the optional extra struct_agent[mcp]")

import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from struct_link.backends.csi.com import check, kill_process_tree, program_pids  # noqa: E402
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession  # noqa: E402
from struct_link.backends.csi.instances import com_apartment  # noqa: E402
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession  # noqa: E402
from struct_link.compare import sap2000_availability  # noqa: E402

from struct_agent.mcp_server.started import runs_as_recorded  # noqa: E402

from test_mcp_assistant_live import _files, _pumping, _state  # noqa: E402
from test_mcp_server import FRAME  # noqa: E402
from test_release_t16 import _environment  # noqa: E402
from test_results_read_live import build_and_run  # noqa: E402

pytestmark = [pytest.mark.live, pytest.mark.release]
IMAGES = ("SAP2000.exe", "ETABS.exe")
WAIT = 900.0
# The release's server with the instance count limited to the test's process (as L1's monkeypatch)
_ASSISTANT = """
import os, sys
import struct_link.backends.csi.instances as instances
pid, image = int(os.environ["L4_PID"]), os.environ["L4_IMAGE"]
instances.program_pids = lambda name: {pid} if name == image else set()
import struct_agent.mcp_server.server as server
sys.exit(server.main(sys.argv[1:]))
"""


@pytest.fixture
def engineers_instances():
    """The SAP2000 and ETABS processes that run before the test (the engineer's); checked to run after it."""
    before = {image: program_pids(image) for image in IMAGES}
    print(f"before: {before}")
    yield before
    after = {image: program_pids(image) for image in IMAGES}
    print(f"after: {after}")
    for image in IMAGES:
        assert before[image] <= after[image], f"an instance of the engineer's {image} no longer runs"


def _wrappers(release: Path) -> Dict[str, Any]:
    """The modules in the release's comtypes.gen, and those in comtypes' fallback folder (%APPDATA%)."""
    fallback = Path(os.environ["APPDATA"]) / "Python" / "Python311" / "comtypes_cache"
    listing = lambda folder: ({p.name: p.stat().st_mtime_ns for p in folder.glob("*.py")} if folder.is_dir()
                              else {})
    return {"release": listing(release / "Lib" / "site-packages" / "comtypes" / "gen"), "appdata": listing(fallback)}


def _check_wrappers(release: Path, before: Dict[str, Any], module: str) -> None:
    after = _wrappers(release)
    print(f"comtypes.gen of the release: {len(before['release'])} modules before, {len(after['release'])} after; "
          f"new: {sorted(set(after['release']) - set(before['release']))}")
    assert f"{module}.py" in after["release"]
    assert after["appdata"] == before["appdata"]


def _serve(params: StdioServerParameters, errlog_path: Path, body) -> Any:
    async def go():
        with anyio.fail_after(WAIT), open(errlog_path, "w", encoding="utf-8") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                return await body(client)
    return anyio.run(go)


# L1 with the release ---------------------------------------------------------------------------------------------

def _l1_calls(key: str, frame: str):
    async def body(client) -> Dict[str, Any]:
        results = {name: await client.call_tool(name, {} if name in ("list_programs", "check_model",
                                                                     "check_results") else {"program": key})
                   for name in ("list_programs", "import_open_model", "check_model", "import_open_results",
                                "check_results")}
        results["select_objects"] = await client.call_tool("select_objects",
                                                           {"objects": [{"kind": "frame", "id": frame}]})
        results["read_back"] = await client.call_tool("import_open_model", {"program": key})
        return results
    return body


def _l4_l1(session_cls: type, key: str, release: Path, tmp_path: Path, engineers: Dict[str, set]) -> None:
    image = session_cls.IMAGE_NAME
    model_dir = tmp_path / key
    model_dir.mkdir()
    wrappers = _wrappers(release)
    session = session_cls(model_dir=model_dir)
    session.start(visible=False)
    pid: Optional[int] = None
    try:
        started = program_pids(image) - engineers[image]
        assert len(started) == 1, f"another {image} started with the test's ({started}); none is killed"
        (pid,) = started
        m = session.sap_model
        path = model_dir / ("l1.EDB" if key == "etabs" else "l1.sdb")
        build_and_run(m, path, key == "etabs")
        files, state = _files(model_dir), _state(m)
        frame = str(check(m.FrameObj.GetNameList(0, []), "FrameObj.GetNameList")[1][0])
        params = StdioServerParameters(
            command=str(release / "python.exe"), args=["-c", _ASSISTANT, "--toolset", "assistant", "--work-dir",
                                                       str(tmp_path)],
            env={**_environment(), "L4_PID": str(pid), "L4_IMAGE": image}, cwd=str(tmp_path))
        results = _pumping(lambda: _serve(params, tmp_path / "stderr.txt", _l1_calls(key, frame)))
        errors = {name: r.structured_content["error"] for name, r in results.items() if r.is_error}
        assert errors == {}, errors
        listed = results["list_programs"].structured_content["data"]["instances"]
        assert [(i["key"], i["process_id"], i["problem"], Path(i["model_file"]).name) for i in listed] == [
            (key, pid, None, path.name)]
        assert results["import_open_results"].structured_content["data"]["results"]["model_locked"] is True
        assert results["select_objects"].structured_content["data"]["process_id"] == pid
        n, types, _ = check(m.SelectObj.GetSelected(0, [], []), "SelectObj.GetSelected")
        assert (int(n), list(types)) == (1, [2])  # the one frame, in the program
        assert _files(model_dir) == files
        assert _state(m) == state
        assert (results["read_back"].structured_content["data"]
                == results["import_open_model"].structured_content["data"])
        print(f"L4/L1 {key}: process {pid}; frame {frame} selected; files, lock, and {len(state[1])} case statuses "
              f"unchanged")
    finally:
        session.close()  # exits the program this session started
        if pid is not None and pid in program_pids(image):  # only the instance this test started
            kill_process_tree(pid)
    assert pid not in program_pids(image)
    _check_wrappers(release, wrappers, session_cls.TYPE_LIBRARY)


# The test's own COM apartment: comtypes initializes COM only on the thread that first imports it, which may be the
# worker thread of an earlier test's in-process server (T16 in the same run)

def test_l4_l1_the_release_reads_sap2000(release_folder, tmp_path, engineers_instances) -> None:
    with com_apartment():
        _l4_l1(Sap2000LiveSession, "sap2000", release_folder, tmp_path, engineers_instances)


def test_l4_l1_the_release_reads_etabs(release_folder, tmp_path, engineers_instances) -> None:
    with com_apartment():
        _l4_l1(EtabsLiveSession, "etabs", release_folder, tmp_path, engineers_instances)


# L2 with the release ---------------------------------------------------------------------------------------------

def test_l4_l2_verify_with_csi_through_the_release_leaves_no_started_instance(release_folder, tmp_path,
                                                                              engineers_instances) -> None:
    available, reason = sap2000_availability()
    if not available:
        pytest.skip(f"SAP2000 is not available: {reason}")
    wrappers = _wrappers(release_folder)
    records, progress = tmp_path / "mcp_started_processes", []
    seen: Dict[int, dict] = {}  # each instance the server recorded while it ran

    async def body(client):
        async def on_progress(value, total, message):
            progress.append(message)

        for name, arguments in (("create_frame_model", FRAME), ("apply_self_weight", {})):
            assert (await client.call_tool(name, arguments)).is_error is False, name
        result = {}

        async def verify():
            result["reply"] = await client.call_tool("verify_with_csi", {"program": "sap2000"},
                                                     progress_callback=on_progress)

        async with anyio.create_task_group() as group:
            group.start_soon(verify)
            while "reply" not in result:
                for record in records.glob("server_*.json") if records.is_dir() else ():
                    try:
                        for p in json.loads(record.read_text(encoding="utf-8"))["processes"]:
                            seen[p["pid"]] = p
                    except (OSError, ValueError):  # the server is replacing the file
                        pass
                await anyio.sleep(0.2)
        return result["reply"]

    params = StdioServerParameters(command=str(release_folder / "python.exe"),
                                   args=["-m", "struct_agent.mcp_server", "--toolset", "design", "--work-dir",
                                         str(tmp_path)], env=_environment(), cwd=str(tmp_path))
    started = time.perf_counter()
    try:
        reply = _serve(params, tmp_path / "stderr.txt", body)
    finally:
        left = [p for p in seen.values() if runs_as_recorded(p["pid"], p["image_name"], p["start_time"])]
        for p in left:
            kill_process_tree(p["pid"])  # only an instance the release's server started
    assert left == [], f"the server left {left} running (killed by the test)"
    assert reply.is_error is False, reply.structured_content["error"]
    data = reply.structured_content["data"]
    assert data["program"] == "SAP2000" and data["overall_status"] == "agree", data
    assert len(seen) == 1 and list(records.iterdir()) == [], seen  # recorded while it ran; the file deleted after
    assert progress and all(re.fullmatch(r"verify_with_csi: running, \d+ s", m) for m in progress), progress
    (instance,) = seen.values()
    print(f"L4/L2: started SAP2000 {instance['pid']}, closed by the tool; {len(progress)} progress notifications in "
          f"{time.perf_counter() - started:.0f} s; overall_status {data['overall_status']}")
    _check_wrappers(release_folder, wrappers, Sap2000LiveSession.TYPE_LIBRARY)
