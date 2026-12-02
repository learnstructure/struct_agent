"""
Live acceptance of frame edits (MODEL_EDITS_PLAN.md E2) in SAP2000 27 and ETABS 23. Run with ``pytest --csi``.

A two-story frame of one bay (5 m x 4 m, stories of 3.5 m; kN, m) is built by raw API calls in ``tmp_path`` on an
instance the test starts, saved, and analysed, so the model is locked. ETABS: the stories Story1 and Story2 and the
frames of ``test_results_read_live._frame`` (unique names C1_1 ... B2_4). SAP2000 has no stories, so its model comes
from the template ``File.New3DFrame`` (open frame), whose Z grid lines the reader names as levels; the test finds
the columns and beams of each level from the end coordinates the program reports. Group G1 holds two columns of the
upper story. The test plays the host and the engineer:

1. Section RC50 for group G1 on the locked model: the change list has the unlock row; the sections read back.
2. Modifiers I22 = I33 = 0.7 for the columns of the lower story (ETABS story Story1; SAP2000 the level at 3.5 m).
3. Mass modifier 0.5 for all 16 frames in one change list.
4. End releases R3 at both ends of the upper beams, with a spring of 1000 kip·in/rad at the I end.
5. Four undos (a stack) restore every section, modifier, and release.

Expected values are read through the program's own Get calls in the test, and the spring is the hand conversion
1000 kip·in = 1000 x 4.4482216152605 kN x 0.0254 m = 112.98482902761670 kN·m.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from struct_agent import import_open_model
from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

from test_results_read_live import H, _frame, _materials_and_section, _names

SPRING_KNM = 1000.0 * 4.4482216152605 * 0.0254
ONES = [1.0] * 8


class _Idle(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="idle")

    def generate(self, messages, tools=None, temperature=0.0, **kwargs) -> LLMResponse:
        return LLMResponse(content="")

    def generate_stream(self, messages, tools=None, temperature=0.0):
        yield self.generate(messages)


# ── model ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _sap2000_members(m: Any) -> Dict[str, Dict[int, List[str]]]:
    """Columns and beams of each level (1 at 3.5 m, 2 at 7 m) from the end coordinates SAP2000 reports."""
    members: Dict[str, Dict[int, List[str]]] = {"column": {1: [], 2: []}, "beam": {1: [], 2: []}}
    for name in _names(check(m.FrameObj.GetNameList(0, []), "FrameObj.GetNameList")):
        p1, p2 = check(m.FrameObj.GetPoints(name, "", ""), f"GetPoints({name})")
        (x1, y1, z1), (x2, y2, z2) = (check(m.PointObj.GetCoordCartesian(p, 0.0, 0.0, 0.0, "Global"), p)
                                      for p in (p1, p2))
        level = round(max(z1, z2) / H)
        members["column" if (x1, y1) == (x2, y2) else "beam"][level].append(name)
    return members


def _build(m: Any, path: Path, etabs: bool) -> Dict[str, Dict[int, List[str]]]:
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    if etabs:
        check(m.File.NewBlank(), "File.NewBlank")
        check(m.Story.SetStories_2(0.0, 2, ["Story1", "Story2"], [H, H], [True, False], ["None", "Story1"],
                                   [False, False], [0.0, 0.0], [0, 0]), "Story.SetStories_2")
        _materials_and_section(m, etabs)
        _frame(m, etabs)
        members = {"column": {s: [f"C{s}_{c}" for c in range(1, 5)] for s in (1, 2)},
                   "beam": {s: [f"B{s}_{b}" for b in range(1, 5)] for s in (1, 2)}}
    else:
        check(m.File.New3DFrame(0, 2, H, 1, 5.0, 1, 4.0, True, "Default", "Default", "Default", 4, 4),
              "File.New3DFrame(open frame)")
        _materials_and_section(m, etabs)
        members = _sap2000_members(m)
        for name in _all(members):
            check(m.FrameObj.SetSection(name, "RC40", 0), f"SetSection({name}, RC40)")
    assert all(len(v) == 4 for kind in members.values() for v in kind.values()), members
    check(m.PropFrame.SetRectangle("RC50", "C30", 0.50, 0.50), "SetRectangle(RC50)")
    check(m.GroupDef.SetGroup("G1"), "GroupDef.SetGroup(G1)")
    for name in members["column"][2][:2]:
        check(m.FrameObj.SetGroupAssign(name, "G1", False, 0), f"SetGroupAssign({name}, G1)")
    check(m.File.Save(str(path)), "File.Save")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")
    assert m.GetModelIsLocked()
    return members


def _all(members: Dict[str, Dict[int, List[str]]]) -> List[str]:
    return [n for kind in members.values() for level in kind.values() for n in level]


# ── program state through its own Get calls ──────────────────────────────────────────────────────────────────────

def _section(m: Any, name: str) -> str:
    return str(check(m.FrameObj.GetSection(name, "", ""), f"GetSection({name})")[0])


def _modifiers(m: Any, name: str) -> List[float]:
    return [float(v) for v in check(m.FrameObj.GetModifiers(name, [0.0] * 8), f"GetModifiers({name})")]


def _releases(m: Any, name: str) -> List[Any]:
    out = check(m.FrameObj.GetReleases(name, [False] * 6, [False] * 6, [0.0] * 6, [0.0] * 6), f"GetReleases({name})")
    return [list(x) for x in out]


def _confirm(runner: AgentRunner, tool: str, args: Dict[str, Any], rows: int) -> Any:
    proposed = runner.apply_tool_call(tool, args)
    assert proposed.ok, proposed.error
    cl = proposed.data["change_list"]
    assert len(cl.rows) == rows, [r.target.name for r in cl.rows]
    entry = runner.confirm_edit(cl.id, cl.digest, "cli")
    assert entry.status == "applied", (entry.messages, [o.message for o in entry.rows])
    return cl


def _edits(runner: AgentRunner, m: Any, pid: int, members: Dict[str, Dict[int, List[str]]], etabs: bool,
           lower_story: str, upper_story: str) -> None:
    names = {"name": m.GetModelFilename(False), "folder": m.GetModelFilepath()}
    cl = _confirm(runner, "propose_frame_edit", {"selection": {"group": "G1"}, "section": "RC50",
                                                 "process_id": pid}, 2)
    assert cl.side_effects.unlock and cl.side_effects.results_deleted and not m.GetModelIsLocked()
    assert [_section(m, n) for n in members["column"][2][:2]] == ["RC50", "RC50"]
    assert {"name": m.GetModelFilename(False), "folder": m.GetModelFilepath()} == names
    cl = _confirm(runner, "propose_frame_edit", {"selection": {"story": lower_story, "members": ["column"]},
                                                 "modifiers": {"i22": 0.7, "i33": 0.7}, "process_id": pid}, 4)
    assert sorted(r.target.name for r in cl.rows) == sorted(members["column"][1])
    if etabs:
        assert {(r.target.label, r.target.story) for r in cl.rows} == {(f"C{c}", "Story1") for c in range(1, 5)}
    assert all(_modifiers(m, n) == [1.0] * 4 + [0.7, 0.7, 1.0, 1.0] for n in members["column"][1])
    _confirm(runner, "propose_frame_edit", {"selection": {"frames": _all(members)}, "modifiers": {"mass": 0.5},
                                            "process_id": pid}, 16)
    assert all(_modifiers(m, n)[6] == 0.5 for n in _all(members))
    _confirm(runner, "propose_frame_edit", {
        "selection": {"story": upper_story, "members": ["beam"]}, "process_id": pid,
        "releases": {"i_end": ["R3"], "j_end": ["R3"], "i_fixity": {"R3": 1000.0}, "force_unit": "kip",
                     "length_unit": "in"}}, 4)
    for n in members["beam"][2]:
        ii, jj, sv, ev = _releases(m, n)
        assert ii == jj == [False] * 5 + [True] and ev == [0.0] * 6
        assert sv[5] == pytest.approx(SPRING_KNM, rel=1e-12)


def _undo_all(runner: AgentRunner, m: Any, pid: int, members: Dict[str, Dict[int, List[str]]]) -> None:
    for rows in (4, 16, 4, 2):
        _confirm(runner, "propose_undo", {"process_id": pid}, rows)
    for n in _all(members):
        assert _section(m, n) == "RC40" and _modifiers(m, n) == ONES
        assert _releases(m, n) == [[False] * 6, [False] * 6, [0.0] * 6, [0.0] * 6]
    refused = runner.apply_tool_call("propose_undo", {"process_id": pid})
    assert not refused.ok and "no applied edit to undo" in refused.error.message


def _live(session_cls: type, program: str, etabs: bool, tmp_path: Path) -> None:
    before = program_pids(session_cls.IMAGE_NAME)
    model_dir = tmp_path / f"{program}_frame_edits"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = session_cls(model_dir=model_dir)
    sess.start(visible=False)
    try:
        m, pid = sess._model, sess._pid
        members = _build(m, model_dir / ("e2.EDB" if etabs else "e2.sdb"), etabs)
        read = import_open_model(program, process_id=pid)
        assert read.ok, read.error.message
        runner = AgentRunner(provider=_Idle())
        runner.project = read.data["project"]
        if etabs:
            lower, upper = "Story1", "Story2"
        else:  # the levels the reader names from the Z grid lines of the template
            levels = {round(s.elevation / H): s.name for s in runner.project.model.stories}
            lower, upper = levels[1], levels[2]
        _edits(runner, m, pid, members, etabs, lower, upper)
        _undo_all(runner, m, pid, members)
    finally:
        sess.close()
        for leftover in program_pids(session_cls.IMAGE_NAME) - before:
            kill_process_tree(leftover)


@pytest.mark.live
def test_sap2000_live_frame_edits_and_undo(tmp_path: Path) -> None:
    _live(Sap2000LiveSession, "sap2000", False, tmp_path)


@pytest.mark.live
def test_etabs_live_frame_edits_and_undo(tmp_path: Path) -> None:
    _live(EtabsLiveSession, "etabs", True, tmp_path)
