"""
Live ETABS 23 test (``pytest --csi``, ``ROADMAP.md`` §1c): ``import_open_model`` and ``import_open_results`` read an
attached ETABS model from the .$et of its last save and leave the program's model unchanged (Rule 3 of
``MODEL_CHECK_PLAN.md`` §2): the file name ETABS reports and the lock state stay as they were, and the engineer's
next save needs no dialog. ``File.Save()`` runs under a watchdog that kills only the ETABS this test started.
"""

from __future__ import annotations

from pathlib import Path
from typing import Tuple

from struct_agent import import_open_model, import_open_results
from struct_link.backends.csi.com import call_with_process_timeout, check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession

from test_results_read_live import build_and_run


def _state(m) -> Tuple[str, bool]:
    return str(m.GetModelFilename(True)), bool(m.GetModelIsLocked())


def _imports_leave_the_model_unchanged(sess: EtabsLiveSession, edb: Path, locked: bool) -> None:
    m, pid = sess._model, sess._pid
    before = _state(m)
    assert before[1] is locked
    imp = import_open_model("etabs", process_id=pid)
    assert imp.ok, imp.error
    assert imp.data["read_report"].source_file == str(edb.with_suffix(".$et"))
    assert imp.data["saved_state"].startswith("Read from the model as last saved at ")
    assert _state(m) == before
    res = import_open_results("etabs", process_id=pid)
    assert res.ok, res.error
    assert res.data["saved_state"] == res.data["read_report"].saved_state_note() is not None
    assert res.data["results"]["model_locked"] is locked
    assert _state(m) == before
    ret = call_with_process_timeout(lambda: m.File.Save(), pid=pid, timeout=60.0,
                                    description="File.Save() after import_open_model and import_open_results")
    assert ret == 0
    assert m.GetModelIsLocked() is locked


def test_etabs_live_import_tools_leave_the_model_unchanged(tmp_path: Path) -> None:
    before = program_pids(EtabsLiveSession.IMAGE_NAME)
    sess = EtabsLiveSession(model_dir=tmp_path)
    sess.start(visible=False)
    try:
        edb = tmp_path / "r1.EDB"
        build_and_run(sess._model, edb, etabs=True)  # saved and analysed: locked
        _imports_leave_the_model_unchanged(sess, edb, locked=True)
        check(sess._model.SetModelIsLocked(False), "SetModelIsLocked(False)")  # the engineer unlocks and saves
        check(sess._model.File.Save(), "File.Save")
        _imports_leave_the_model_unchanged(sess, edb, locked=False)
    finally:
        sess.close()
        for pid in program_pids(EtabsLiveSession.IMAGE_NAME) - before:
            kill_process_tree(pid)
