"""
Live test L1 of the MCP server's assistant toolset (``MCP_PLAN.md`` §5, milestone M3), run only with ``pytest --csi``.

Each test starts its own SAP2000 27 or ETABS 23 instance, which builds, saves in the test's temporary folder, and
analyses the two-story frame of the results-read tests (``test_results_read_live.build_and_run``, raw API calls). The
model in the program is locked with results. Through the server, over the SDK's in-memory client, it then runs
``list_programs``, ``import_open_model`` (without ``process_id``: the server fills in the one running instance),
``check_model``, ``import_open_results``, ``check_results``, and ``select_objects`` (without ``process_id``: the bound
one), and reads the model again. Checked unchanged: the model files (bytes and modification time), the lock, the
analysis case status, and the model read back.

``program_pids`` of ``struct_link.backends.csi.instances``, which ``list_instances`` and the server's count use, is
monkeypatched to return only the test's process ID, so the server never attaches to an engineer's instance. The
real enumeration is covered by ``struct_link``'s ``test_instances``. The test closes its program, kills its process
tree only if it is still running, and checks that every instance that ran before the test still runs (rule 11).

The test's thread holds its own API object of the program in its single-threaded COM apartment while the server's
worker thread attaches in another. The attach waits on a call into the test's apartment, so the test runs the client
on a second thread and dispatches window messages meanwhile (``_pumping``), as the ``struct_gui`` live test does
through the Qt event loop. Without it the first attach waits forever. The server's own main thread makes no COM call.
Each test opens that apartment itself (``com_apartment``, M5b), so that it passes after T16 in the same run.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import hashlib
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional extra struct_agent[mcp]")

import struct_link.backends.csi.instances as csi_instances  # noqa: E402
from struct_link.backends.csi.com import check, kill_process_tree, program_pids  # noqa: E402
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession  # noqa: E402
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession  # noqa: E402

from struct_agent.mcp_server.server import ToolHost  # noqa: E402

from test_mcp_server import run_client  # noqa: E402
from test_results_read_live import build_and_run  # noqa: E402

pytestmark = pytest.mark.live
CALLS = ("list_programs", "import_open_model", "check_model", "import_open_results", "check_results")


def _files(folder: Path) -> Dict[str, Tuple[int, int, str]]:
    """Each model file of the folder (the model and its text file): size, modification time, and SHA-256."""
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(folder.iterdir()) if p.suffix.lower() in (".sdb", ".edb", ".$2k", ".$et")}


def _state(m: Any) -> Tuple[bool, Any]:
    """The lock and the status of every analysis case, from the test's own API object."""
    status = check(m.Analyze.GetCaseStatus(0, [], []), "Analyze.GetCaseStatus")
    return bool(m.GetModelIsLocked()), sorted(zip((str(n) for n in status[1]), (int(s) for s in status[2])))


def _pumping(fn: Callable[[], Any]) -> Any:
    """Run ``fn`` on a second thread while this thread dispatches its window messages, so that COM calls into this
    thread's apartment are answered; returns its result or raises its exception."""
    outcome: Dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["value"] = fn()
        except BaseException as exc:  # re-raised on the test's thread below
            outcome["error"] = exc

    thread = threading.Thread(target=run, name="l1-client")
    thread.start()
    user32, msg = ctypes.windll.user32, ctypes.wintypes.MSG()
    while thread.is_alive():
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # 1 = PM_REMOVE
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        thread.join(0.05)
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def _through_the_server(host: ToolHost, key: str) -> Dict[str, Any]:
    async def body(client):
        results = {name: await client.call_tool(name, {} if name in ("list_programs", "check_model",
                                                                     "check_results") else {"program": key})
                   for name in CALLS}
        first_read = host.runner.project.model.model_dump(mode="json")
        frame = host.runner.project.model.elements[0].id
        results["select_objects"] = await client.call_tool("select_objects",
                                                           {"objects": [{"kind": "frame", "id": frame}]})
        results["read_back"] = await client.call_tool("import_open_model", {"program": key})
        return results, first_read, host.runner.project.model.model_dump(mode="json")

    return run_client(host, body)


def _l1(session_cls: type, key: str, tmp_path: Path, monkeypatch: Any) -> None:
    image = session_cls.IMAGE_NAME
    before = program_pids(image)  # the engineer's instances: never attached to, closed, or killed
    model_dir = tmp_path / key
    model_dir.mkdir()
    session = session_cls(model_dir=model_dir)
    session.start(visible=False)
    pid = None
    try:
        started = program_pids(image) - before
        assert len(started) == 1, f"another {image} started with the test's ({started}); none is killed"
        (pid,) = started
        m = session.sap_model
        path = model_dir / ("l1.EDB" if key == "etabs" else "l1.sdb")
        build_and_run(m, path, key == "etabs")
        files, state = _files(model_dir), _state(m)
        assert state[0] is True and files, (state, files)  # locked with results, saved
        monkeypatch.setattr(csi_instances, "program_pids", lambda name: {pid} if name == image else set())
        host = ToolHost("assistant", tmp_path)
        try:
            results, first_read, read_back = _pumping(lambda: _through_the_server(host, key))
            bound = host.binding.bound
        finally:
            host.close()
        errors = {name: r.structured_content["error"] for name, r in results.items() if r.is_error}
        assert errors == {}, errors
        listed = results["list_programs"].structured_content["data"]["instances"]
        assert [(i["key"], i["process_id"], i["problem"], Path(i["model_file"]).name) for i in listed] == [
            (key, pid, None, path.name)]
        assert bound == (key, pid)
        assert results["import_open_results"].structured_content["data"]["results"]["model_locked"] is True
        assert results["select_objects"].structured_content["data"]["process_id"] == pid
        n, types, _ = check(m.SelectObj.GetSelected(0, [], []), "SelectObj.GetSelected")
        assert (int(n), list(types)) == (1, [2])  # the one frame, in the program
        # Unchanged: the files, the lock and the case status, and the model read back
        assert _files(model_dir) == files
        assert _state(m) == state
        assert read_back == first_read
        print(f"L1 {key}: process {pid}; files {files}; lock and {len(state[1])} case statuses unchanged")
    finally:
        session.close()  # exits the program this session started
        if pid is not None and pid in program_pids(image):  # only the instance this test started
            kill_process_tree(pid)
    assert pid not in program_pids(image)
    assert before <= program_pids(image)  # the engineer's instances still run


# The test's own COM apartment (as L4's tests): comtypes initializes COM only on the thread that first imports it, which
# may be the worker thread of an earlier test's in-process server (T16 in the same run)

def test_l1_assistant_toolset_on_sap2000(tmp_path: Path, monkeypatch: Any) -> None:
    with csi_instances.com_apartment():
        _l1(Sap2000LiveSession, "sap2000", tmp_path, monkeypatch)


def test_l1_assistant_toolset_on_etabs(tmp_path: Path, monkeypatch: Any) -> None:
    with csi_instances.com_apartment():
        _l1(EtabsLiveSession, "etabs", tmp_path, monkeypatch)
