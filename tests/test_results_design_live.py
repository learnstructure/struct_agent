"""
Live acceptance tests of RC06 (RESULTS_QUESTIONS_PLAN.md R3). Run with ``pytest --csi``.

A one-story concrete frame (kN, m) of three columns at x = 0, 6, 12 m, 3.5 m high, and two beams 0.3 m x 0.5 m between
their tops, is built, analysed, and designed (ACI 318-19) in SAP2000 27 and ETABS 23 by raw API calls in the test,
never by the ecosystem. Only the test runs the design. Columns C1 and C2 are 0.4 m x 0.4 m. Column C3 is 0.2 m x 0.2 m
and carries a dead load of 3000 kN at its top, so 1.4 D = 4200 kN exceeds its axial capacity (about
0.65 x 0.8 x (0.85 x 30000 x 0.04) = 530 kN for the plain section): the program reports a design error for it.

Expected values come from the program: its concrete design display tables (SAP2000 'Concrete Design 1 - Column
Summary Data - ACI 318-19' and '... 2 - Beam Summary Data ...'; ETABS 'Concrete Column Design Summary - ACI 318-19' and
'Concrete Beam Design Summary - ACI 318-19'), compared within the rounding of each displayed number. RC06 names C3
with the program's message and numbers, and gives nothing for the other members.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from struct_agent import import_open_results
from struct_agent.model_check import run_results_checks
from struct_link.backends.csi.com import check, kill_process_tree, program_pids
from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

from test_results_read_live import compare, display_tolerance

H = 3.5
X = (0.0, 6.0, 12.0)
DEAD_C3 = 3000.0      # dead load at the top of C3 [kN]
BEAM_LOAD = 20.0      # uniform dead load on the beams [kN/m]
CODE = "ACI 318-19"   # SAP2000 27.1.0 DesignConcrete.SetCode refuses 'ACI 318-25' (probe of 29 November 2026)

# Display table fields: (SAP2000, ETABS)
_TABLES = {"column": ("Concrete Design 1 - Column Summary Data - ACI 318-19", "Concrete Column Design Summary - ACI 318-19"),
           "beam": ("Concrete Design 2 - Beam Summary Data - ACI 318-19", "Concrete Beam Design Summary - ACI 318-19")}
_FRAME = ("Frame", "UniqueName")
_LOCATION = ("Location", "Station")
# quantity -> ((SAP2000 combination, value), (ETABS combination, value)) fields
_FIELDS: Dict[str, Dict[str, Tuple[Tuple[str, str], Tuple[str, str]]]] = {
    "column": {"pmm_area": (("PMMCombo", "PMMArea"), ("PMMCombo", "As")),
               "shear_area_major": (("VMajCombo", "VMajRebar"), ("VMajCombo", "VMajRebar")),
               "shear_area_minor": (("VMinCombo", "VMinRebar"), ("VMinCombo", "VMinRebar"))},
    "beam": {"top_flexure_area": (("FTopCombo", "FTopArea"), ("AsTopCombo", "AsTop")),
             "bottom_flexure_area": (("FBotCombo", "FBotArea"), ("AsBotCombo", "AsBot")),
             "shear_area_major": (("VCombo", "VRebar"), ("VCombo", "VRebar")),
             "torsion_longitudinal_area": (("TLngCombo", "TLngArea"), ("TLngCombo", "TLngRebar")),
             "torsion_transverse_area": (("TTrnCombo", "TTrnRebar"), ("TTrnCombo", "TTrnRebar"))},
}
_NO_MESSAGE = ("No Messages", "No Message")   # the tables' text where the API returns an empty message


def _obj(out: Any) -> str:
    return str(out[-1] if isinstance(out, (list, tuple)) else out)


def _materials(m: Any, etabs: bool) -> Tuple[str, str]:
    check(m.PropMaterial.SetMaterial("C30", 2), "SetMaterial(C30)")
    check(m.PropMaterial.SetMPIsotropic("C30", 25e6, 0.2, 0.0), "SetMPIsotropic(C30)")
    check(m.PropMaterial.SetWeightAndMass("C30", 1, 24.0), "SetWeightAndMass(C30)")
    if etabs:
        check(m.PropMaterial.SetOConcrete_1("C30", 30000.0, False, 0.0, 1, 2, 0.002, 0.005, -0.1), "SetOConcrete_1")
    else:
        check(m.PropMaterial.SetOConcrete_2("C30", 30000.0, 30000.0, False, 0.0, 1, 2, 0.002, 0.005, -0.1),
              "SetOConcrete_2")
    check(m.PropMaterial.SetMaterial("R420", 6), "SetMaterial(R420)")
    check(m.PropMaterial.SetMPUniaxial("R420", 200e6, 1.17e-5), "SetMPUniaxial(R420)")
    check(m.PropMaterial.SetORebar_1("R420", 420000.0, 620000.0, 420000.0, 620000.0, 1, 1, 0.01, 0.09, -0.1, False),
          "SetORebar_1(R420)")
    bars = list(check(m.PropRebar.GetNameList(0, []), "PropRebar.GetNameList")[1] or ())
    return next(b for b in ("20", "20M", "#6") if b in bars), next(b for b in ("10", "10M", "#3") if b in bars)


def build_analyse_and_design(m: Any, path: Path, etabs: bool) -> Dict[str, str]:
    """The frame of the module notes, analysed and designed; returns label -> program frame name."""
    check(m.InitializeNewModel(6), "InitializeNewModel(kN, m)")
    check(m.File.NewBlank(), "File.NewBlank")
    if etabs:
        check(m.Story.SetStories_2(0.0, 1, ["Story1"], [H], [True], ["None"], [False], [0.0], [0]), "SetStories_2")
    long_bar, tie = _materials(m, etabs)
    for name, b in (("COL40", 0.4), ("COL20", 0.2)):
        check(m.PropFrame.SetRectangle(name, "C30", b, b), f"SetRectangle({name})")
        check(m.PropFrame.SetRebarColumn(name, "R420", "R420", 1, 1, 0.04, 0, 3, 3, long_bar, tie, 0.15, 2, 2, True),
              f"SetRebarColumn({name})")
    check(m.PropFrame.SetRectangle("B3050", "C30", 0.5, 0.3), "SetRectangle(B3050)")
    check(m.PropFrame.SetRebarBeam("B3050", "R420", "R420", 0.06, 0.06, 0.0, 0.0, 0.0, 0.0), "SetRebarBeam")
    base, top = [], []
    for z, joints in ((0.0, base), (H, top)):
        for c, x in enumerate(X, start=1):
            joints.append(_obj(check(m.PointObj.AddCartesian(x, 0.0, z, "", f"N{int(z > 0)}{c}", "Global", True),
                                     "AddCartesian")))
    for j in base:
        check(m.PointObj.SetRestraint(j, [True] * 6), "SetRestraint")
    frames = {}
    for c, sec in enumerate(("COL40", "COL40", "COL20")):
        frames[f"C{c + 1}"] = _obj(check(m.FrameObj.AddByPoint(base[c], top[c], "", sec, f"C{c + 1}"), "column"))
    for b in range(2):
        frames[f"B{b + 1}"] = _obj(check(m.FrameObj.AddByPoint(top[b], top[b + 1], "", "B3050", f"B{b + 1}"), "beam"))
    dead = "Dead" if etabs else "DEAD"
    check(m.PointObj.SetLoadForce(top[2], dead, [0, 0, -DEAD_C3, 0, 0, 0], False, "Global"), "SetLoadForce")
    for b in ("B1", "B2"):
        check(m.FrameObj.SetLoadDistributed(frames[b], dead, 1, 10, 0, 1, BEAM_LOAD, BEAM_LOAD, "Global", True, True),
              "SetLoadDistributed")
    check(m.File.Save(str(path)), "File.Save")
    check(m.Analyze.RunAnalysis(), "Analyze.RunAnalysis")
    check(m.DesignConcrete.SetCode(CODE), "DesignConcrete.SetCode")
    check(m.DesignConcrete.StartDesign(), "DesignConcrete.StartDesign")   # only the test runs the design
    assert m.DesignConcrete.GetResultsAvailable() is True
    if etabs:  # ETABS 23.3.2 numbers the frames ('1' to '5'): the unique name of each label
        names = check(m.FrameObj.GetNameList(0, []), "FrameObj.GetNameList")[1]
        return {check(m.FrameObj.GetLabelFromName(n, "", ""), "GetLabelFromName")[0]: str(n) for n in names}
    return frames


def _table(m: Any, key: str) -> List[Dict[str, Any]]:
    _, _, fields, n, data = check(m.DatabaseTables.GetTableForDisplayArray(key, [], "All", 0, [], 0, []), key)
    fields = [str(f) for f in fields]
    return [dict(zip(fields, data[i * len(fields):(i + 1) * len(fields)])) for i in range(int(n))]


def _table_row(rows: List[Dict[str, Any]], etabs: bool, frame: str, location: float) -> Dict[str, Any]:
    frame_f, loc_f = _FRAME[etabs], _LOCATION[etabs]
    # the nearest station ('0' is displayed without decimals, so its rounding alone does not single it out)
    row = min((r for r in rows if str(r[frame_f]) == frame), key=lambda r: abs(float(r[loc_f]) - location))
    assert abs(float(row[loc_f]) - location) <= display_tolerance(str(row[loc_f])) * (1.0 + 1e-9), (frame, location)
    return row


def compare_with_design_tables(m: Any, rr: Any, etabs: bool) -> Dict[str, Dict[str, Tuple[float, str]]]:
    """Every stored beam and column row against the program's display table; returns, per frame, the largest table
    value of each quantity with its combination."""
    largest: Dict[str, Dict[str, Tuple[float, str]]] = {}
    for design_type, keys in _TABLES.items():
        rows = _table(m, keys[etabs])
        stored = [r for r in rr.concrete_design if r.design_type == design_type]
        assert len(stored) == len(rows) > 0, (design_type, len(stored), len(rows))
        for r in stored:
            t = _table_row(rows, etabs, r.frame_id, r.location)
            assert t["DesignSect"] == r.section
            values = {v.quantity: v for v in r.values}
            for quantity, fields in _FIELDS[design_type].items():
                combo_f, value_f = fields[etabs]
                assert values[quantity].combination == t[combo_f], (r.frame_id, quantity)
                compare(f"{r.frame_id} {quantity}", values[quantity].value, str(t[value_f]))
                best = largest.setdefault(r.frame_id, {})
                if quantity not in best or float(t[value_f]) > best[quantity][0]:
                    best[quantity] = (float(t[value_f]), t[combo_f])
            for api_text, table_text in ((r.error_text, t["ErrMsg"]), (r.warning_text, t["WarnMsg"])):
                assert table_text in _NO_MESSAGE if api_text == "" else table_text in api_text
    return largest


def _live(session_cls: type, program: str, etabs: bool, tmp_path: Path) -> None:
    before = program_pids(session_cls.IMAGE_NAME)
    model_dir = tmp_path / program
    model_dir.mkdir(parents=True, exist_ok=True)
    sess = session_cls(model_dir=model_dir)
    sess.start(visible=False)
    try:
        m = sess._model
        frames = build_analyse_and_design(m, model_dir / ("r3.EDB" if etabs else "r3.sdb"), etabs)
        res = import_open_results(program, process_id=sess._pid)
        assert res.ok, res.error.message
        project = res.data["project"]
        rr = project.results_read_report
        assert rr.concrete_design_code == CODE and res.data["results"]["concrete_design_code"] == CODE
        assert not [e for e in rr.not_read if e.item == "concrete_design"]
        # the read changed nothing: still locked, the design still current
        assert m.GetModelIsLocked() and m.DesignConcrete.GetResultsAvailable() is True
        # A1: the mass source of the modal case as each program states it
        modal = next(c for c in project.read_report.inventory.analysis_cases if c.name in ("MODAL", "Modal"))
        assert (modal.mass_source, modal.initial_condition) == (("MsSrc1", "PRESET") if etabs else (None, "Zero"))

        largest = compare_with_design_tables(m, rr, etabs)
        report = run_results_checks(project, ["RC06"])
        assert report.not_checked == [], [n.reason for n in report.not_checked]
        (f,) = report.findings          # C3 only: nothing for C1, C2, B1, B2
        c3 = [r for r in rr.concrete_design if r.frame_id == frames["C3"] and r.design_type == "column"]
        assert f.severity == "error" and f.objects == [("frame", frames["C3"])]
        assert f.clause == f"{CODE} ({'ETABS' if etabs else 'SAP2000'} concrete frame design)"
        label = f"C3 at Story1 (unique name {frames['C3']})" if etabs else "C3"
        assert f"for 1 column of section 'COL20': {label} (" in f.message
        assert c3[0].error_text and f'reports the error "{c3[0].error_text}"' in f.message
        for quantity, text in (("pmm_area", "PMM steel"), ("shear_area_major", "major shear steel"),
                               ("shear_area_minor", "minor shear steel")):
            value, combo = largest[frames["C3"]][quantity]
            unit = "m2" if quantity == "pmm_area" else "m2/m"
            assert f"{text} {value:.4g} {unit} ({combo})" in f.message, (quantity, f.message)
    finally:
        sess.close()
        for pid in program_pids(session_cls.IMAGE_NAME) - before:
            kill_process_tree(pid)


@pytest.mark.live
def test_sap2000_live_concrete_design_rc06(tmp_path: Path) -> None:
    _live(Sap2000LiveSession, "sap2000", False, tmp_path)


@pytest.mark.live
def test_etabs_live_concrete_design_rc06(tmp_path: Path) -> None:
    _live(EtabsLiveSession, "etabs", True, tmp_path)
