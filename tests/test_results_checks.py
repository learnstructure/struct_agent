"""Offline tests of the results checks RC01-RC03 (RESULTS_QUESTIONS_PLAN.md R2).

Each check runs on results built in with the problem and without it, and on each "not checked" path. Expected values
are hand calculations (shown in the comments), never values of the code under test.

Base model (kN, m): a two-story frame, stories 0-3 m and 3-7 m (h_n = 7 m). Auto seismic pattern EQX along X with
R = 8, I_e = 1.25 (Risk Category III), C_d = 5.5, S1 = 0.5, S_DS = 1.0, S_D1 = 0.6, and its linear static case EQX
(loads EQX x 1.0; R2b finds a pattern's results through it). Response spectrum case RSX along
U1 with the ASCE 7-22 design spectrum and SF = g I_e / R = 9.80665 x 1.25 / 8 = 1.5322890625 m/s^2. Base reactions:
EQX 100 kN, RSX 100 kN. Modal case MODAL: UX 0.80 + 0.00 + 0.12 = 0.92, UY 0.00 + 0.78 + 0.14 = 0.92.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from struct_core import (
    BeamElement,
    Metadata,
    ModalResult,
    ModeShape,
    ModelReadReport,
    Node,
    ProgramAnalysisCase,
    ProgramCaseLoad,
    ProgramDesignPreferences,
    ProgramInventory,
    ProgramLoadPattern,
    ProgramMassSource,
    ProgramResponseSpectrumLoad,
    Project,
    ResultsBaseReaction,
    ResultsCaseStatus,
    ResultsNotRead,
    ResultsReadReport,
    ResultsStoryDrift,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent.model_check import run_results_checks

G = 9.80665
SF_REDUCED = G * 1.25 / 8.0  # g I_e / R


def _model() -> StructuralModel:
    zs = (0.0, 3.0, 7.0)
    nodes = [Node(id=f"{i}{k}", x=6.0 * i, y=0.0, z=z) for i in range(2) for k, z in enumerate(zs)]
    cols = [BeamElement(id=f"C{i}{k}", start_node=f"{i}{k}", end_node=f"{i}{k + 1}", section_id="S")
            for i in range(2) for k in range(2)]
    sups = [Support(node_id=f"{i}0", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True) for i in range(2)]
    return StructuralModel(dimension="3D", nodes=nodes, elements=cols, supports=sups)


def _pattern(**kw: Any) -> ProgramLoadPattern:
    values: Dict[str, Any] = dict(
        name="EQX", program_type="Seismic", self_weight_multiplier=0.0, auto_load="ASCE 7-22", sds=1.0, sd1=0.6,
        s1=0.5, seismic_directions=["X", "X+ECC", "X-ECC"], eccentricity_ratio=0.05, r_factor=8.0, omega_0=3.0,
        cd=5.5, importance_factor=1.25, period_option="approximate", period_ct=0.016, period_x=0.9)
    values.update(kw)
    return ProgramLoadPattern(**values)


def _rs_case(name: str = "RSX", loads: Optional[List[ProgramResponseSpectrumLoad]] = None,
             modal_case: Optional[str] = "MODAL", **load_kw: Any) -> ProgramAnalysisCase:
    values: Dict[str, Any] = dict(direction="U1", function="F722", function_type="ASCE 7-22", design_spectrum=True,
                                  scale_factor=SF_REDUCED, coordinate_system="GLOBAL", angle=0.0)
    values.update(load_kw)
    return ProgramAnalysisCase(name=name, case_type="Response Spectrum", modal_case=modal_case,
                               rs_loads=[ProgramResponseSpectrumLoad(**values)] if loads is None else loads)


def _static_case(name: str = "EQX", pattern: str = "EQX", scale_factor: float = 1.0) -> ProgramAnalysisCase:
    """A linear static case of one load pattern (R2b: RC02-RC05 find a pattern's results through its case)."""
    return ProgramAnalysisCase(name=name, case_type="Linear Static", initial_condition="PRESET", p_delta=False,
                               loads=[ProgramCaseLoad(load_type="load_pattern", name=pattern,
                                                      scale_factor=scale_factor)])


def _modes(ux: List[float], uy: List[float]) -> ModalResult:
    return ModalResult(modes=[ModeShape(mode_number=k + 1, period=1.0 / (k + 1), frequency=float(k + 1),
                                        circular_frequency=6.283185 * (k + 1), mass_participation_x=x,
                                        mass_participation_y=y) for k, (x, y) in enumerate(zip(ux, uy))])


# The modal case of the response spectrum cases starts from zero initial conditions, so it uses the default mass
# source MSSSRC1 (CSI Analysis Reference Manual §17.21.3, p. 17-13)
_MODAL_CASE = ProgramAnalysisCase(name="MODAL", case_type="Modal", initial_condition="Zero")
_MASS_SOURCES = [ProgramMassSource(name="MSSSRC1", include_elements=True, include_added_mass=True,
                                   include_loads=False, is_default=True)]


def sap2000_initial_conditions(project: Project) -> None:
    """The cases as SAP2000 states them (the program that reports C_s): InitialCond Zero, so the auto seismic case
    and the modal case use the default mass source."""
    for case in project.read_report.inventory.analysis_cases:
        if case.initial_condition == "PRESET":
            case.initial_condition = "Zero"


def _reaction(name: str, fx: float, step: str = "") -> ResultsBaseReaction:
    return ResultsBaseReaction(name=name, item="analysis_case", step_type=step, step_num=0.0, fx=fx, fy=0.0, fz=0.0,
                               mx=0.0, my=0.0, mz=0.0, point=(0.0, 0.0, 0.0))


def _drift(name: str, story: str, ratio: float, direction: str = "X") -> ResultsStoryDrift:
    return ResultsStoryDrift(name=name, direction=direction, drift_ratio=ratio, source="program", story=story,
                             step_type="Max")


def _project(
    *, patterns: Optional[List[ProgramLoadPattern]] = None, cases: Optional[List[ProgramAnalysisCase]] = None,
    prefs: Optional[ProgramDesignPreferences] = None, reactions: Optional[Dict[str, float]] = None,
    drifts: Optional[List[ResultsStoryDrift]] = None, modal: Optional[ModalResult] = None,
    status: Optional[List[ResultsCaseStatus]] = None, not_read: Optional[List[ResultsNotRead]] = None,
    locked: bool = True, static: Optional[List[ProgramAnalysisCase]] = None,
) -> Project:
    inventory = ProgramInventory(
        load_patterns=[_pattern()] if patterns is None else patterns,
        analysis_cases=[_MODAL_CASE.model_copy()] + ([_rs_case()] if cases is None else cases)
        + ([_static_case()] if static is None else static),
        mass_sources=[ms.model_copy() for ms in _MASS_SOURCES],
        design_preferences=ProgramDesignPreferences(concrete_seismic_design_category="D", concrete_rho=1.0)
        if prefs is None else prefs,
    )
    rr = ResultsReadReport(
        program="ETABS", units="kN, m, C", read_time="2026-11-29T00:00:00+00:00", model_locked=locked,
        case_status=[ResultsCaseStatus(name="MODAL", case_type="Modal", status="finished"),
                     ResultsCaseStatus(name="EQX", case_type="LinearStatic", status="finished"),
                     ResultsCaseStatus(name="RSX", case_type="ResponseSpectrum", status="finished")]
        if status is None else status,
        base_reactions=[_reaction(n, -v if n == "EQX" else v, "Max") for n, v in
                        ({"EQX": 100.0, "RSX": 100.0} if reactions is None else reactions).items()],
        modal={"MODAL": _modes([0.80, 0.00, 0.12], [0.00, 0.78, 0.14])} if modal is None else {"MODAL": modal},
        story_drifts=[_drift("EQX", "Story1", 0.002), _drift("EQX", "Story2", 0.003),
                      _drift("RSX", "Story1", 0.0015), _drift("RSX", "Story2", 0.0025)] if drifts is None else drifts,
        not_read=not_read or [],
    )
    project = Project(units=parse_units("kN, m"), model=_model(), metadata=Metadata())
    project.read_report = ModelReadReport(program="ETABS", units="kN, m, C", inventory=inventory)
    project.results_read_report = rr
    return project


def _run(project: Project, checks: List[str], **kw: Any):
    report = run_results_checks(project, checks, **kw)
    return report.findings, report.not_checked


def test_clean_model_gives_no_finding():
    findings, not_checked = _run(_project(), ["RC01", "RC02", "RC03"])
    assert findings == [] and not_checked == []


# ── RC01 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_rc01_too_few_modes():
    # UX = 0.80 + 0.05 = 0.85 < 0.90 (RSX loads X only, so UY is not judged)
    findings, _ = _run(_project(modal=_modes([0.80, 0.05], [0.0, 0.70])), ["RC01"])
    (f,) = findings
    assert (f.check_id, f.severity, f.objects) == ("RC01", "warning", [("analysis_case", "RSX"), ("analysis_case", "MODAL")])
    assert "with 2 modes," in f.message and "UX = 0.850" in f.message and "below 0.90 in X" in f.message


def test_rc01_not_checked_paths():
    _, nc = _run(_project(cases=[], status=[ResultsCaseStatus(name="MODAL", case_type="Modal", status="finished")]),
                 ["RC01"])
    assert [n.reason for n in nc] == ["The model has no response spectrum case."]
    _, nc = _run(_project(cases=[_rs_case(modal_case=None)]), ["RC01"])
    assert "does not state the modal case of response spectrum case 'RSX'" in nc[0].reason
    not_run = ResultsNotRead(item="analysis_case", name="MODAL", reason_code="case_not_finished", status="not_run")
    project = _project(not_read=[not_run])
    project.results_read_report.modal = {}
    _, nc = _run(project, ["RC01"])
    assert nc[0].reason == "Modal results not read: case 'MODAL' has not been run in the program; it has no results."


# ── RC02 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_rc02_vt_below_v():
    # V = 100, V_t = 80: V/V_t = 1.25; new SF = 1.5322890625 x 1.25 = 1.915361328125
    findings, _ = _run(_project(reactions={"EQX": 100.0, "RSX": 80.0}), ["RC02"])
    (f,) = findings
    assert (f.check_id, f.severity) == ("RC02", "warning")
    assert f.objects == [("analysis_case", "RSX"), ("analysis_case", "EQX")]
    assert "V_t = 80 kN" in f.message and "V = 100 kN" in f.message and "V/V_t = 1.25" in f.message
    assert "= 1.915." in f.message and "approximate period" in f.message
    # the fix as data (MODEL_EDITS_PLAN.md §3), read by propose_fix instead of the message
    fix = f.fix
    assert (fix.fix_kind, fix.case, fix.reference_case, fix.axis) == ("rsa_scale_factor", "RSX", "EQX", "X")
    assert (fix.v, fix.v_t, fix.factor, fix.scale_factor) == (100.0, 80.0, 1.25, SF_REDUCED)
    assert (fix.direction, fix.function, fix.units) == ("U1", "F722", "kN, m, C")


def test_rc02_zero_vt_gives_no_scale_factor():
    # V_t = 1.5e-29 kN against V = 100 kN: the case's modes carry no base shear along X (no factor V/V_t is given)
    findings, _ = _run(_project(reactions={"EQX": 100.0, "RSX": 1.5e-29}), ["RC02"])
    (f,) = findings
    assert "carry no base shear along X" in f.message and "V/V_t" not in f.message
    assert f.fix is None


def test_rc02_user_period_above_cu_ta_is_reported_even_when_vt_reaches_v():
    # h_n = 7 m = 22.9659 ft; T_a = 0.016 x 22.9659^0.9; C_u = 1.4 (S_D1 = 0.6 >= 0.4, Table 12.8-1)
    ta = 0.016 * (7.0 / 0.3048) ** 0.9
    pattern = _pattern(period_option="user", user_period=0.9, period_used=0.9)
    findings, _ = _run(_project(patterns=[pattern]), ["RC02"])
    (f,) = findings
    assert f"{1.4 * ta:.4g} s" in f.message and "exceeds C_u T_a" in f.message and "T used = 0.9 s" in f.message
    assert "§12.9.1.4.1 requires" not in f.message  # V_t = V: no scale factor to give
    assert f.fix is None
    # a user period below C_u T_a with V_t >= V: no finding
    findings, _ = _run(_project(patterns=[_pattern(period_option="user", user_period=0.3)]), ["RC02"])
    assert findings == []


def test_rc02_not_checked_paths():
    # user period without Ct and x (CSI states none for a user period)
    findings, nc = _run(_project(patterns=[_pattern(period_option="user", user_period=0.9, period_ct=None,
                                                    period_x=None)]), ["RC02"])
    assert findings == [] and "the pattern states no C_t, x" in nc[0].reason
    _, nc = _run(_project(patterns=[_pattern(seismic_directions=["Y"])]), ["RC02"])
    assert "no auto seismic pattern along X" in nc[0].reason
    two = [ProgramResponseSpectrumLoad(direction=d, function="F722", scale_factor=1.0) for d in ("U1", "U2")]
    _, nc = _run(_project(cases=[_rs_case(loads=two)]), ["RC02"])
    assert "has 2 loads" in nc[0].reason
    _, nc = _run(_project(cases=[_rs_case(angle=30.0)]), ["RC02"])
    assert "is not along global X or Y" in nc[0].reason
    not_run = ResultsNotRead(item="analysis_case", name="EQX", reason_code="case_not_finished", status="not_run")
    _, nc = _run(_project(reactions={"RSX": 80.0}, not_read=[not_run]), ["RC02"])
    assert nc[0].reason == "V not read: case 'EQX' has not been run in the program; it has no results."


# ── RC03 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_rc03_elf_drift_above_the_limit_and_the_default_row():
    # EQX Story2: 5.5 x 0.004 / 1.25 = 0.0176 > 0.015 (all other structures, Risk Category III)
    project = _project(drifts=[_drift("EQX", "Story1", 0.002), _drift("EQX", "Story2", 0.004)])
    applied: list = []
    findings, _ = _run(project, ["RC03"], defaults_applied=applied)
    (f,) = findings
    assert (f.check_id, f.severity, f.objects) == ("RC03", "error", [("analysis_case", "EQX")])
    assert "Story2 (0.0176)" in f.message and "Story1" not in f.message.split("Design drift ratio C_d")[0]
    assert "Risk Category III by the I_e of ASCE 7-22 Table 1.5-2" in f.message
    assert "row 'all other structures' (the default drift_limit_structure_type" in f.message
    assert [(a.name, a.value, a.applies_to) for a in applied] == [("drift_limit_structure_type", "all_other", "RC03")]
    # the row as given: four stories or less, III -> 0.020 > 0.0176
    findings, _ = _run(project, ["RC03"], drift_limit_structure_type="four_stories_or_less")
    assert findings == []
    with pytest.raises(ValueError, match="not a row of ASCE 7-22 Table 12.12-1"):
        run_results_checks(project, ["RC03"], drift_limit_structure_type="cantilever")


def test_rc03_moment_frame_band_of_12_12_1_1():
    # SDC D, rho = 1.3: Delta_a / rho = 0.015 / 1.3 = 0.011538; EQX Story2 0.0132 lies in the band -> warning;
    # RSX Story2: 5.5 x 0.0025 / 1.25 = 0.011 < 0.011538 -> nothing
    prefs = ProgramDesignPreferences(concrete_seismic_design_category="D", concrete_rho=1.3)
    findings, _ = _run(_project(prefs=prefs), ["RC03"])
    (f,) = findings
    assert (f.severity, f.objects) == ("warning", [("analysis_case", "EQX")])
    assert "Story2 (0.0132)" in f.message and "Delta_a / (rho h_sx) = 0.01154" in f.message
    assert "only of moment frames" in f.message
    # SDC C (stated): §12.12.1.1 does not apply
    prefs_c = ProgramDesignPreferences(concrete_seismic_design_category="C", concrete_rho=1.3)
    assert _run(_project(prefs=prefs_c), ["RC03"]) == ([], [])
    # no stated SDC: §11.6 from S_DS = 1.0, S_D1 = 0.6 (Risk Category III) gives D
    findings, _ = _run(_project(prefs=ProgramDesignPreferences(concrete_rho=1.3)), ["RC03"])
    assert len(findings) == 1 and "SDC D (§11.6 from S_DS" in findings[0].message


def test_rc03_response_spectrum_drift_brought_to_scale():
    # SF = g (unreduced): drifts x g I_e / (R SF) = 1.25 / 8 = 0.15625; RSX Story2 0.096 x 0.15625 = 0.015 ->
    # 5.5 x 0.015 / 1.25 = 0.066 > 0.015
    project = _project(cases=[_rs_case(scale_factor=G)],
                       drifts=[_drift("EQX", "Story1", 0.002), _drift("RSX", "Story2", 0.096)])
    findings, _ = _run(project, ["RC03"])
    (f,) = findings
    assert f.objects == [("analysis_case", "RSX")] and "Story2 (0.066)" in f.message and "= 0.1562 for" in f.message


def test_rc03_drift_scaling_of_12_9_1_4_2():
    # S1 = 0.65 >= 0.6: C_s (Eq. 12.8-7) = 0.5 x 0.65 / (8 / 1.25) = 0.05078125; W = V / C_s,used = 100 / 0.1 = 1000;
    # C_s W = 50.78125 > V_t = 40 -> factor 1.26953125. RSX Story2 0.003: 5.5 x 0.003 x 1.26953125 / 1.25 = 0.016758
    project = _project(patterns=[_pattern(s1=0.65, cs_used=0.1)], reactions={"EQX": 100.0, "RSX": 40.0},
                       drifts=[_drift("EQX", "Story1", 0.002), _drift("RSX", "Story2", 0.003)])
    sap2000_initial_conditions(project)
    findings, _ = _run(project, ["RC03"])
    (f,) = findings
    assert "Story2 (0.01676)" in f.message and "factor 1.27" in f.message
    assert "case 'EQX' uses mass source 'MSSSRC1' of modal case 'MODAL' (the default mass source" in f.message
    # 0.0025: 5.5 x 0.0025 x 1.26953125 / 1.25 = 0.013966 < 0.015
    project.results_read_report.story_drifts[1] = _drift("RSX", "Story2", 0.0025)
    assert _run(project, ["RC03"])[0] == []


def test_rc03_not_checked_paths():
    nc = _run(_project(cases=[_rs_case(function_type="USER", design_spectrum=False)]), ["RC03"])[1]
    assert "type (USER) is not the ASCE 7-22 horizontal design spectrum" in nc[0].reason
    nc = _run(_project(patterns=[_pattern(s1=None)]), ["RC03"])[1]
    assert nc[0].objects == [("analysis_case", "RSX")] and "states no S1" in nc[0].reason
    project = _project(patterns=[_pattern(s1=0.65)])
    project.read_report.inventory.mass_sources = []
    nc = _run(project, ["RC03"])[1]
    # no C_s reported (ETABS) and no default mass source stated: W from the masses is not known (R2b)
    assert "S1 = 0.65 >= 0.6" in nc[0].reason and "no default mass source" in nc[0].reason
    nc = _run(_project(patterns=[_pattern(importance_factor=1.1)], cases=[]), ["RC03"])[1]
    assert "not a value of ASCE 7-22 Table 1.5-2" in nc[0].reason
    # results read, but the program gives no drift rows along X (a case with no response along X)
    nc = _run(_project(drifts=[_drift("EQX", "Story1", 0.002)]), ["RC03"])[1]
    assert nc[0].reason == "The program reports no story drifts of 'RSX' along X, although its results were read."
    envelope = ResultsNotRead(item="story_drifts", name="RSX", reason_code="drift_of_envelope")
    project = _project(not_read=[envelope], drifts=[_drift("EQX", "Story1", 0.002)])
    nc = _run(project, ["RC03"])[1]
    assert nc[0].reason == envelope.reason()[0].upper() + envelope.reason()[1:]  # the reason ends with one period
    # SDC D stated without rho: the Delta_a check runs, §12.12.1.1 is not checked
    findings, nc = _run(_project(prefs=ProgramDesignPreferences(concrete_seismic_design_category="D")), ["RC03"])
    assert findings == [] and all("§12.12.1.1" in n.reason and "states no values of rho" not in n.reason
                                  and "no rho" in n.reason for n in nc) and len(nc) == 2


def test_unlocked_model_checks_nothing():
    findings, nc = _run(_project(locked=False), ["RC01", "RC02", "RC03"])
    assert findings == [] and [n.item for n in nc] == ["RC01", "RC02", "RC03"]
    assert all("model is unlocked" in n.reason for n in nc)
    with pytest.raises(ValueError, match="Unknown results check"):
        run_results_checks(_project(), ["RC09"])
