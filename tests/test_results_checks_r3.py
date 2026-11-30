"""Offline tests of RESULTS_QUESTIONS_PLAN.md R3: RC06 (the program's concrete frame design results) and the two
follow-ups of the R2b review (W of §12.9.1.4.2 from the mass source of the modal case; the RC04 reason without a
diaphragm).

Expected values are hand-written program rows and hand calculations in the comments, never values of the code under
test. The base project is that of ``test_results_checks`` (kN, m; EQX: R = 8, I_e = 1.25; RSX at g I_e / R).
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import pytest

from struct_core import (
    ProgramAnalysisCase,
    ProgramMassSource,
    ProgramObjectLabel,
    ResultsConcreteDesign,
    ResultsDesignValue,
    ResultsJointMass,
    ResultsNotRead,
)

from test_results_checks import G, _drift, _pattern, _project, _rs_case, _run, sap2000_initial_conditions
from test_results_checks_r2b import _stability_project

_EULER = "Column factored axial load exceeds Euler Force"


def _row(frame: str, design_type: str, section: str, values: Sequence[Tuple[str, str, float]], error: str = "",
         warning: str = "", option: Optional[str] = None, story: Optional[str] = None) -> ResultsConcreteDesign:
    label = ProgramObjectLabel(label=frame, story=story, unique_name=f"u{frame}" if story else None)
    return ResultsConcreteDesign(
        frame_id=frame, label=label, design_type=design_type, section=section,
        location=None if design_type == "joint" else 0.0, design_option=option, error_text=error, warning_text=warning,
        values=[ResultsDesignValue(quantity=q, combination=c, value=v) for q, c, v in values])


def _column(frame: str, pmm: Tuple[str, str, float], error: str = "", warning: str = "",
            option: str = "check", section: str = "COL20") -> ResultsConcreteDesign:
    return _row(frame, "column", section, [pmm, ("shear_area_major", "DCON3", 1.1e-4), ("shear_area_minor", "DCON3", 0.0)],
                error=error, warning=warning, option=option)


def _design_rows() -> List[ResultsConcreteDesign]:
    beam = [("top_flexure_area", "DCON1", 4.33e-4), ("bottom_flexure_area", "DCON1 (Sp)", 4.33e-4),
            ("shear_area_major", "DCON1", 2.5e-4)]
    return [
        _row("B1", "beam", "B3050", beam), _row("B1", "beam", "B3050", beam),                 # clean
        _row("B2", "beam", "B3050", beam), _row("B2", "beam", "B3050", beam, warning="Beam warning W1"),
        _column("C1", ("pmm_area", "DCON1", 1.6e-3), option="design", section="COL40"),       # clean
        _column("C3", ("pmm_area", "DCON1", 0.0), error=_EULER, option="design"),
        _column("C3", ("pmm_area", "DCON1", 0.0), error=_EULER, option="design"),
        _column("C4", ("pmm_ratio", "DCON3", 1.25)), _column("C4", ("pmm_ratio", "DCON1", 0.8)),  # ratio above 1.0
        _column("C5", ("pmm_ratio", "DCON2", 0.95), warning="Column warning W2"),
        _column("C6", ("pmm_ratio", "DCON2", 0.5), error=_EULER, warning="Column warning W2"),
        # beam/column capacity ratio 1.4 is reported, not judged at 1.0 (its definitions conflict)
        _row("C1", "joint", "COL40", [("joint_shear_ratio_major", "DCON1", 0.61),
                                      ("beam_column_capacity_ratio_major", "DCON1", 1.4)]),
    ]


def _design_project(rows: Optional[List[ResultsConcreteDesign]] = None, code: Optional[str] = "ACI 318-19",
                    program: str = "SAP2000", locked: bool = True):
    project = _project(locked=locked)
    rr = project.results_read_report
    rr.program, rr.concrete_design_code = program, code
    rr.concrete_design = _design_rows() if rows is None else rows
    return project


# ── RC06 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_rc06_errors_ratios_and_warnings_grouped_by_section_and_text():
    findings, not_checked = _run(_design_project(), ["RC06"])
    assert not_checked == []
    assert [(f.severity, f.objects) for f in findings] == [
        ("error", [("frame", "C4")]),                         # PMM ratio 1.25 > 1.0
        ("error", [("frame", "C3"), ("frame", "C6")]),         # the program's error text
        ("warning", [("frame", "B2")]),
        ("warning", [("frame", "C5")]),                        # C6 has an error: no warning
    ]
    ratio, text, beam, column = findings
    assert all(f.clause == "ACI 318-19 (SAP2000 concrete frame design)" for f in findings)
    assert ratio.message.startswith(
        "SAP2000 concrete column design to ACI 318-19 reports a PMM ratio above 1.0 for 1 column of section 'COL20': "
        "C4 (PMM ratio 1.25 (DCON3); major shear steel 0.00011 m2/m (DCON3); minor shear steel 0 m2/m (DCON3)).")
    assert text.message.startswith(
        f"SAP2000 concrete column design to ACI 318-19 reports the error \"{_EULER}\" for 2 columns of section "
        "'COL20': C3 (PMM steel 0 m2 (DCON1); major shear steel 0.00011 m2/m (DCON3); minor shear steel 0 m2/m "
        "(DCON3)); C6 (PMM ratio 0.5 (DCON2);")
    assert ("reports the warning \"Beam warning W1\" for 1 beam of section 'B3050': B2 (top flexural steel "
            "0.000433 m2 (DCON1); bottom flexural steel 0.000433 m2 (DCON1 (Sp)); major shear steel 0.00025 m2/m "
            "(DCON1))") in beam.message
    assert "reports the warning \"Column warning W2\" for 1 column of section 'COL20': C5 (PMM ratio 0.95" in column.message


def test_rc06_clean_design_gives_nothing():
    rows = [r for r in _design_rows() if r.frame_id in ("B1", "C1")]
    assert _run(_design_project(rows), ["RC06"]) == ([], [])


def test_rc06_names_etabs_members_by_label_and_story_and_lists_many_members():
    rows = [_column(f"C{i}", ("pmm_area", "DConS1", 0.0), error=_EULER, option="design") for i in range(1, 13)]
    rows = [r.model_copy(update={"label": ProgramObjectLabel(label=r.frame_id, story="Story1", unique_name=str(i))})
            for i, r in enumerate(rows, start=1)]
    (f,), _ = _run(_design_project(rows, program="ETABS"), ["RC06"])
    assert len(f.objects) == 12 and "for 12 columns of section 'COL20'" in f.message
    assert "C1 at Story1 (unique name 1) (PMM steel 0 m2 (DConS1)" in f.message
    assert "C10 at Story1 (unique name 10)" in f.message and "C11 at Story1" not in f.message
    assert "; and 2 more." in f.message


def test_rc06_design_not_run_and_unlocked_model():
    project = _design_project(rows=[], code=None)
    project.results_read_report.not_read = [ResultsNotRead(item="concrete_design", name="concrete frame design",
                                                           reason_code="design_not_run")]
    findings, (nc,) = _run(project, ["RC06"])
    assert findings == [] and nc.item == "RC06"
    assert nc.reason == ("Concrete frame design: not read, because concrete design has not been run in the program "
                         "(DesignConcrete.GetResultsAvailable is False). The assistant never runs a design.")
    findings, (nc,) = _run(_design_project(locked=False), ["RC06"])
    assert findings == [] and "the model is unlocked" in nc.reason


def test_rc06_failed_summary_call_is_listed_with_the_findings_of_the_rest():
    project = _design_project()
    project.results_read_report.not_read = [ResultsNotRead(
        item="concrete_design", name="concrete joint design", reason_code="design_summary_failed",
        call="DesignConcrete.GetSummaryResultsJoint", return_code=3)]
    findings, (nc,) = _run(project, ["RC06"])
    assert len(findings) == 4
    assert nc.reason == ("Concrete joint design: not read, because the program call "
                         "DesignConcrete.GetSummaryResultsJoint returned code 3.")


@pytest.mark.parametrize("code, runs, text", [
    ("ACI 318-19", True, None),
    ("ACI 318-25", True, None),
    ("ACI 318-14", False, "The SAP2000 concrete frame design (DesignConcrete.GetCode) uses ACI 318-14; the ecosystem "
                          "checks ACI 318-19 or ACI 318-25 only."),
    ("Eurocode 2-2004", False, "states the code label 'Eurocode 2-2004', which is not classified"),
    ("", True, " The model states no concrete design code for the SAP2000 concrete frame design "
               "(DesignConcrete.GetCode); checked against ACI 318-25."),
])
def test_rc06_code_gate(code: str, runs: bool, text: Optional[str]):
    findings, not_checked = _run(_design_project(code=code), ["RC06"])
    if not runs:
        assert findings == [] and text in not_checked[0].reason
        return
    assert len(findings) == 4 and not_checked == []
    if text is not None:
        assert all(f.message.endswith(text) for f in findings)


def test_rc06_model_without_concrete_frames():
    (nc,) = _run(_design_project(rows=[]), ["RC06"])[1]
    assert nc.reason == "The SAP2000 concrete frame design results hold no concrete beam, column, or joint."


# ── A1: W of §12.9.1.4.2 from the mass source of the modal case ────────────────────────────────────────────────────

def _w_project(modal: ProgramAnalysisCase, extra_cases: Sequence[ProgramAnalysisCase] = ()):
    """S1 = 0.65; RSX V_t = 20 kN at g I_e / R (scale 1). Masses along X of the free joints '02' and '12':
    MSSSRC1 35 + 35 = 70 t, MS2 60 + 40 = 100 t."""
    project = _project(patterns=[_pattern(s1=0.65)], reactions={"EQX": 100.0, "RSX": 20.0},
                       drifts=[_drift("EQX", "Story1", 0.001), _drift("RSX", "Story2", 0.002)])
    inv = project.read_report.inventory
    inv.analysis_cases = [modal] + [c for c in inv.analysis_cases if c.name != "MODAL"] + list(extra_cases)
    inv.mass_sources.append(ProgramMassSource(name="MS2", include_elements=True, include_added_mass=True,
                                              include_loads=True, is_default=False))
    project.results_read_report.joint_masses = [
        ResultsJointMass(joint_id=j, mass_source=s, u1=m, u2=m, u3=0.0)
        for j, s, m in (("02", "MSSSRC1", 35.0), ("12", "MSSSRC1", 35.0), ("02", "MS2", 60.0), ("12", "MS2", 40.0))]
    return project


def _factor(mass: float) -> float:
    """§12.9.1.4.2: C_s (Eq. 12.8-7) = 0.5 x 0.65 / (8 / 1.25) = 0.05078125; factor C_s g m / V_t."""
    return 0.5 * 0.65 / (8 / 1.25) * G * mass / 20.0


def test_w_from_the_mass_source_the_modal_case_states():
    # ETABS states the modal case's mass source in 'Modal Case Definitions - Eigen': MS2 -> W = 9.80665 x 100
    # = 980.665 kN, factor 2.489973; RSX Story2: 5.5 x 0.002 x 2.489973 / 1.25 = 0.021912 > 0.015
    modal = ProgramAnalysisCase(name="MODAL", case_type="Modal - Eigen", initial_condition="PRESET", mass_source="MS2")
    (f,) = _run(_w_project(modal), ["RC03"])[0]
    assert f"Story2 ({5.5 * 0.002 * _factor(100.0) / 1.25:.4g})" in f.message
    assert f"W = g m = 9.807 x 100 = {G * 100.0:.4g}" in f.message
    assert "of mass source 'MS2' of modal case 'MODAL' (the mass source the program states for case 'MODAL')" in f.message


def test_w_from_the_mass_source_of_the_nonlinear_case_the_modal_case_starts_from():
    # SAP2000: MODAL uses the stiffness of NLDEAD, which states MS2 (CSI Analysis Reference Manual §17.21.3)
    modal = ProgramAnalysisCase(name="MODAL", case_type="LinModal", initial_condition="NLDEAD")
    nl = ProgramAnalysisCase(name="NLDEAD", case_type="NonStatic", initial_condition="Zero", mass_source="MS2")
    project = _w_project(modal, [nl])
    (f,) = _run(project, ["RC03"])[0]
    assert f"Story2 ({5.5 * 0.002 * _factor(100.0) / 1.25:.4g})" in f.message
    assert "(case 'MODAL' uses the stiffness of case 'NLDEAD')" in f.message
    # C_s reported (SAP2000), but EQX (InitialCond Zero) uses the default MSSSRC1, not MS2: V / C_s is not the W of
    # the modal mass, so W comes from the masses of MS2
    project.read_report.inventory.load_patterns[0].cs_used = 0.1
    sap2000_initial_conditions(project)
    (f,) = _run(project, ["RC03"])[0]
    assert "W = V / C_s" not in f.message and f"W = g m = 9.807 x 100 = {G * 100.0:.4g}" in f.message


@pytest.mark.parametrize("modal, text", [
    (ProgramAnalysisCase(name="MODAL", case_type="Modal", initial_condition="Zero", mass_source="MS3"),
     "modal case 'MODAL' uses mass source 'MS3' (the mass source the program states for case 'MODAL'), which is not "
     "among the mass sources read"),
    (ProgramAnalysisCase(name="MODAL", case_type="Modal - Eigen", initial_condition="PRESET"),
     "the mass source of modal case 'MODAL' is not known: case 'MODAL' states no mass source and starts from the "
     "preset P-delta stiffness (INITCOND PRESET)"),
    (ProgramAnalysisCase(name="MODAL", case_type="LinModal", initial_condition="NL1"),
     "the mass source of modal case 'MODAL' is not known: case 'NL1' is not among the analysis cases read (case "
     "'MODAL' uses the stiffness of case 'NL1')"),
])
def test_w_not_checked_where_the_mass_source_of_the_modal_case_is_not_held(modal: ProgramAnalysisCase, text: str):
    (nc,) = _run(_w_project(modal), ["RC03"])[1]
    assert nc.objects == [("analysis_case", "RSX")] and "§12.9.1.4.2 needs W: " + text in nc.reason


def test_w_not_checked_without_masses_of_the_modal_mass_source_or_a_modal_case():
    modal = ProgramAnalysisCase(name="MODAL", case_type="Modal", initial_condition="Zero", mass_source="MS2")
    project = _w_project(modal)
    project.results_read_report.joint_masses = [m for m in project.results_read_report.joint_masses
                                                if m.mass_source != "MS2"]
    (nc,) = _run(project, ["RC03"])[1]
    assert "the program reports no assembled joint masses of mass source 'MS2' of modal case 'MODAL'" in nc.reason
    project = _w_project(modal)
    project.read_report.inventory.analysis_cases = [
        _rs_case(modal_case=None) if c.name == "RSX" else c for c in project.read_report.inventory.analysis_cases]
    (nc,) = _run(project, ["RC03"])[1]
    assert "response spectrum case 'RSX' states no modal case" in nc.reason


# ── A2: RC04 without a stated diaphragm ────────────────────────────────────────────────────────────────────────────

def test_rc04_reason_names_the_missing_diaphragm_assignment():
    project = _stability_project()
    project.read_report.inventory.diaphragms = []
    (nc,) = _run(project, ["RC04"])[1]
    assert "(the model defines no diaphragm)" in nc.reason
    assert ("To get this check, assign a rigid or semirigid diaphragm at the story levels: to the joints or floor "
            "areas of each story") in nc.reason
    project = _stability_project()
    project.read_report.inventory.diaphragms[0].assignment_count = 0
    (nc,) = _run(project, ["RC04"])[1]
    assert "(the model assigns none of its diaphragms ('D1') to joints or areas)" in nc.reason
