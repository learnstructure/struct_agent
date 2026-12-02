"""
Live acceptance of the edit pipeline (MODEL_EDITS_PLAN.md E1) in SAP2000 27 and ETABS 23. Run with ``pytest --csi``.

The seeded problem model of ``test_results_checks_live.py`` (built and analysed by raw API calls in ``tmp_path``, on
an instance the test starts) gives RC02 for the response spectrum case RSX against EQX. The test then plays both the
host and the engineer:

1. ``propose_fix`` through the runner gives a change list and changes nothing.
2. ``AgentRunner.confirm_edit`` (the host's control) saves the model to its own name, copies its files, unlocks it,
   sets the new scale factor, and logs the edit. The file name and folder are unchanged, the copy's files equal the
   originals, and the scale factor reads back through the API.
3. ETABS: a read before the engineer saves is refused (the ``.$et`` does not hold the edit).
4. The engineer runs the analysis: the program's Base Reactions table gives V_t(RSX) >= V(EQX), and RC02 gives no
   finding for RSX.
5. ``propose_undo`` and ``confirm_edit`` unlock the model again and restore the old scale factor.

Expected values come from the program: V and V_t from its Base Reactions display table and the old scale factor from
``GetLoads``; the new factor is the hand rule of MODEL_EDITS_PLAN.md §9 Q5 (rounded up to 4 significant figures).
"""

from __future__ import annotations

import hashlib
import math
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Dict

import pytest

from struct_agent import check_results, import_open_model, import_open_results
from struct_agent.edits import load_log
from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

from test_results_checks_live import SF_REDUCED, _base_shear_x, build_and_run


class _Idle(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="idle")

    def generate(self, messages, tools=None, temperature=0.0, **kwargs) -> LLMResponse:
        return LLMResponse(content="")

    def generate_stream(self, messages, tools=None, temperature=0.0):
        yield self.generate(messages)


def _sf(m: Any) -> float:
    """The scale factor of RSX through the API in kN, m (eUnits 6), the units the test model was built in."""
    present = m.GetPresentUnits()
    check(m.SetPresentUnits(6), "SetPresentUnits(kN, m)")
    try:
        out = check(m.LoadCases.ResponseSpectrum.GetLoads("RSX", 0, [], [], [], [], []), "GetLoads(RSX)")
    finally:
        m.SetPresentUnits(present)
    assert int(out[0]) == 1
    return float(out[3][0])


def _names(m: Any) -> Dict[str, Any]:
    return {"name": m.GetModelFilename(False), "folder": m.GetModelFilepath()}


def _rounded_up(value: float) -> float:
    d = Decimal(value)
    return float(d.quantize(Decimal(1).scaleb(d.adjusted() - 3), rounding=ROUND_CEILING))


def _rc02_rsx(project: Any) -> Any:
    return [f for f in project.results_check_report.findings
            if f.check_id == "RC02" and f.objects[0] == ("analysis_case", "RSX")]


def _read_and_check(program: str, pid: int) -> Any:
    res = import_open_results(program, process_id=pid)
    assert res.ok, res.error.message
    project = res.data["project"]
    checked = check_results(project, checks=["RC02"])
    assert checked.ok, checked.error
    return project


def _apply_fix(runner: AgentRunner, m: Any, pid: int) -> Any:
    v, v_t = _base_shear_x(m, "EQX"), _base_shear_x(m, "RSX")
    old_sf = _sf(m)
    assert old_sf == pytest.approx(SF_REDUCED, rel=1e-12) and v_t < v
    proposed = runner.apply_tool_call("propose_fix", {"check_id": "RC02", "objects": ["RSX", "EQX"],
                                                      "process_id": pid})
    assert proposed.ok, proposed.error
    cl = proposed.data["change_list"]
    (row,) = cl.rows
    expected = _rounded_up(old_sf * v / v_t)  # V and V_t from the display table (rounded)
    unit = 10.0 ** (math.floor(math.log10(expected)) - 3)
    assert row.old_value == old_sf and abs(row.new_value - expected) <= unit * (1 + 1e-9)
    assert _sf(m) == old_sf and m.GetModelIsLocked()  # the proposal changed nothing
    names = _names(m)
    entry = runner.confirm_edit(cl.id, cl.digest, "cli")
    assert entry.status == "applied", entry.messages
    assert _names(m) == names and not m.GetModelIsLocked() and _sf(m) == row.new_value
    copy = entry.copy_made
    model_name = names["name"]
    assert model_name in {f.name for f in copy.files} and len(copy.files) > 3  # model, text, and analysis files
    for f in copy.files:
        assert hashlib.sha256((Path(copy.folder) / f.name).read_bytes()).hexdigest() == f.sha256
    assert load_log(Path(names["folder"]) / model_name).entries[-1].status == "applied"
    return row


def _run_analysis(m: Any, etabs: bool) -> None:
    """Run the analysis again. SAP2000 27 runs a repeated analysis in a hidden instance only with the solver in a
    separate process (as ``Sap2000LiveSession.run_analysis`` sets it)."""
    if not etabs:
        option = check(m.Analyze.GetSolverOption_3(0, 0, 0, 0, 0, ""), "Analyze.GetSolverOption_3")
        check(m.Analyze.SetSolverOption_3(option[0], 2, *option[2:6]), "Analyze.SetSolverOption_3")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")


def _live(session_cls: type, program: str, etabs: bool, tmp_path: Path) -> None:
    before = program_pids(session_cls.IMAGE_NAME)
    model_dir = tmp_path / f"{program}_edits"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = session_cls(model_dir=model_dir)
    sess.start(visible=False)
    try:
        m, pid = sess._model, sess._pid
        build_and_run(m, model_dir / ("e1.EDB" if etabs else "e1.sdb"), etabs, problem=True)
        runner = AgentRunner(provider=_Idle())
        runner.project = _read_and_check(program, pid)
        assert len(_rc02_rsx(runner.project)) == 1
        row = _apply_fix(runner, m, pid)
        if etabs:  # the .$et of the last save does not hold the edit
            refused = import_open_model(program, process_id=pid)
            assert not refused.ok and "Save the model in ETABS" in refused.error.message
        _run_analysis(m, etabs)  # the engineer runs the analysis
        assert _base_shear_x(m, "RSX") >= _base_shear_x(m, "EQX")
        runner.project = _read_and_check(program, pid)
        assert _rc02_rsx(runner.project) == []
        undo = runner.apply_tool_call("propose_undo", {"process_id": pid})
        assert undo.ok, undo.error
        ucl = undo.data["change_list"]
        assert ucl.side_effects.unlock and not ucl.side_effects.save_and_copy  # locked by the run; copied already
        entry = runner.confirm_edit(ucl.id, ucl.digest, "cli")
        assert entry.status == "applied" and _sf(m) == row.old_value and not m.GetModelIsLocked()
    finally:
        sess.close()
        for leftover in program_pids(session_cls.IMAGE_NAME) - before:
            kill_process_tree(leftover)


@pytest.mark.live
def test_sap2000_live_rc02_edit_and_undo(tmp_path: Path) -> None:
    _live(Sap2000LiveSession, "sap2000", False, tmp_path)


@pytest.mark.live
def test_etabs_live_rc02_edit_and_undo(tmp_path: Path) -> None:
    _live(EtabsLiveSession, "etabs", True, tmp_path)
