"""
Live acceptance tests of the results checks RC01-RC03 (RESULTS_QUESTIONS_PLAN.md R2). Run with ``pytest --csi``.

The two-story frame of R1 (kN, m; columns 0.6 m x 0.3 m, so one horizontal direction is clearly weaker) is built and
analysed in SAP2000 27 and ETABS 23 by raw API calls and database-table edits in the test, never by the ecosystem's
writers. Both models have an ASCE 7-22 auto seismic pattern EQX along X (program calculated period, R = 8,
Omega_0 = 3, C_d = 5.5, I_e = 1.25, S_DS = 1, S_D1 = 0.6, S1 = 0.5) and a response spectrum case RSX along U1 with the
design spectrum of those S_DS and S_D1 (ETABS: its ASCE 7-22 function; SAP2000: a user function with the same
points, because its ASCE 7-22 function table ignores Sds when edited).

- Problem model: 235 t at each floor joint (long periods), RSX at g I_e / R, and a modal case FEW with one mode used
  by RSF (U1) and RSG (U2). Expected: RC01 for the case whose direction the single mode does not carry, RC02 for RSX
  (its period is above the plateau, the ELF period is limited to C_u T_a), RC03 for EQX (heavy, flexible frame).
- Clean model: no added mass, 12 modes, RSX at SF = g (V_t above V). Expected: no finding.

Each expectation is confirmed from the program's own display tables (Modal Participating Mass Ratios, Base
Reactions, ETABS Story Drifts) or joint displacements, not from the code under test.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest

from struct_agent import import_open_results
from struct_agent.model_check import run_results_checks
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

from test_results_read_live import H, _frame, _materials_and_section, _names, display_table, field, joint_displacements

G = 9.80665
SF_REDUCED = G * 1.25 / 8.0
FLOOR_MASS = 235.0  # t per floor joint (problem model)
# ASCE 7-22 design spectrum (§11.4.5) of S_DS = 1, S_D1 = 0.6: T0 = 0.12 s, Ts = 0.6 s
SPECTRUM = ([0.0, 0.12, 0.6, 0.8, 1.0, 1.5, 2.0, 3.0, 4.0], [0.4, 1.0, 1.0, 0.75, 0.6, 0.4, 0.3, 0.2, 0.15])
TABLE_LOG = os.environ.get("STRUCT_AGENT_R2_LOG")  # optional JSON file for the SAP2000 table list


def _edit(m: Any, key: str, fields: List[str], rows: List[List[str]]) -> None:
    db = m.DatabaseTables
    db.CancelTableEditing()
    flat = [c for row in rows for c in row]
    check(db.SetTableForEditingArray(key, 1, fields, len(rows), flat), f"SetTableForEditingArray({key})")
    raw = db.ApplyEditedTables(True, 0, 0, 0, 0, "")
    assert raw[-1] == 0 and int(raw[0]) == 0 and int(raw[1]) == 0, f"{key} edit failed: {raw}"


def _set_auto_load(m: Any, etabs: bool) -> None:
    """Make EQX an ASCE 7-22 auto seismic pattern. The pattern table is written whole (the rows not written are
    deleted), with the rows of every pattern of the blank model; its editing read is a snapshot that may predate
    LoadPatterns.Add, so it is not used."""
    patterns = ((("Dead", "Dead", "1"), ("Live", "Live", "0"), ("EQX", "Seismic", "0")) if etabs
                else (("DEAD", "Dead", "1"), ("EQX", "Quake", "0")))
    names = sorted(_names(check(m.LoadPatterns.GetNameList(0, []), "LoadPatterns.GetNameList")))
    assert names == sorted(p for p, _, _ in patterns), names
    rows = [([p, "No"] if etabs else [p]) + [kind, sw, "ASCE 7-22" if p == "EQX" else ""] for p, kind, sw in patterns]
    fields = (["Name", "IsAuto", "Type"] if etabs else ["LoadPat", "DesignType"]) + ["SelfWtMult", "AutoLoad"]
    _edit(m, "Load Pattern Definitions", fields, rows)
    common = {"R": "8", "Omega": "3", "Cd": "5.5", "I": "1.25", "Sds": "1", "Sd1": "0.6", "S1": "0.5", "TL": "8",
              "SiteClass": "D", "MethodType": "Method 2"}
    if etabs:
        row = {"Name": "EQX", "IsAuto": "No", "XDir": "Yes", "XDirPlusE": "No", "XDirMinusE": "No", "YDir": "No",
               "YDirPlusE": "No", "YDirMinusE": "No", "EccRatio": "0.05", "TopStory": "Story2", "BotStory": "Base",
               "PeriodType": "Program Calculated", **common}
        key = "Load Pattern Definitions - Auto Seismic - ASCE 7-22"
    else:
        row = {"LoadPat": "EQX", "Dir": "X", "PercentEcc": "0.05", "PeriodCalc": "Prog Calc",
               "CtAndX": "0.028ft, 0.8", "UserZ": "No", **common}
        key = "Auto Seismic - ASCE 7-22"
    _edit(m, key, list(row), [list(row.values())])


def _spectrum(m: Any, etabs: bool) -> str:
    if etabs:
        _edit(m, "Functions - Response Spectrum - ASCE7-22",
              ["Name", "Direction", "Type", "SDS", "SD1", "TL", "SiteClass", "DampRatio"],
              [["F722", "Horizontal", "Design", "1", "0.6", "8", "D", "0.05"]])
        return "F722"
    check(m.Func.FuncRS.SetUser("FDS", len(SPECTRUM[0]), *SPECTRUM, 0.05), "Func.FuncRS.SetUser(FDS)")
    return "FDS"


def _rs_case(m: Any, name: str, modal: str, direction: str, function: str, sf: float) -> None:
    check(m.LoadCases.ResponseSpectrum.SetCase(name), f"ResponseSpectrum.SetCase({name})")
    check(m.LoadCases.ResponseSpectrum.SetModalCase(name, modal), f"SetModalCase({name})")
    check(m.LoadCases.ResponseSpectrum.SetLoads(name, 1, [direction], [function], [sf], ["Global"], [0.0]),
          f"SetLoads({name})")


def build_and_run(m: Any, path: Path, etabs: bool, problem: bool) -> Dict[str, Any]:
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    check(m.File.NewBlank(), "File.NewBlank")
    if etabs:
        check(m.Story.SetStories_2(0.0, 2, ["Story1", "Story2"], [H, H], [True, False], ["None", "Story1"],
                                   [False, False], [0.0, 0.0], [0, 0]), "Story.SetStories_2")
    _materials_and_section(m, etabs)
    check(m.PropFrame.SetRectangle("RC40", "C30", 0.6, 0.3), "SetRectangle(RC40 0.6 x 0.3)")
    levels = _frame(m, etabs)
    if problem:
        for lvl in (1, 2):
            for j in levels[lvl]:
                check(m.PointObj.SetMass(j, [FLOOR_MASS, FLOOR_MASS, 0.0, 0.0, 0.0, 0.0], False), f"SetMass({j})")
    check(m.LoadPatterns.Add("EQX", 5, 0.0, True), "LoadPatterns.Add(EQX)")
    _set_auto_load(m, etabs)
    modal = "Modal" if etabs else "MODAL"
    if modal not in _names(check(m.LoadCases.GetNameList(0, []), "LoadCases.GetNameList")):
        check(m.LoadCases.ModalEigen.SetCase(modal), f"ModalEigen.SetCase({modal})")
    check(m.LoadCases.ModalEigen.SetNumberModes(modal, 12, 1), "SetNumberModes")
    function = _spectrum(m, etabs)
    _rs_case(m, "RSX", modal, "U1", function, SF_REDUCED if problem else G)
    if problem:
        check(m.LoadCases.ModalEigen.SetCase("FEW"), "ModalEigen.SetCase(FEW)")
        check(m.LoadCases.ModalEigen.SetNumberModes("FEW", 1, 1), "SetNumberModes(FEW)")
        _rs_case(m, "RSF", "FEW", "U1", function, SF_REDUCED)
        _rs_case(m, "RSG", "FEW", "U2", function, SF_REDUCED)
    check(m.File.Save(str(path)), "File.Save")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")
    return {"modal": modal, "levels": levels}


# ── expectations from the program's tables ───────────────────────────────────────────────────────────────────────

def _mass_sum(m: Any, modal: str, column: str) -> float:
    """Summed ratio of ``modal`` (the SAP2000 table lists every modal case, whatever the selection)."""
    rows = display_table(m, "Modal Participating Mass Ratios", [modal], [])
    return sum(float(r[column]) for r in rows if r[field(r, "OutputCase", "Case")] == modal)


def _base_shear_x(m: Any, case: str) -> float:
    rows = [r for r in display_table(m, "Base Reactions", [case], []) if r[field(r, "OutputCase", "Case")] == case]
    return max(abs(float(r[field(r, "GlobalFX", "FX")])) for r in rows)


def _max_drift_ratio_x(m: Any, etabs: bool, levels: Dict[int, List[str]]) -> float:
    if etabs:
        rows = display_table(m, "Story Drifts", ["EQX"], [])
        return max(float(r["Drift"]) for r in rows if r["Direction"] == "X" and r[field(r, "OutputCase", "Case")] == "EQX")
    u = joint_displacements(m, [j for lvl in levels.values() for j in lvl], "EQX", False)
    return max(abs(u[levels[s][c]][0] - u[levels[s - 1][c]][0]) / H for s in (1, 2) for c in range(4))


def _assert_problem_findings(m: Any, report: Any, etabs: bool, names: Dict[str, Any]) -> None:
    by_check: Dict[str, List[Any]] = {}
    for f in report.findings:
        by_check.setdefault(f.check_id, []).append(f)
    # RC01: one mode carries one direction only; the case loading the other direction is below 90%
    expected_rc01 = {case for case, col in (("RSF", "UX"), ("RSG", "UY")) if _mass_sum(m, "FEW", col) < 0.90}
    assert expected_rc01, "the single mode of FEW carries both directions; the seed does not test RC01"
    assert {f.objects[0][1] for f in by_check["RC01"]} == expected_rc01
    # RC02: V_t of RSX below V of EQX (program base reactions)
    v, v_t = _base_shear_x(m, "EQX"), _base_shear_x(m, "RSX")
    assert v_t < v
    rc02 = [f for f in by_check["RC02"] if f.objects == [("analysis_case", "RSX"), ("analysis_case", "EQX")]]
    assert len(rc02) == 1 and f"V/V_t = {v / v_t:.4g}" in rc02[0].message
    # RC03: C_d d / I_e of EQX above 0.015 (Risk Category III, all other structures)
    assert 5.5 * _max_drift_ratio_x(m, etabs, names["levels"]) / 1.25 > 0.015
    assert any(f.severity == "error" and f.objects == [("analysis_case", "EQX")] for f in by_check["RC03"])


def _run_checks(sess: Any, program: str, etabs: bool, problem: bool) -> Any:
    res = import_open_results(program, process_id=sess._pid)
    assert res.ok, res.error.message
    project = res.data["project"]
    eqx = next(p for p in project.read_report.inventory.load_patterns if p.name == "EQX")
    assert (eqx.auto_load, eqx.r_factor, eqx.cd, eqx.importance_factor, eqx.sd1, eqx.s1) == ("ASCE 7-22", 8, 5.5, 1.25, 0.6, 0.5)
    assert eqx.period_option == "program_calculated"
    if not etabs:  # SAP2000 reports the period and C_s it used; ETABS states neither in a table
        assert eqx.period_used > 0.0 and eqx.cs_used > 0.0
    rsx = next(c for c in project.read_report.inventory.analysis_cases if c.name == "RSX")
    (load,) = rsx.rs_loads
    assert load.scale_factor == pytest.approx(SF_REDUCED if problem else G, rel=1e-6)
    assert load.design_spectrum is (True if etabs else False)
    return run_results_checks(project)


def _available_tables(m: Any) -> None:
    """List DatabaseTables.GetAvailableTables once and record any table that gives drifts of response spectrum cases."""
    out = m.DatabaseTables.GetAvailableTables(0, [], [], [])
    keys = [str(k) for k in out[1]]
    drift_tables = {k: list(m.DatabaseTables.GetAllFieldsInTable(k, 0, 0, [], [], [], [], [])[3])
                    for k in keys if "drift" in k.lower()}
    if TABLE_LOG:
        Path(TABLE_LOG).write_text(json.dumps({"available": keys, "drift_tables": drift_tables}, indent=1),
                                   encoding="utf-8")
    print(f"SAP2000 GetAvailableTables: {len(keys)} tables; drift tables: {drift_tables or 'none'}")


def _live(session_cls: type, program: str, etabs: bool, problem: bool, tmp_path: Path) -> None:
    before = program_pids(session_cls.IMAGE_NAME)
    model_dir = tmp_path / f"{program}_{'problem' if problem else 'clean'}"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = session_cls(model_dir=model_dir)
    sess.start(visible=False)
    try:
        names = build_and_run(sess._model, model_dir / ("r2.EDB" if etabs else "r2.sdb"), etabs, problem)
        report = _run_checks(sess, program, etabs, problem)
        if problem:
            _assert_problem_findings(sess._model, report, etabs, names)
            if not etabs:
                _available_tables(sess._model)
        else:
            assert report.findings == [], [f.message for f in report.findings]
    finally:
        sess.close()
        for pid in program_pids(session_cls.IMAGE_NAME) - before:
            kill_process_tree(pid)


@pytest.mark.live
@pytest.mark.parametrize("problem", [True, False], ids=["problem", "clean"])
def test_sap2000_live_results_checks(tmp_path: Path, problem: bool) -> None:
    _live(Sap2000LiveSession, "sap2000", False, problem, tmp_path)


@pytest.mark.live
@pytest.mark.parametrize("problem", [True, False], ids=["problem", "clean"])
def test_etabs_live_results_checks(tmp_path: Path, problem: bool) -> None:
    _live(EtabsLiveSession, "etabs", True, problem, tmp_path)
