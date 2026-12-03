"""
Live acceptance of load, case, and combination edits (MODEL_EDITS_PLAN.md E3) in SAP2000 27 and ETABS 23, and of the
section modifiers shown with a modifier edit (E2 fix). Run with ``pytest --csi``.

The two-story frame of ``test_frame_edits_live._build`` (kN, m) is built by raw API calls in ``tmp_path`` on an
instance the test starts. Before its analysis, the upper beam ``b`` gets two distributed loads of the dead pattern
(gravity 5 kN/m from 0 to 0.5 of the length, and 5 to 8 kN/m from 0.5 to 1), and in SAP2000 the section RC40 gets an
I33 modifier of 0.35. After the analysis the model is locked. The test plays the host and the engineer:

0. SAP2000: a proposed object I33 modifier of 0.35 shows the section's 0.35 and the effective 0.1225 (not applied).
1. Pattern SDL (Super Dead, no self weight, with its linear static case) on the locked model: the unlock row.
2. Dead loads of 0.5 kip/ft gravity on ``b`` and a second upper beam: replace the two old loads of ``b``.
3. SDL loads of 2.5 kN/m gravity on the four upper beams (ETABS story Story2; SAP2000 the upper level).
4. Case loads: SDL x 1 added to the dead case (SetLoads with the complete list).
5. Combination U1 = 1.2 dead; then U1 changed: dead 1.4, SDL 1.2 added.
6. Undos in stack order. Before the undo of U1, a combination U9 that names U1 refuses it; before the undo of SDL,
   a distributed SDL load on a column refuses it. Each refusal is removed by raw calls, and the undo then runs.

Expected values are read through the program's own Get calls; 0.5 kip/ft = 0.5 x 4.4482216152605 kN / 0.3048 m
= 7.29695146860318 kN/m.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from struct_agent import import_open_model
from struct_agent.llm import AgentRunner
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

from test_frame_edits_live import _all, _build, _confirm, _Idle
from test_results_read_live import _names

HALF_KIP_PER_FT = 0.5 * 4.4482216152605 / 0.3048
OLD_DEAD = [(10, 0.0, 0.5, 5.0, 5.0), (10, 0.5, 1.0, 5.0, 8.0)]  # (direction, rd1, rd2, val1, val2)


# ── program state through its own Get calls ──────────────────────────────────────────────────────────────────────

def _dist(m: Any, frame: str, pattern: str) -> List[tuple]:
    out = check(m.FrameObj.GetLoadDistributed(frame, 0, [], [], [], [], [], [], [], [], [], [], [], 0),
                f"GetLoadDistributed({frame})")
    n, _, pats, _, _, dirs, rd1, rd2, _, _, v1, v2 = out
    return [(dirs[i], rd1[i], rd2[i], v1[i], v2[i]) for i in range(n) if pats[i] == pattern]


def _case_loads(m: Any, case: str) -> List[tuple]:
    n, types, names, sfs = check(m.LoadCases.StaticLinear.GetLoads(case, 0, [], [], []), f"GetLoads({case})")
    return [(types[i], names[i], sfs[i]) for i in range(n)]


def _terms(m: Any, combo: str) -> List[tuple]:
    n, kinds, names, sfs = check(m.RespCombo.GetCaseList(combo, 0, [], [], []), f"GetCaseList({combo})")
    return [(kinds[i], names[i], sfs[i]) for i in range(n)]


def _prepare(m: Any, beam: str, dead: str, etabs: bool, path: Path) -> None:
    """Unlock the built model, add the old dead loads of ``beam`` (and in SAP2000 the section modifier), save, and run
    the analysis again, so that the model is locked."""
    check(m.SetModelIsLocked(False), "SetModelIsLocked(False)")
    for d, rd1, rd2, v1, v2 in OLD_DEAD:
        check(m.FrameObj.SetLoadDistributed(beam, dead, 1, d, rd1, rd2, v1, v2, "Global", True, False, 0),
              f"SetLoadDistributed({beam})")
    if not etabs:
        check(m.PropFrame.SetModifiers("RC40", [1.0] * 5 + [0.35, 1.0, 1.0]), "PropFrame.SetModifiers(RC40)")
    check(m.File.Save(str(path)), "File.Save")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")
    assert m.GetModelIsLocked()


def _section_modifier_shown(runner: AgentRunner, pid: int, column: str) -> None:
    proposed = runner.apply_tool_call("propose_frame_edit", {"selection": {"frames": [column]},
                                                             "modifiers": {"i33": 0.35}, "process_id": pid})
    assert proposed.ok, proposed.error
    cl = proposed.data["change_list"]
    assert cl.rows[0].new_value == "i33 0.35 (section RC40: i33 0.35; effective: i33 0.1225)"
    assert any("p. 7-18" in n and "0.1225 (effective)" in n for n in cl.notes)
    runner.reject_edit(cl.id)


def _edits(runner: AgentRunner, m: Any, pid: int, members: Dict[str, Dict[int, List[str]]], dead: str,
           upper: str) -> None:
    beams = members["beam"][2]
    cl = _confirm(runner, "propose_load_edit", {"add_pattern": {
        "name": "SDL", "pattern_type": "Super Dead", "self_weight_multiplier": 0.0, "add_load_case": True},
        "process_id": pid}, 1)
    assert cl.side_effects.unlock and cl.side_effects.results_deleted and not m.GetModelIsLocked()
    assert check(m.LoadPatterns.GetLoadType("SDL", 0), "GetLoadType") == 2
    assert _case_loads(m, "SDL") == [("Load", "SDL", 1.0)]
    _confirm(runner, "propose_load_edit", {"frame_loads": {
        "selection": {"frames": beams[:2]}, "pattern": dead, "direction": "gravity", "value": 0.5,
        "force_unit": "kip", "length_unit": "ft"}, "process_id": pid}, 2)
    for beam in beams[:2]:
        ((d, rd1, rd2, v1, v2),) = _dist(m, beam, dead)
        assert (d, rd1, rd2) == (10, 0.0, 1.0) and v1 == v2 == pytest.approx(HALF_KIP_PER_FT, rel=1e-12)
    _confirm(runner, "propose_load_edit", {"frame_loads": {
        "selection": {"story": upper, "members": ["beam"]}, "pattern": "SDL", "direction": "gravity",
        "value": 2.5}, "process_id": pid}, 4)
    assert all(_dist(m, b, "SDL") == [(10, 0.0, 1.0, 2.5, 2.5)] for b in beams)
    _confirm(runner, "propose_load_edit", {"case_loads": {
        "case": dead, "loads": [{"pattern": "SDL", "scale_factor": 1.0}]}, "process_id": pid}, 1)
    assert _case_loads(m, dead) == [("Load", dead, 1.0), ("Load", "SDL", 1.0)]
    _confirm(runner, "propose_combination_edit", {"combination": "U1", "combo_type": "Linear Additive", "terms": [
        {"kind": "case", "name": dead, "scale_factor": 1.2}], "process_id": pid}, 1)
    assert _terms(m, "U1") == [(0, dead, 1.2)]
    _confirm(runner, "propose_combination_edit", {"combination": "U1", "terms": [
        {"kind": "case", "name": dead, "scale_factor": 1.4}, {"kind": "case", "name": "SDL", "scale_factor": 1.2}],
        "process_id": pid}, 1)
    assert _terms(m, "U1") == [(0, dead, 1.4), (0, "SDL", 1.2)]


def _refused_undo(runner: AgentRunner, pid: int, user: str) -> None:
    refused = runner.apply_tool_call("propose_undo", {"process_id": pid})
    assert not refused.ok and refused.error.error_type == "edit_refused" and user in refused.error.message, refused


def _undos(runner: AgentRunner, m: Any, pid: int, members: Dict[str, Dict[int, List[str]]], dead: str, etabs: bool) -> None:
    beams, column = members["beam"][2], members["column"][1][0]
    _confirm(runner, "propose_undo", {"process_id": pid}, 1)
    assert _terms(m, "U1") == [(0, dead, 1.2)]
    check(m.RespCombo.Add("U9", 0), "RespCombo.Add(U9)")
    check(m.RespCombo.SetCaseList("U9", 1, "U1", 1.0), "SetCaseList(U9, U1)")
    _refused_undo(runner, pid, "combination 'U9'")
    check(m.RespCombo.Delete("U9"), "RespCombo.Delete(U9)")
    _confirm(runner, "propose_undo", {"process_id": pid}, 1)
    assert "U1" not in _names(m.RespCombo.GetNameList(0, []))
    _confirm(runner, "propose_undo", {"process_id": pid}, 1)
    assert _case_loads(m, dead) == [("Load", dead, 1.0)]
    _confirm(runner, "propose_undo", {"process_id": pid}, 4)
    assert all(_dist(m, b, "SDL") == [] for b in beams)
    _confirm(runner, "propose_undo", {"process_id": pid}, 2)
    assert _dist(m, beams[0], dead) == OLD_DEAD and _dist(m, beams[1], dead) == []
    check(m.FrameObj.SetLoadDistributed(column, "SDL", 1, 4, 0.0, 1.0, 1.0, 1.0, "Global", True, True, 0),
          f"SetLoadDistributed({column}, SDL)")
    dist_table = "Frame Loads Assignments - Distributed" if etabs else "Frame Loads - Distributed"
    _refused_undo(runner, pid, dist_table)
    check(m.FrameObj.DeleteLoadDistributed(column, "SDL", 0), f"DeleteLoadDistributed({column}, SDL)")
    if etabs:
        joint = _names(check(m.PointObj.GetNameList(0, []), "PointObj.GetNameList"))[0]
        check(m.PointObj.SetLoadDispl(joint, "SDL", [0.0, 0.0, -0.01, 0.0, 0.0, 0.0], True, "Global", 0),
              f"SetLoadDispl({joint}, SDL)")
        _refused_undo(runner, pid, "Joint Loads Assignments - Ground Displacement")
        check(m.PointObj.DeleteLoadDispl(joint, "SDL", 0), f"DeleteLoadDispl({joint}, SDL)")
    else:
        check(m.FrameObj.SetLoadGravity(column, "SDL", 0.0, 0.0, -1.0, True, "Global", 0),
              f"SetLoadGravity({column}, SDL)")
        _refused_undo(runner, pid, "Frame Loads - Gravity")
        check(m.FrameObj.DeleteLoadGravity(column, "SDL", 0), f"DeleteLoadGravity({column}, SDL)")
        area_name = check(m.AreaObj.AddByCoord(4, [0.0, 1.0, 1.0, 0.0], [0.0, 0.0, 1.0, 1.0],
                                               [3.5, 3.5, 3.5, 3.5], "", "Default", "A1", "Global"),
                          "AreaObj.AddByCoord")[3]
        check(m.AreaObj.SetLoadUniformToFrame(area_name, "SDL", 2.0, 10, 2, True, "Global", 0),
              f"SetLoadUniformToFrame({area_name}, SDL)")
        _refused_undo(runner, pid, "Area Loads - Uniform To Frame")
        check(m.AreaObj.DeleteLoadUniformToFrame(area_name, "SDL", 0), f"DeleteLoadUniformToFrame({area_name}, SDL)")
    _confirm(runner, "propose_undo", {"process_id": pid}, 1)
    assert "SDL" not in _names(m.LoadPatterns.GetNameList(0, []))
    assert "SDL" not in _names(m.LoadCases.GetNameList(0, []))
    refused = runner.apply_tool_call("propose_undo", {"process_id": pid})
    assert not refused.ok and "no applied edit to undo" in refused.error.message


def _live(session_cls: type, program: str, etabs: bool, tmp_path: Path) -> None:
    before = program_pids(session_cls.IMAGE_NAME)
    model_dir = tmp_path / f"{program}_load_edits"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = session_cls(model_dir=model_dir)
    sess.start(visible=False)
    try:
        m, pid = sess._model, sess._pid
        path = model_dir / ("e3.EDB" if etabs else "e3.sdb")
        members = _build(m, path, etabs)
        dead = "Dead" if etabs else "DEAD"
        _prepare(m, members["beam"][2][0], dead, etabs, path)
        assert _dist(m, members["beam"][2][0], dead) == OLD_DEAD
        read = import_open_model(program, process_id=pid)
        assert read.ok, read.error.message
        runner = AgentRunner(provider=_Idle())
        runner.project = read.data["project"]
        if etabs:
            upper = "Story2"
        else:  # the levels the reader names from the Z grid lines of the template
            levels = {round(s.elevation / 3.5): s.name for s in runner.project.model.stories}
            upper = levels[2]
            _section_modifier_shown(runner, pid, members["column"][1][0])
        _edits(runner, m, pid, members, dead, upper)
        _undos(runner, m, pid, members, dead, etabs)
        assert len(_all(members)) == 16
    finally:
        sess.close()
        for leftover in program_pids(session_cls.IMAGE_NAME) - before:
            kill_process_tree(leftover)


@pytest.mark.live
def test_sap2000_live_load_edits_and_undo(tmp_path: Path) -> None:
    _live(Sap2000LiveSession, "sap2000", False, tmp_path)


@pytest.mark.live
def test_etabs_live_load_edits_and_undo(tmp_path: Path) -> None:
    _live(EtabsLiveSession, "etabs", True, tmp_path)
