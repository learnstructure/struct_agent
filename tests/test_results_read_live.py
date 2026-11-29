"""
Live acceptance tests of reading results from the open model (RESULTS_QUESTIONS_PLAN.md R1). Run with ``pytest --csi``.

A two-story 3D concrete frame (kN, m) is built and analysed in SAP2000 27 and ETABS 23 by raw API calls in the test
(never by the ecosystem's writers), with a linear static case EQX (lateral point loads), the dead load case, a modal
case, a response spectrum case RSX, a combination COMB1 = 1.2 DEAD + 1.0 EQX, and a case LIVE that is not run (its
run flag is off), with a combination COMB2 = DEAD + LIVE that therefore has no results.

Expected values come from the program, read in the test: its display tables (Base Reactions, Modal Periods And
Frequencies, Modal Participating Mass Ratios, ETABS Story Drifts), compared within the rounding of each displayed
number, and its joint displacements (Results.JointDispl), from which the SAP2000 story drifts are computed by hand.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from struct_agent import import_open_results
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

H = 3.5                                   # story height [m]
XY = [(0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)]
EQX_LOADS = {1: 10.0, 2: 20.0}            # lateral load per joint at each level [kN]
SPECTRUM = ([0.0, 0.5, 1.0, 3.0], [0.5, 1.0, 0.6, 0.2])  # period [s], spectral acceleration [g]
COMPARISON_LOG = os.environ.get("STRUCT_AGENT_R1_LOG")    # optional JSON file for the comparison rows


# ── raw API model ────────────────────────────────────────────────────────────────────────────────────────────────

def _names(out: Any) -> List[str]:
    return [str(x) for x in (out[1] or ())]


def _materials_and_section(m: Any, etabs: bool) -> None:
    check(m.PropMaterial.SetMaterial("C30", 2), "SetMaterial(C30)")
    check(m.PropMaterial.SetMPIsotropic("C30", 25_000_000.0, 0.2, 0.0), "SetMPIsotropic(C30)")
    check(m.PropMaterial.SetWeightAndMass("C30", 1, 24.0), "SetWeightAndMass(C30)")
    if etabs:
        check(m.PropMaterial.SetOConcrete_1("C30", 30_000.0, False, 0.0, 1, 2, 0.002, 0.005, -0.1), "SetOConcrete_1")
    else:
        check(m.PropMaterial.SetOConcrete_2("C30", 30_000.0, 30_000.0, False, 0.0, 1, 2, 0.002, 0.005, -0.1),
              "SetOConcrete_2")
    check(m.PropFrame.SetRectangle("RC40", "C30", 0.40, 0.40), "SetRectangle(RC40)")


def _frame(m: Any, etabs: bool) -> Dict[int, List[str]]:
    """Joints (by level) and frames of the two-story frame; returns the joint names (ETABS: unique names)."""
    levels: Dict[int, List[str]] = {0: [], 1: [], 2: []}
    for lvl in (0, 1, 2):
        for c, (x, y) in enumerate(XY, start=1):
            out = check(m.PointObj.AddCartesian(x, y, lvl * H, "", f"N{lvl}_{c}", "Global", True), "AddCartesian")
            name = str(out[-1] if isinstance(out, (list, tuple)) else out)
            if lvl == 0:
                check(m.PointObj.SetRestraint(name, [True] * 6), f"SetRestraint({name})")
            levels[lvl].append(name)
    pairs = [(levels[s][c], levels[s + 1][c], f"C{s + 1}_{c + 1}") for s in (0, 1) for c in range(4)]
    pairs += [(levels[s][b], levels[s][(b + 1) % 4], f"B{s}_{b + 1}") for s in (1, 2) for b in range(4)]
    for j1, j2, label in pairs:
        out = check(m.FrameObj.AddByPoint(j1, j2, "", "RC40", label), f"AddByPoint({label})")
        if etabs:
            fid = str(out[-1] if isinstance(out, (list, tuple)) else out)
            check(m.FrameObj.SetEndLengthOffset(fid, False, 0.0, 0.0, 0.0), f"SetEndLengthOffset({fid})")
    return levels


def _loads_and_cases(m: Any, levels: Dict[int, List[str]], dead: str, live: str, modal: str) -> None:
    patterns = set(_names(check(m.LoadPatterns.GetNameList(0, []), "LoadPatterns.GetNameList")))
    if live not in patterns:
        check(m.LoadPatterns.Add(live, 3, 0.0, True), f"LoadPatterns.Add({live})")
    check(m.LoadPatterns.Add("EQX", 8, 0.0, True), "LoadPatterns.Add(EQX)")
    for lvl, fx in EQX_LOADS.items():
        for j in levels[lvl]:
            check(m.PointObj.SetLoadForce(j, "EQX", [fx, 0.0, 0.0, 0.0, 0.0, 0.0], False, "Global"), "SetLoadForce")
    check(m.PointObj.SetLoadForce(levels[2][0], live, [0.0, 0.0, -30.0, 0.0, 0.0, 0.0], False, "Global"),
          "SetLoadForce(live)")
    if modal not in _names(check(m.LoadCases.GetNameList(0, []), "LoadCases.GetNameList")):
        check(m.LoadCases.ModalEigen.SetCase(modal), f"ModalEigen.SetCase({modal})")
    check(m.LoadCases.ModalEigen.SetNumberModes(modal, 6, 1), "ModalEigen.SetNumberModes")
    check(m.LoadCases.ResponseSpectrum.SetCase("RSX"), "ResponseSpectrum.SetCase(RSX)")
    check(m.LoadCases.ResponseSpectrum.SetModalCase("RSX", modal), "ResponseSpectrum.SetModalCase(RSX)")
    check(m.LoadCases.ResponseSpectrum.SetLoads("RSX", 1, ["U1"], ["RSF"], [9.81], ["Global"], [0.0]),
          "ResponseSpectrum.SetLoads(RSX)")
    for name, terms in (("COMB1", [(dead, 1.2), ("EQX", 1.0)]), ("COMB2", [(dead, 1.0), (live, 1.0)])):
        check(m.RespCombo.Add(name, 0), f"RespCombo.Add({name})")
        for case, factor in terms:
            check(m.RespCombo.SetCaseList(name, 0, case, factor), f"RespCombo.SetCaseList({name}, {case})")
    check(m.Analyze.SetRunCaseFlag(live, False, False), f"SetRunCaseFlag({live})")


def _etabs_spectrum(m: Any) -> None:
    """ETABS cFunctionRS has no SetUser: the user spectrum goes through its database table."""
    db = m.DatabaseTables
    db.CancelTableEditing()
    rows = [["RSF", f"{t}", f"{a}", "0.05" if k == 0 else ""] for k, (t, a) in enumerate(zip(*SPECTRUM))]
    flat = [cell for row in rows for cell in row]
    check(db.SetTableForEditingArray("Functions - Response Spectrum - User Defined", 1,
                                     ["Name", "Period", "Value", "DampRatio"], len(rows), flat), "SetTableForEditing")
    raw = db.ApplyEditedTables(True, 0, 0, 0, 0, "")
    assert raw[-1] == 0 and int(raw[0]) == 0 and int(raw[1]) == 0, f"spectrum table edit failed: {raw}"


def build_and_run(m: Any, path: Path, etabs: bool) -> Dict[str, Any]:
    """Build, save, and analyse the frame; returns the case names and the joints by level."""
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    check(m.File.NewBlank(), "File.NewBlank")
    if etabs:
        check(m.Story.SetStories_2(0.0, 2, ["Story1", "Story2"], [H, H], [True, False], ["None", "Story1"],
                                   [False, False], [0.0, 0.0], [0, 0]), "Story.SetStories_2")
        _etabs_spectrum(m)
    else:
        check(m.Func.FuncRS.SetUser("RSF", 4, *SPECTRUM, 0.05), "Func.FuncRS.SetUser(RSF)")
    _materials_and_section(m, etabs)
    levels = _frame(m, etabs)
    patterns = set(_names(check(m.LoadPatterns.GetNameList(0, []), "LoadPatterns.GetNameList")))
    dead = "Dead" if "Dead" in patterns else "DEAD"
    names = {"dead": dead, "live": "Live" if etabs else "LIVE", "modal": "Modal" if etabs else "MODAL"}
    _loads_and_cases(m, levels, dead, names["live"], names["modal"])
    check(m.File.Save(str(path)), "File.Save")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")
    return {**names, "levels": levels}


# ── program tables ───────────────────────────────────────────────────────────────────────────────────────────────

def display_table(m: Any, key: str, cases: List[str], combos: List[str]) -> List[Dict[str, str]]:
    """Rows of a results display table, as field -> displayed text."""
    db = m.DatabaseTables
    check(db.SetLoadCasesSelectedForDisplay(cases), "SetLoadCasesSelectedForDisplay")
    check(db.SetLoadCombinationsSelectedForDisplay(combos), "SetLoadCombinationsSelectedForDisplay")
    _, _, fields, n, data = check(db.GetTableForDisplayArray(key, [], "All", 0, [], 0, []), f"GetTable({key})")
    fields = [str(f) for f in fields]
    width = len(fields)
    return [dict(zip(fields, data[i * width:(i + 1) * width])) for i in range(int(n))]


def field(row: Dict[str, str], *candidates: str) -> str:
    for name in candidates:
        if name in row:
            return name
    raise KeyError(f"none of {candidates} in table fields {sorted(row)}")


def display_tolerance(text: str) -> float:
    """Half a unit of the last displayed digit of ``text`` (the rounding of the display format)."""
    t = text.strip().upper()
    mantissa, _, exponent = t.partition("E")
    decimals = len(mantissa.split(".")[1]) if "." in mantissa else 0
    return 0.5 * 10.0 ** (-decimals + (int(exponent) if exponent else 0))


ROWS: List[Dict[str, Any]] = []


def compare(label: str, read: float, text: str) -> None:
    table = float(text)
    tol = display_tolerance(text)
    ROWS.append({"quantity": label, "read": read, "table": text, "difference": read - table, "tolerance": tol})
    assert abs(read - table) <= tol * (1.0 + 1e-9), f"{label}: read {read!r}, table {text!r} (tolerance {tol})"


def _dump_rows(program: str) -> None:
    if COMPARISON_LOG:
        log = Path(COMPARISON_LOG)
        existing = json.loads(log.read_text(encoding="utf-8")) if log.is_file() else {}
        existing[program] = list(ROWS)
        log.write_text(json.dumps(existing, indent=1), encoding="utf-8")
    ROWS.clear()


# ── assertions ───────────────────────────────────────────────────────────────────────────────────────────────────

def model_state(m: Any) -> Tuple[Any, ...]:
    """Lock state, object and definition counts, case status, and output settings: what a read must leave as it was."""
    status = check(m.Analyze.GetCaseStatus(0, [], []), "Analyze.GetCaseStatus")
    combos = _names(check(m.RespCombo.GetNameList(0, []), "RespCombo.GetNameList"))
    setup = m.Results.Setup
    selected = tuple(check(setup.GetCaseSelectedForOutput(c, False), "GetCaseSelected") for c in status[1])
    selected += tuple(check(setup.GetComboSelectedForOutput(c, False), "GetComboSelected") for c in combos)
    mode_option = tuple(check(setup.GetOptionModeShape(0, 0, False), "GetOptionModeShape"))
    return (bool(m.GetModelIsLocked()), m.PointObj.Count(), m.FrameObj.Count(), m.LoadPatterns.Count(), selected,
            mode_option,
            m.LoadCases.Count(), tuple(combos), tuple(status[1]), tuple(status[2]))


def assert_status_and_not_read(report: Any, names: Dict[str, Any]) -> None:
    status = {s.name: s.status for s in report.case_status}
    assert status[names["live"]] == "not_run"
    for case in ("EQX", names["dead"], names["modal"], "RSX"):
        assert status[case] == "finished", case
    entries = {(e.item, e.name): e for e in report.not_read}
    live = entries[("analysis_case", names["live"])]
    assert (live.reason_code, live.status) == ("case_not_finished", "not_run")
    assert live.reason() == f"case '{names['live']}' has not been run in the program; it has no results."
    comb2 = entries[("combination", "COMB2")]
    assert (comb2.reason_code, comb2.members) == ("combination_member_not_read", [names["live"]])
    assert ("analysis_case", "EQX") not in entries and ("combination", "COMB1") not in entries


def _step_key(case: str, step_type: str, step_num: str) -> Tuple[str, str, float]:
    return case, step_type.strip(), float(step_num) if step_num.strip() else 0.0


def table_step_type(api_step_type: str) -> str:
    """The step type as the display table shows it: ETABS results calls say 'Single Value' where the table is empty."""
    return "" if api_step_type == "Single Value" else api_step_type


def compare_base_reactions(m: Any, report: Any, names: Dict[str, Any]) -> None:
    cases = ["EQX", names["dead"], names["modal"], "RSX"]
    rows = display_table(m, "Base Reactions", cases, ["COMB1"])
    f_case, f_type = field(rows[0], "OutputCase"), field(rows[0], "StepType")
    f_num = field(rows[0], "StepNum", "StepNumber")
    table = {_step_key(r[f_case], r[f_type] or "", r[f_num] or ""): r for r in rows}
    read = [b for b in report.base_reactions if b.name in cases + ["COMB1"]]
    assert {b.name for b in read} == set(cases + ["COMB1"])
    assert len(read) == len(table), (len(read), sorted(table))
    for b in read:
        step_type = table_step_type(b.step_type)
        row = table[_step_key(b.name, step_type, str(b.step_num) if step_type else "")]
        label = f"base reaction {{}} {b.name} {step_type} {b.step_num:g}" if step_type else f"base reaction {{}} {b.name}"
        for comp in ("fx", "fy", "fz", "mx", "my", "mz"):
            text = row[field(row, f"Global{comp.upper()}", comp.upper())]
            compare(label.format(comp.upper()), getattr(b, comp), text)
        for k, axis in enumerate("XYZ"):
            compare(label.format(f"point {axis}"), b.point[k], row[field(row, f"Global{axis}", axis)])


def compare_modal(m: Any, report: Any, modal: str) -> None:
    modes = report.modal[modal].modes
    assert len(modes) == 6
    periods = display_table(m, "Modal Periods And Frequencies", [modal], [])
    ratios = display_table(m, "Modal Participating Mass Ratios", [modal], [])
    for rows, quantities in ((periods, (("period", "Period"),)),
                             (ratios, (("mass_participation_x", "UX"), ("mass_participation_y", "UY"),
                                       ("mass_participation_z", "UZ")))):
        f_num = field(rows[0], "StepNum", "Mode")
        by_mode = {int(float(r[f_num])): r for r in rows}
        assert sorted(by_mode) == [md.mode_number for md in modes]
        for md in modes:
            for attr, col in quantities:
                compare(f"mode {md.mode_number} {col}", getattr(md, attr), by_mode[md.mode_number][col])


def compare_etabs_story_drifts(m: Any, report: Any) -> None:
    rows = display_table(m, "Story Drifts", ["EQX", "RSX"], ["COMB1"])
    f_case, f_type = field(rows[0], "OutputCase"), field(rows[0], "StepType")
    table = {(r["Story"], r[f_case], (r[f_type] or "").strip(), r["Direction"]): r for r in rows}
    read = [d for d in report.story_drifts if d.name in ("EQX", "RSX", "COMB1")]
    assert read and all(d.source == "program" for d in read)
    assert len(read) == len(table), (len(read), sorted(table))
    for d in read:
        row = table[(d.story, d.name, table_step_type(d.step_type), d.direction)]
        assert row["Label"] == d.point_label
        compare(f"story drift {d.story} {d.name} {d.step_type} {d.direction}".strip(), d.drift_ratio, row["Drift"])


def joint_displacements(m: Any, joints: List[str], name: str, is_combo: bool) -> Dict[str, List[float]]:
    """UX ... RZ of each joint (Results.JointDispl by object) in case or combination ``name``."""
    setup = m.Results.Setup
    check(setup.DeselectAllCasesAndCombosForOutput(), "Deselect")
    check((setup.SetComboSelectedForOutput if is_combo else setup.SetCaseSelectedForOutput)(name), f"select {name}")
    out = {}
    for j in joints:
        res = check(m.Results.JointDispl(j, 0, 0, [], [], [], [], [], [], [], [], [], [], []), f"JointDispl({j})")
        out[j] = [float(res[k][0]) for k in range(6, 12)]
    return out


def compare_sap2000_drifts(m: Any, report: Any, levels: Dict[int, List[str]]) -> None:
    """Story drifts computed by hand from the joint displacements equal the computed drifts of the report."""
    joints = [j for lvl in levels.values() for j in lvl]
    for name, is_combo in (("EQX", False), ("COMB1", True)):
        u = joint_displacements(m, joints, name, is_combo)
        read_u = {d.joint_id: d for d in report.joint_displacements if d.name == name}
        assert sorted(read_u) == sorted(joints)
        for j in joints:
            assert [read_u[j].ux, read_u[j].uy, read_u[j].uz, read_u[j].rx, read_u[j].ry, read_u[j].rz] == u[j]
        computed = {(d.bottom_elevation, d.direction): d for d in report.story_drifts if d.name == name}
        assert len(computed) == 4 and all(d.source == "computed" for d in computed.values())
        for story in (1, 2):
            for k, direction in ((0, "X"), (1, "Y")):
                rel = [u[levels[story][c]][k] - u[levels[story - 1][c]][k] for c in range(4)]
                hand = max(rel, key=abs)
                d = computed[((story - 1) * H, direction)]
                assert d.top_elevation == story * H
                ROWS.append({"quantity": f"computed drift ratio story {story} {name} {direction}",
                             "read": d.drift_ratio, "table": abs(hand) / H,
                             "difference": d.drift_ratio - abs(hand) / H, "tolerance": 0.0})
                assert d.drift == pytest.approx(hand, rel=1e-12, abs=1e-15)
                assert d.drift_ratio == pytest.approx(abs(hand) / H, rel=1e-12, abs=1e-15)
    rsx = [e for e in report.not_read if e.item == "story_drifts" and e.name == "RSX"]
    assert [e.reason_code for e in rsx] == ["drift_of_envelope"]


# ── tests ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _read_and_check(sess: Any, program: str, names: Dict[str, Any]) -> Any:
    m = sess._model
    before = model_state(m)
    assert before[0] is True  # the analysis locked the model
    res = import_open_results(program, process_id=sess._pid)
    assert res.ok, res.error
    assert model_state(m) == before  # still locked, nothing added or removed, results not deleted
    report = res.data["project"].results_read_report
    assert report.model_locked is True and report.units.startswith("kN, m")
    assert res.data["results"]["not_read"] == [e.reason() for e in report.not_read]
    assert_status_and_not_read(report, names)
    compare_base_reactions(m, report, names)
    compare_modal(m, report, names["modal"])
    return report


@pytest.mark.live
def test_sap2000_live_results_read(tmp_path: Path) -> None:
    before = program_pids(Sap2000LiveSession.IMAGE_NAME)
    model_dir = tmp_path / "sap_r1"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = Sap2000LiveSession(model_dir=model_dir)
    sess.start(visible=False)
    try:
        names = build_and_run(sess._model, model_dir / "r1.sdb", etabs=False)
        report = _read_and_check(sess, "sap2000", names)
        compare_sap2000_drifts(sess._model, report, names["levels"])
        _dump_rows("SAP2000")
    finally:
        sess.close()
        for pid in program_pids(Sap2000LiveSession.IMAGE_NAME) - before:
            kill_process_tree(pid)


@pytest.mark.live
def test_etabs_live_results_read(tmp_path: Path) -> None:
    before = program_pids(EtabsLiveSession.IMAGE_NAME)
    model_dir = tmp_path / "etabs_r1"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = EtabsLiveSession(model_dir=model_dir)
    sess.start(visible=False)
    try:
        names = build_and_run(sess._model, model_dir / "r1.EDB", etabs=True)
        report = _read_and_check(sess, "etabs", names)
        compare_etabs_story_drifts(sess._model, report)
        _dump_rows("ETABS")
    finally:
        sess.close()
        for pid in program_pids(EtabsLiveSession.IMAGE_NAME) - before:
            kill_process_tree(pid)
