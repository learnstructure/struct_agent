"""
Live acceptance tests of RC04 and RC05 (RESULTS_QUESTIONS_PLAN.md R2b). Run with ``pytest --csi``.

A one-story frame (kN, m) of four cantilever columns 0.4 m x 0.4 m (C30, E = 25 GPa, nu = 0.2) at the corners of a
6 m x 6 m plan, 3.5 m high, without beams, with a rigid diaphragm at the top joints, an added mass at each top joint,
and a membrane roof 0.1 m thick with a uniform live load of 3 kN/m2 (62.7 psf, so L = 0.4 L_0). It is built and analysed in
SAP2000 27 and ETABS 23 by raw API calls and table edits in the test, never by the ecosystem's writers. EQX is an
ASCE 7-22 auto seismic pattern along X with 5% eccentricity (ETABS: X, X+ECC, X-ECC; SAP2000: X with +5%), R = 8,
Omega_0 = 3, C_d = 5.5, I_e = 1.0.

- Problem model: the two columns at y = 0 have 40 times the moments of inertia (stiffness on one side), each top
  joint carries a dead load of 12000 kN (heavy gravity load on a soft story) and 100 t.
- Clean model: equal columns, 100 kN and 10 t per top joint (V about 63 kN: the design drift ratio
  5.5 x 63 / 14788 / 3.5 = 0.0067 is below 0.020, theta about 0.01, and TIR = 1.043 by the hand model).

Hand calculation (:func:`_hand`): the rigid diaphragm with the column stiffnesses k = 1 / (h^3 / (3 E I) + h / (G A_s))
(A_s = 5/6 A) and the columns' torsional stiffness G J / h (J of a square by Roark's formula), loaded at the center of
mass with the eccentricity. For the problem model it gives TIR = 1.4621 (X), 1.4890 (X+ECC), 1.4326 (X-ECC): above 1.4.
The same model with 8 instead of 40 gives 1.3685, 1.4019, 1.3326, and ETABS 23.3.2 reported 1.369, 1.402, 1.333 in the
probe of 29 November 2026. theta = P_x Delta / (V h) at the edge that governs (TIR > 1.2, §12.8.6.5) is
48108 x 1.2219e-5 / 3.5 = 0.168 > theta_max = 0.1 (C_d = 5.5, beta = 1). P_x = 4 x 12000 + 86.4 (roof self-weight)
+ 0.2 x 108 (live) = 48108 kN.

P_x, V_x, and TIR read or computed by the ecosystem are compared with the programs' tables: ETABS 'Story Forces' and
'Story Max Over Avg Drifts' with the hand values and the base reactions; SAP2000's computed story forces with its base
reactions (the column weight below the top), and the computed TIR with the hand value.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pytest

from struct_agent import import_open_results
from struct_agent.model_check import run_results_checks
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

from test_results_checks_live import _edit
from test_results_read_live import _materials_and_section, _names, display_table, field

H, L = 3.5, 6.0
XY = [(0.0, 0.0), (L, 0.0), (L, L), (0.0, L)]
E, NU, B = 25.0e6, 0.2, 0.4
STIFF = 40.0                      # moment of inertia factor of the columns at y = 0 (problem model)
DEAD = {True: 12000.0, False: 100.0}    # dead load per top joint [kN] (problem, clean)
MASS = {True: 100.0, False: 10.0}       # added mass per top joint [t]
ROOF_WEIGHT = 0.1 * L * L * 24.0  # membrane roof self-weight [kN]
LIVE = 3.0 * L * L                # uniform live load 3 kN/m2 [kN]


def _hand(n: float, e_sign: float) -> Tuple[float, float, float]:
    """(CM displacement, edge y = 0, edge y = L) along X per unit force along X at the center of mass, with the
    eccentricity e_sign x 0.05 L."""
    g = E / (2.0 * (1.0 + NU))
    a, i = B * B, B ** 4 / 12.0
    j = B ** 4 * (1.0 / 3.0 - 0.21 * (1.0 - 1.0 / 12.0))

    def k(m: float) -> float:
        return 1.0 / (H ** 3 / (3.0 * E * i * m) + H / (g * 5.0 / 6.0 * a))

    stiffness = np.zeros((3, 3))
    for (x, y), m in zip(XY, (n, n, 1.0, 1.0)):
        t = np.array([[1.0, 0.0, -(y - L / 2)], [0.0, 1.0, x - L / 2]])
        stiffness += t.T @ (k(m) * np.eye(2)) @ t
        stiffness[2, 2] += g * j / H
    u, _, rot = np.linalg.solve(stiffness, np.array([1.0, 0.0, -e_sign * 0.05 * L]))
    return u, u + rot * L / 2, u - rot * L / 2


def _tir(n: float, e_sign: float) -> float:
    _, d0, d6 = _hand(n, e_sign)
    return max(abs(d0), abs(d6)) / (0.5 * (d0 + d6))


def build_and_run(m: Any, path: Path, etabs: bool, problem: bool) -> Dict[str, Any]:
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    check(m.File.NewBlank(), "File.NewBlank")
    if etabs:
        check(m.Story.SetStories_2(0.0, 1, ["Story1"], [H], [True], ["None"], [False], [0.0], [0]), "SetStories_2")
    _materials_and_section(m, etabs)
    base, top = [], []
    for z, joints in ((0.0, base), (H, top)):
        for c, (x, y) in enumerate(XY, start=1):
            out = check(m.PointObj.AddCartesian(x, y, z, "", f"N{int(z > 0)}_{c}", "Global", True), "AddCartesian")
            joints.append(str(out[-1] if isinstance(out, (list, tuple)) else out))
    for j in base:
        check(m.PointObj.SetRestraint(j, [True] * 6), "SetRestraint")
    for c in range(4):
        out = check(m.FrameObj.AddByPoint(base[c], top[c], "", "RC40", f"C{c + 1}"), "AddByPoint")
        fid = str(out[-1] if isinstance(out, (list, tuple)) else out)
        if etabs:
            check(m.FrameObj.SetEndLengthOffset(fid, False, 0.0, 0.0, 0.0), "SetEndLengthOffset")
        if problem and c in (0, 1):
            check(m.FrameObj.SetModifiers(fid, [1, 1, 1, 1, STIFF, STIFF, 1, 1]), "SetModifiers")
    if etabs:
        check(m.Diaphragm.SetDiaphragm("DR", False), "Diaphragm.SetDiaphragm")
    else:
        check(m.ConstraintDef.SetDiaphragm("DR", 3, "Global"), "ConstraintDef.SetDiaphragm")
    for j in top:
        check(m.PointObj.SetDiaphragm(j, 3, "DR") if etabs else m.PointObj.SetConstraint(j, "DR"), "diaphragm")
        check(m.PointObj.SetMass(j, [MASS[problem], MASS[problem], 0.0, 0.0, 0.0, 0.0], False), "SetMass")
    names = _patterns(m, etabs, top)
    _set_eqx(m, etabs, {**names, "top": top}, problem)
    check(m.File.Save(str(path)), "File.Save")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")
    return {**names, "top": top, "base": base}


def _patterns(m: Any, etabs: bool, top: List[str]) -> Dict[str, str]:
    """Membrane roof with the live area load, dead joint loads, and EQX (ASCE 7-22 by table edit)."""
    if etabs:
        check(m.PropArea.SetSlab("MEM", 0, 3, "C30", 0.1), "PropArea.SetSlab(membrane)")
    else:
        check(m.PropArea.SetShell_1("MEM", 5, True, "C30", 0.0, 0.1, 0.1), "PropArea.SetShell_1(membrane)")
    out = check(m.AreaObj.AddByPoint(4, top, "", "MEM", "ROOF"), "AreaObj.AddByPoint")
    area = str(out[-1] if isinstance(out, (list, tuple)) else out)
    dead, live = ("Dead", "Live") if etabs else ("DEAD", "LIVE")
    if live not in _names(check(m.LoadPatterns.GetNameList(0, []), "LoadPatterns.GetNameList")):
        check(m.LoadPatterns.Add(live, 3, 0.0, True), f"LoadPatterns.Add({live})")
    check(m.AreaObj.SetLoadUniform(area, live, 3.0, 10, True, "Global"), "AreaObj.SetLoadUniform")
    return {"dead": dead, "live": live}


def _set_eqx(m: Any, etabs: bool, names: Dict[str, str], problem: bool) -> None:
    for j in names["top"]:
        check(m.PointObj.SetLoadForce(j, names["dead"], [0, 0, -DEAD[problem], 0, 0, 0], False, "Global"), "dead")
    check(m.LoadPatterns.Add("EQX", 5, 0.0, True), "LoadPatterns.Add(EQX)")
    pats = ((names["dead"], "Dead", "1"), (names["live"], "Live", "0"), ("EQX", "Seismic" if etabs else "Quake", "0"))
    rows = [([p, "No"] if etabs else [p]) + [kind, sw, "ASCE 7-22" if p == "EQX" else ""] for p, kind, sw in pats]
    fields = (["Name", "IsAuto", "Type"] if etabs else ["LoadPat", "DesignType"]) + ["SelfWtMult", "AutoLoad"]
    assert sorted(_names(check(m.LoadPatterns.GetNameList(0, []), "GetNameList"))) == sorted(p for p, _, _ in pats)
    _edit(m, "Load Pattern Definitions", fields, rows)
    common = {"R": "8", "Omega": "3", "Cd": "5.5", "I": "1", "Sds": "1", "Sd1": "0.6", "S1": "0.5", "TL": "8",
              "SiteClass": "D", "MethodType": "Method 2"}
    if etabs:
        row = {"Name": "EQX", "IsAuto": "No", "XDir": "Yes", "XDirPlusE": "Yes", "XDirMinusE": "Yes", "YDir": "No",
               "YDirPlusE": "No", "YDirMinusE": "No", "EccRatio": "0.05", "TopStory": "Story1", "BotStory": "Base",
               "PeriodType": "Program Calculated", **common}
        _edit(m, "Load Pattern Definitions - Auto Seismic - ASCE 7-22", list(row), [list(row.values())])
    else:
        row = {"LoadPat": "EQX", "Dir": "X", "PercentEcc": "0.05", "PeriodCalc": "Prog Calc",
               "CtAndX": "0.028ft, 0.8", "UserZ": "No", **common}
        _edit(m, "Auto Seismic - ASCE 7-22", list(row), [list(row.values())])


# ── comparisons with the programs' tables ────────────────────────────────────────────────────────────────────────

def _base(m: Any, case: str, column: str) -> float:
    rows = [r for r in display_table(m, "Base Reactions", [case], []) if r[field(r, "OutputCase", "Case")] == case]
    return max((float(r[field(r, f"Global{column}", column)]) for r in rows), key=abs)


def _check_problem(m: Any, project: Any, report: Any, etabs: bool, names: Dict[str, Any]) -> None:
    rr = project.results_read_report
    dead = names["dead"]
    p_dead = 4 * DEAD[True] + ROOF_WEIGHT
    v_base = abs(_base(m, "EQX", "FX"))
    top_rows = [f for f in rr.story_forces if f.name == dead and f.location == "top"]
    eqx_rows = [f for f in rr.story_forces if f.name == "EQX" and f.location == "top"]
    if etabs:   # the program's table against the hand sum and the base reaction
        assert top_rows[0].p == pytest.approx(p_dead, rel=1e-6)
    else:       # computed from the column top forces against SAP2000's base reaction minus the column weight
        assert top_rows[0].p == pytest.approx(_base(m, dead, "FZ") - 4 * B * B * H * 24.0, rel=1e-6)
    assert all(abs(f.vx) == pytest.approx(v_base, rel=1e-5) for f in eqx_rows)
    ratios = [r.ratio for r in rr.max_avg_drifts if r.name == "EQX" and r.direction == "X"]
    expected = [_tir(STIFF, s) for s in ((0, 1, -1) if etabs else (1,))]
    assert sorted(ratios) == pytest.approx(sorted(expected), abs=1.5e-3)  # ETABS shows three decimals
    rc04 = [f for f in report.findings if f.check_id == "RC04"]
    assert len(rc04) == 1 and "exceeds 1.4" in rc04[0].message and rc04[0].severity == "warning"
    # theta at the governing edge: P_x (table) x Delta / (V h), Delta / V of the hand model at X+ECC
    _, _, d6 = _hand(STIFF, 1)
    p_x = p_dead + 0.2 * LIVE
    theta = p_x * d6 / H
    (rc05,) = [f for f in report.findings if f.check_id == "RC05"]
    assert rc05.severity == "error" and "the edges govern" in rc05.message
    value = float(rc05.message.split(" (")[1].split(")")[0])
    assert value == pytest.approx(theta, rel=0.01), (value, theta)
    assert "0.2 x case 'Live'" in rc05.message or "0.2 x case 'LIVE'" in rc05.message
    assert "without P-delta" in rc05.message


def _live(session_cls: type, program: str, etabs: bool, problem: bool, tmp_path: Path) -> None:
    before = program_pids(session_cls.IMAGE_NAME)
    model_dir = tmp_path / f"{program}_{'problem' if problem else 'clean'}"
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = session_cls(model_dir=model_dir)
    sess.start(visible=False)
    try:
        m = sess._model
        names = build_and_run(m, model_dir / ("r2b.EDB" if etabs else "r2b.sdb"), etabs, problem)
        res = import_open_results(program, process_id=sess._pid)
        assert res.ok, res.error.message
        project = res.data["project"]
        eqx_case = next(c for c in project.read_report.inventory.analysis_cases if c.name == "EQX")
        assert [(ld.name, ld.scale_factor) for ld in eqx_case.loads] == [("EQX", 1.0)] and eqx_case.p_delta is False
        report = run_results_checks(project)
        if problem:
            _check_problem(m, project, report, etabs, names)
        else:
            assert report.findings == [], [f.message for f in report.findings]
            assert not [n for n in report.not_checked if n.item in ("RC03", "RC04", "RC05")], report.not_checked
    finally:
        sess.close()
        for pid in program_pids(session_cls.IMAGE_NAME) - before:
            kill_process_tree(pid)


@pytest.mark.live
@pytest.mark.parametrize("problem", [True, False], ids=["problem", "clean"])
def test_sap2000_live_rc04_rc05(tmp_path: Path, problem: bool) -> None:
    _live(Sap2000LiveSession, "sap2000", False, problem, tmp_path)


@pytest.mark.live
@pytest.mark.parametrize("problem", [True, False], ids=["problem", "clean"])
def test_etabs_live_rc04_rc05(tmp_path: Path, problem: bool) -> None:
    _live(EtabsLiveSession, "etabs", True, problem, tmp_path)
