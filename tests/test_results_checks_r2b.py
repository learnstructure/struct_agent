"""Offline tests of RESULTS_QUESTIONS_PLAN.md R2b: the code gate (§7 Q4), the linear static case of an auto seismic
pattern, W of §12.9.1.4.2 from the program's masses, RC04 (torsional irregularity), RC05 (stability coefficient), and
the SAP2000 story forces and edge drifts computed from the program's results.

Expected values are hand calculations shown in the comments, never values of the code under test. The base project is
that of ``test_results_checks`` (kN, m; stories 0-3 m and 3-7 m; EQX: R = 8, Omega_0 = 3, I_e = 1.25, S1 = 0.5).
The stability project adds gravity patterns DEAD (Dead), LIVE (Live, uniform area load 2.4 kN/m2 = 50.1 psf), ROOF
(Roof Live), with story forces at the top of each story:

    case   Story1 P   Story2 P   EQX V_x: Story1 100 kN, Story2 60 kN; EQX drift ratios 0.01 and 0.0072
    DEAD   2000       1000
    LIVE    400        200      P_x = 1.0 D + 0.5 x 0.4 L_0 (§12.8.6.1): Story1 2080, Story2 1040 kN
    ROOF     50         50      (left out)

With C_d = 3 and beta = 1: theta_max = 0.5 / 3 = 0.16667 (Eq. 12.8-19). theta (Eq. 12.8-18): Story1
2080 x 0.01 / 100 = 0.208 > theta_max (error); Story2 1040 x 0.0072 / 60 = 0.1248 in (0.10, theta_max] (info).
"""

from __future__ import annotations

from typing import Dict, List, Optional

import pytest

from struct_core import (
    AnalysisResult,
    AreaLoad,
    BeamElement,
    DroppedItem,
    LoadPattern,
    Node,
    NodeDisplacement,
    NodeResult,
    PointLoad,
    ProgramDesignPreferences,
    ProgramDiaphragm,
    ProgramLoadPattern,
    ProgramMassSource,
    Project,
    ResultsCaseStatus,
    ResultsColumnEndForce,
    ResultsDiaphragmDisplacement,
    ResultsJointMass,
    ResultsMaxAvgDrift,
    ResultsStoryForce,
    Story,
    StructuralModel,
    Support,
)
from struct_agent.model_check import check_mc06, check_mc08, check_mc09, check_mc10, run_results_checks
from struct_agent.model_check.codes import NO_CODE, UNCLASSIFIED, code_key
from struct_agent.model_check.results_story_computed import computed_max_avg_drifts, computed_story_forces

from test_model_check_rules import _clean_3d_project
from test_results_checks import (
    G, _drift, _modes, _pattern, _project, _rs_case, _run, _static_case, sap2000_initial_conditions,
)

# ── builders ──────────────────────────────────────────────────────────────────────────────────────────────────────

_STATUS = [ResultsCaseStatus(name=n, case_type=t, status="finished") for n, t in (
    ("MODAL", "Modal"), ("EQX", "LinearStatic"), ("RSX", "ResponseSpectrum"), ("DEAD", "LinearStatic"),
    ("LIVE", "LinearStatic"), ("ROOF", "LinearStatic"))]


def _force(name: str, story: str, p: float = 0.0, vx: float = 0.0) -> ResultsStoryForce:
    return ResultsStoryForce(name=name, story=story, location="top", p=p, vx=vx, vy=0.0, source="program")


def _ratio(name: str, story: str, ratio: Optional[float], step: Optional[float] = None) -> ResultsMaxAvgDrift:
    return ResultsMaxAvgDrift(name=name, story=story, direction="X", max_drift=0.013, avg_drift=0.01, ratio=ratio,
                              source="program", step_type="Step By Step" if step else None, step_num=step)


def _stability_project(*, pattern: Optional[ProgramLoadPattern] = None, live: Optional[LoadPattern] = None,
                       eqx_case_p_delta: Optional[bool] = False, tir: float = 1.1) -> Project:
    project = _project(patterns=[pattern or _pattern(cd=3.0)], status=list(_STATUS),
                       drifts=[_drift("EQX", "Story1", 0.01), _drift("EQX", "Story2", 0.0072)],
                       static=[_static_case().model_copy(update={"p_delta": eqx_case_p_delta}),
                               _static_case("DEAD", "DEAD"), _static_case("LIVE", "LIVE"), _static_case("ROOF", "ROOF")])
    inv = project.read_report.inventory
    inv.load_patterns += [ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0),
                          ProgramLoadPattern(name="LIVE", program_type="Live", self_weight_multiplier=0.0),
                          ProgramLoadPattern(name="ROOF", program_type="Roof Live", self_weight_multiplier=0.0)]
    inv.diaphragms = [ProgramDiaphragm(name="D1", rigidity="rigid", assigned_to="joints", assignment_count=2)]
    project.model.load_patterns = [
        LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0),
        live or LoadPattern(id="LIVE", load_type="live", area_loads=[AreaLoad(pressure=-2.4, load_type="live")]),
        LoadPattern(id="ROOF", load_type="roof_live", area_loads=[AreaLoad(pressure=-1.0, load_type="roof_live")])]
    rr = project.results_read_report
    rr.story_forces = [_force("DEAD", "Story1", 2000.0), _force("DEAD", "Story2", 1000.0),
                       _force("LIVE", "Story1", 400.0), _force("LIVE", "Story2", 200.0),
                       _force("ROOF", "Story1", 50.0), _force("ROOF", "Story2", 50.0),
                       _force("EQX", "Story1", vx=-100.0), _force("EQX", "Story2", vx=-60.0)]
    rr.max_avg_drifts = [_ratio("EQX", "Story1", tir), _ratio("EQX", "Story2", 1.1)]
    return project


# ── A1: codes ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_code_labels_closed_mapping():
    assert code_key("ASCE 7-22") == code_key("asce722") == "ASCE 7-22"
    assert code_key("ASCE 7-16") == code_key("ASCE716") == "ASCE 7-16"
    assert code_key("USER") == code_key("FROM FILE") == code_key(None) == code_key("  ") == NO_CODE
    assert (code_key("ACI 318-19"), code_key("ACI 318-25"), code_key("ACI 318-14")) == ("ACI 318-19", "ACI 318-25", "ACI 318-14")
    assert code_key("NBCC 2015") == code_key("Eurocode 2-2004") == UNCLASSIFIED


_GATE_CASES = [
    ("ASCE 7-22", True, None),
    ("ASCE 7-16", False, "uses ASCE 7-16; the ecosystem checks ASCE 7-22 only."),
    ("NBCC 2015", False, "states the code label 'NBCC 2015', which is not classified; the ecosystem checks ASCE 7-22 only."),
    (None, True, "The model states no seismic code for auto seismic pattern 'EQX'; checked against ASCE 7-22."),
]


def _gated(check: str, label: Optional[str]) -> Project:
    pattern = _pattern(cd=3.0, auto_load=label)
    if check == "RC02":
        return _project(patterns=[_pattern(auto_load=label)], reactions={"EQX": 100.0, "RSX": 80.0})
    if check == "RC03":  # 5.5 x 0.004 / 1.25 = 0.0176 > 0.015
        return _project(patterns=[_pattern(auto_load=label)], drifts=[_drift("EQX", "Story2", 0.004)], cases=[],
                        status=[ResultsCaseStatus(name="EQX", case_type="LinearStatic", status="finished")])
    if check == "RC04":
        project = _stability_project(pattern=pattern, tir=1.3)
        return project
    return _stability_project(pattern=pattern)


@pytest.mark.parametrize("check", ["RC02", "RC03", "RC04", "RC05"])
@pytest.mark.parametrize("label, runs, text", _GATE_CASES)
def test_code_gate_of_the_pattern(check: str, label: Optional[str], runs: bool, text: Optional[str]):
    findings, nc = _run(_gated(check, label), [check])
    if runs:
        assert findings, [n.reason for n in nc]
        assert all((text in f.message) if text else ("states no seismic code" not in f.message) for f in findings)
    else:
        assert findings == [] and any(n.reason.endswith(text) and "Auto seismic pattern 'EQX'" in n.reason for n in nc)


@pytest.mark.parametrize("function_type, runs, text", [
    ("ASCE 7-22", True, None), ("ASCE716", False, "uses ASCE 7-16; the ecosystem checks ASCE 7-22 only."),
    ("SPECTRUM-X", False, "which is not classified"),
    ("USER", True, "states no seismic code for response spectrum function 'F722' of case 'RSX'"),
])
def test_code_gate_of_the_spectrum_rc01(function_type: str, runs: bool, text: Optional[str]):
    project = _project(cases=[_rs_case(function_type=function_type)], modal=_modes([0.80, 0.05], [0.0, 0.70]))
    findings, nc = _run(project, ["RC01"])
    if runs:
        (f,) = findings
        assert (text in f.message) if text else "states no seismic code" not in f.message
    else:
        assert findings == [] and text in nc[0].reason and "Response spectrum function 'F722' of case 'RSX'" in nc[0].reason


@pytest.mark.parametrize("check, other_gap", [
    ("RC01", {"modal_case": None}),   # the modal case is not stated
    ("RC02", {"angle": 30.0}),        # the load is not along X or Y
    ("RC03", {"angle": 30.0}),
    ("RC03", {}),                     # an ASCE 7-16 spectrum is not the ASCE 7-22 design spectrum (§12.9.1.2 scale)
])
def test_code_gate_of_the_spectrum_comes_first(check: str, other_gap: Dict):
    # A spectrum of another code gives the reason of the code gate (§7 Q4), whatever else the check lacks
    modal_case = other_gap.pop("modal_case", "MODAL")
    case = _rs_case(function_type="ASCE716", design_spectrum=False, modal_case=modal_case, **other_gap)
    findings, nc = _run(_project(cases=[case], drifts=[_drift("EQX", "Story1", 0.002)]), [check])
    rsx = [n.reason for n in nc if ("analysis_case", "RSX") in n.objects]
    assert findings == [] and rsx == [
        "Response spectrum function 'F722' of case 'RSX' uses ASCE 7-16; the ecosystem checks ASCE 7-22 only."]


def _no_case_checked(check: str, gap: str) -> Project:
    if check == "RC03" and gap == "code":    # an ASCE 7-16 pattern and spectrum
        return _project(patterns=[_pattern(auto_load="ASCE 7-16")],
                        cases=[_rs_case(function_type="ASCE716", design_spectrum=False)])
    if check == "RC03":                      # no drift rows of the case
        return _project(cases=[], drifts=[])
    if gap == "code":                        # RC05: an ASCE 7-16 pattern
        return _stability_project(pattern=_pattern(cd=3.0, auto_load="ASCE 7-16"))
    project = _stability_project()           # RC05: no drift rows of the pattern's case
    project.results_read_report.story_drifts = []
    return project


@pytest.mark.parametrize("check", ["RC03", "RC05"])
@pytest.mark.parametrize("gap", ["code", "drifts"])
def test_rc03_rc05_defaults_applied_only_when_a_case_is_checked(check: str, gap: str):
    # The defaults are recorded where a case was compared (test_rc03_elf_drift_above_the_limit_and_the_default_row,
    # test_rc05_error_and_info_with_the_default_beta), and only there
    proj = _no_case_checked(check, gap)
    applied: list = []
    report = run_results_checks(proj, [check], defaults_applied=applied)
    assert report.findings == [] and report.not_checked
    assert applied == [] and report.defaults_applied == [] and proj.defaults_applied == []


def test_code_gate_of_the_model_checks():
    # MC06, MC10: every stated seismic code must be ASCE 7-22; MC08 checks its combinations without seismic load
    proj, rr = _clean_3d_project()
    rr.inventory.mass_sources[0].loads = []          # MC06 finding: SDL omitted from the mass source
    proj.model.diaphragms = []
    rr.inventory.load_patterns.append(ProgramLoadPattern(name="EQ16", program_type="Quake", self_weight_multiplier=0.0,
                                                         auto_load="ASCE 7-16"))
    findings, nc = check_mc06(proj, rr)
    assert findings == [] and nc[0].reason == ("Seismic load pattern 'EQ16' uses ASCE 7-16; the ecosystem checks "
                                               "ASCE 7-22 only.")
    assert check_mc10(proj, rr)[1][0].reason == nc[0].reason
    _, nc8 = check_mc08(proj, rr)
    assert any(n.item == "MC08 (seismic combinations)" and "uses ASCE 7-16" in n.reason for n in nc8)
    # an unclassified label is not supported either; no seismic statement at all: run with the note
    rr.inventory.load_patterns[-1] = rr.inventory.load_patterns[-1].model_copy(update={"auto_load": "IBC2009"})
    assert "which is not classified" in check_mc06(proj, rr)[1][0].reason
    rr.inventory.load_patterns.pop()
    (f,) = check_mc06(proj, rr)[0]
    assert f.message.endswith(" The model states no seismic code; checked against ASCE 7-22.")
    rr.inventory.load_patterns.append(ProgramLoadPattern(name="EQ22", program_type="Quake", self_weight_multiplier=0.0,
                                                         auto_load="ASCE 7-22"))
    (f,) = check_mc06(proj, rr)[0]
    assert "states no seismic code" not in f.message


@pytest.mark.parametrize("code, runs, text", [
    ("ACI 318-19", True, None), ("ACI 318-25", True, None),
    ("ACI 318-14", False, "The concrete design preferences uses ACI 318-14; the ecosystem checks ACI 318-19 or ACI 318-25 only."),
    ("CSA A23.3-19", False, "states the code label 'CSA A23.3-19', which is not classified"),
    (None, True, "The model states no concrete design code for the concrete design preferences; checked against ACI 318-25."),
])
def test_code_gate_of_mc09(code: Optional[str], runs: bool, text: Optional[str]):
    proj, rr = _clean_3d_project()
    rr.inventory.load_patterns.append(ProgramLoadPattern(name="WIND", program_type="Wind", self_weight_multiplier=0.0))
    rr.inventory.design_preferences = ProgramDesignPreferences(concrete_code=code)
    findings, nc = check_mc09(proj, rr)
    if runs:
        (f,) = findings
        assert (f.message.endswith(text)) if text else "states no concrete" not in f.message
    else:
        assert findings == [] and text in nc[0].reason


# ── A2: the case of an auto seismic pattern ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("static", [[], [_static_case(scale_factor=2.0)], [_static_case(pattern="OTHER")]])
def test_pattern_without_its_own_case_is_not_checked(static):
    project = _stability_project(tir=1.3)
    inv = project.read_report.inventory
    inv.analysis_cases = [c for c in inv.analysis_cases if c.name != "EQX"] + static
    for check in ("RC02", "RC03", "RC04", "RC05"):
        findings, nc = _run(project, [check])
        reasons = [n.reason for n in nc if ("load_pattern", "EQX") in n.objects]
        assert "No linear static case applies load pattern 'EQX' alone at scale factor 1.0." in reasons, (check, nc)
        assert not any(f.objects[-1] == ("analysis_case", "EQX") for f in findings)


def test_pattern_case_found_by_its_loads_not_its_name():
    # case ELFX applies EQX alone at 1.0: RC03 judges the drifts of ELFX (5.5 x 0.004 / 1.25 = 0.0176 > 0.015)
    project = _project(drifts=[_drift("ELFX", "Story2", 0.004)], reactions={"ELFX": 100.0, "RSX": 100.0},
                       status=[ResultsCaseStatus(name="ELFX", case_type="LinearStatic", status="finished"),
                               ResultsCaseStatus(name="RSX", case_type="ResponseSpectrum", status="finished"),
                               ResultsCaseStatus(name="MODAL", case_type="Modal", status="finished")],
                       static=[_static_case("ELFX", "EQX")], cases=[])
    (f,) = _run(project, ["RC03"])[0]
    assert f.objects == [("analysis_case", "ELFX")] and "Story2 (0.0176)" in f.message
    # a case whose loads the model does not state
    project.read_report.inventory.analysis_cases[-1].loads = None
    assert "the model does not state the loads of 'ELFX'" in _run(project, ["RC03"])[1][0].reason


# ── A3: W of §12.9.1.4.2 ─────────────────────────────────────────────────────────────────────────────────────────

def test_w_from_the_assembled_joint_masses_where_no_cs_is_reported():
    # S1 = 0.65: C_s (Eq. 12.8-7) = 0.5 x 0.65 / (8 / 1.25) = 0.05078125. Masses of MsSrc1 along X: diaphragm point
    # '1' 50 t, joint '01' 20 t; base joints '00', '10' (restrained along X) 5 t each are excluded:
    # W = 9.80665 x 70 = 686.4655 kN; C_s W = 34.85970 kN against V_t = 20 kN (RSX at g I_e / R: scale 1)
    # -> factor 1.742985; RSX Story2 0.002: 5.5 x 0.002 x 1.742985 / 1.25 = 0.015338 > 0.015
    project = _project(patterns=[_pattern(s1=0.65)], reactions={"EQX": 100.0, "RSX": 20.0},
                       drifts=[_drift("EQX", "Story1", 0.001), _drift("RSX", "Story2", 0.002)])
    project.read_report.inventory.mass_sources = [ProgramMassSource(
        name="MsSrc1", include_elements=True, include_added_mass=True, include_loads=False, is_default=True)]
    project.results_read_report.joint_masses = [
        ResultsJointMass(joint_id=j, mass_source="MsSrc1", u1=m, u2=m, u3=0.0)
        for j, m in (("1", 50.0), ("01", 20.0), ("00", 5.0), ("10", 5.0))]
    (f,) = _run(project, ["RC03"])[0]
    w = G * 70.0
    factor = 0.5 * 0.65 / (8 / 1.25) * w / 20.0
    assert f.objects == [("analysis_case", "RSX")] and f"Story2 ({5.5 * 0.002 * factor / 1.25:.4g})" in f.message
    assert f"W = g m = 9.807 x 70 = {w:.4g}" in f.message
    assert ("of mass source 'MsSrc1' of modal case 'MODAL' (the default mass source: case 'MODAL' starts from zero "
            "initial conditions") in f.message
    assert f"factor {factor:.4g}" in f.message
    # SAP2000 reports C_s, and EQX (InitialCond Zero) uses the modal case's mass source: W = V / C_s = 100 / 0.1 = 1000
    # (the masses are not used)
    project.read_report.inventory.load_patterns[0].cs_used = 0.1
    sap2000_initial_conditions(project)
    (f,) = _run(project, ["RC03"])[0]
    assert "W = V / C_s = 100 / 0.1 = 1000 from the base shear of case 'EQX'" in f.message


# ── RC04 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_rc04_torsional_irregularity_thresholds():
    project = _stability_project()
    rr = project.results_read_report
    # Story1: steps 1.25, 1.30, 1.20 -> 1.30 (Type 1); Story2: 1.45 (> 1.4); a reversed edge is unbounded
    rr.max_avg_drifts = [_ratio("EQX", "Story1", r, s) for s, r in ((1, 1.25), (2, 1.30), (3, 1.20))] + [
        _ratio("EQX", "Story2", 1.45)]
    findings, nc = _run(project, ["RC04"])
    assert nc == [] and [f.severity for f in findings] == ["warning", "warning"]
    assert "exceeds 1.2 at Story1 (1.3)" in findings[0].message and "Table 12.3-1 Type 1" in findings[0].clause
    assert "exceeds 1.4 at Story2 (1.45)" in findings[1].message and "Table 12.3-1a" in findings[1].clause
    assert "§12.9.1.5" not in findings[1].message
    rr.max_avg_drifts = [_ratio("EQX", "Story1", None)]
    (f,) = _run(project, ["RC04"])[0]
    assert "Story1 (unbounded)" in f.message and "§12.9.1.5" in f.message


def test_rc04_clean_and_not_checked_paths():
    project = _stability_project()
    assert _run(project, ["RC04"]) == ([], [])  # 1.1 everywhere
    # no accidental torsion in the pattern
    nc = _run(_stability_project(pattern=_pattern(seismic_directions=["X"], eccentricity_ratio=0.0)), ["RC04"])[1]
    assert "applies no accidental torsion (directions X); §12.8.4.2.1" in nc[0].reason
    # no diaphragm stated: flexibility not known
    project.read_report.inventory.diaphragms = []
    assert "states no rigid or semirigid diaphragm" in _run(project, ["RC04"])[1][0].reason
    # no edge drift rows of the case
    project = _stability_project()
    project.results_read_report.max_avg_drifts = []
    assert _run(project, ["RC04"])[1][0].reason == "The program reports no edge drifts of 'EQX' along X."


# ── RC05 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_rc05_error_and_info_with_the_default_beta():
    applied: list = []
    report = run_results_checks(_stability_project(), ["RC05"], defaults_applied=applied)
    error, info = report.findings
    assert (error.severity, info.severity) == ("error", "info") and report.not_checked == []
    assert "Story1 (0.208) exceeds theta_max = 0.1667" in error.message and "potentially unstable" in error.message
    assert "Story2 (0.1248) exceeds 0.10" in info.message and "1 / (1 - theta)" in info.message
    assert "1 x case 'DEAD' (D) + 0.2 x case 'LIVE' (L_0 with L = 0.4 L_0" in error.message
    assert "not included: 'ROOF' (Roof Live)" in error.message
    assert "upper bound of the center-of-mass drift" in error.message
    assert "without P-delta (initial condition 'PRESET')" in error.message
    assert [(a.name, a.value, a.applies_to) for a in applied] == [("beta_stability", 1.0, "RC05")]


def test_rc05_beta_given_and_checked_against_omega_0():
    # beta = 2: theta_max = 0.5 / (2 x 3) = 0.0833 -> not less than 0.1: both stories exceed it
    report = run_results_checks(_stability_project(), ["RC05"], beta_stability=2.0)
    assert [f.severity for f in report.findings] == ["error"] and "Story2 (0.1248)" in report.findings[0].message
    assert report.defaults_applied == []
    # beta = 0.3 < 1.25 / Omega_0 = 0.4167: not allowed
    nc = run_results_checks(_stability_project(), ["RC05"], beta_stability=0.3).not_checked
    assert "is less than 1.25 / Omega_0 = 0.4167" in nc[0].reason
    # Omega_0 not stated: the beta check is not checked, theta is
    report = run_results_checks(_stability_project(pattern=_pattern(cd=3.0, omega_0=None)), ["RC05"])
    assert len(report.findings) == 2 and "states no Omega_0" in report.not_checked[0].reason


@pytest.mark.parametrize("pressure, theta_1", [
    (-5.0, (2000 + 0.4 * 400) * 0.01 / 100),    # 104.4 psf > 100 psf: L = 0.8 L_0, P_x = 2000 + 0.4 x 400
    (-4.79, (2000 + 0.2 * 400) * 0.01 / 100),   # 4.79 kN/m2 (100.04 psf) is the limit as stated in SI: 0.4 L_0
])
def test_rc05_live_load_intensity(pressure: float, theta_1: float):
    live = LoadPattern(id="LIVE", load_type="live", area_loads=[AreaLoad(pressure=pressure, load_type="live")])
    error = run_results_checks(_stability_project(live=live), ["RC05"]).findings[0]
    assert f"Story1 ({theta_1:.4g})" in error.message


@pytest.mark.parametrize("live, text", [
    (LoadPattern(id="LIVE", load_type="live", area_loads=[AreaLoad(pressure=-2.4, load_type="live"),
                                                         AreaLoad(pressure=-6.0, load_type="live")]),
     "both above and not above 100 psf"),
    (LoadPattern(id="LIVE", load_type="live", point_loads=[PointLoad(node_id="01", fz=-10.0)]),
     "has loads other than uniform area loads"),
])
def test_rc05_live_intensity_not_stated(live: LoadPattern, text: str):
    report = run_results_checks(_stability_project(live=live), ["RC05"])
    assert report.findings == [] and text in report.not_checked[0].reason


def test_rc05_live_pattern_without_loads_and_dropped_loads():
    # LIVE has no loads: left out (P_x Story1 = 2000, theta = 0.2)
    report = run_results_checks(_stability_project(live=LoadPattern(id="LIVE", load_type="live")), ["RC05"])
    assert "Story1 (0.2)" in report.findings[0].message and "'LIVE' (no loads)" in report.findings[0].message
    project = _stability_project()
    project.read_report.dropped_items.append(DroppedItem(kind="load", label="Area load A1 LIVE",
                                                         object_ids=["A1", "LIVE"], reason="dropped"))
    assert "Loads of live load pattern 'LIVE' were dropped" in run_results_checks(project, ["RC05"]).not_checked[0].reason


def test_rc05_center_of_mass_drift_and_the_edge_of_a_type_1_story():
    # CM displacements: Story1 0.0225 m at 3 m -> 0.0075; Story2 0.0505 m -> (0.0505 - 0.0225) / 4 = 0.007
    # theta: Story1 2080 x 0.0075 / 100 = 0.156; Story2 1040 x 0.007 / 60 = 0.12133 (both info)
    project = _stability_project()
    project.model.stories = [Story(name="Story1", elevation=3.0), Story(name="Story2", elevation=7.0)]
    project.results_read_report.diaphragm_displacements = [
        ResultsDiaphragmDisplacement(name="EQX", story=s, diaphragm="D1", ux=u, uy=0.0)
        for s, u in (("Story1", 0.0225), ("Story2", 0.0505))]
    (info,) = run_results_checks(project, ["RC05"]).findings
    assert info.severity == "info" and "Story1 (0.156), Story2 (0.1213)" in info.message
    assert "at the center of mass (the program's diaphragm displacements) at Story1, Story2" in info.message
    # Story1 with TIR 1.3: the edge drift (0.01) governs (§12.8.6.5): theta = 0.208
    project.results_read_report.max_avg_drifts[0] = _ratio("EQX", "Story1", 1.3)
    error, _ = run_results_checks(project, ["RC05"]).findings
    assert "Story1 (0.208)" in error.message and "the edges govern: TIR > 1.2, §12.8.6.5" in error.message


def test_rc05_p_delta_statement():
    # P-delta in the analysis: theta / (1 + theta): 0.208 / 1.208 = 0.17219 (> 0.16667); 0.1248 / 1.1248 = 0.11095
    error, info = run_results_checks(_stability_project(eqx_case_p_delta=True), ["RC05"]).findings
    assert "Story1 (0.1722)" in error.message and "Story2 (0.111)" in info.message
    assert "with P-delta (initial condition 'PRESET'), so theta from its results is divided by (1 + theta)" in error.message
    error, _ = run_results_checks(_stability_project(eqx_case_p_delta=None), ["RC05"]).findings
    assert "does not state whether case 'EQX' includes P-delta" in error.message and "Story1 (0.208)" in error.message


def test_rc05_not_checked_without_story_forces():
    project = _stability_project()
    project.results_read_report.story_forces = [f for f in project.results_read_report.story_forces if f.name != "LIVE"]
    assert ("P_x not known: the program reports no story forces of case 'LIVE'"
            in run_results_checks(project, ["RC05"]).not_checked[0].reason)


# ── SAP2000: story forces and edge drifts computed from the program's results ────────────────────────────────────

def _end(case: str, frame: str, joint: str, fx: float, fz: float) -> ResultsColumnEndForce:
    return ResultsColumnEndForce(name=case, frame_id=frame, joint_id=joint, fx=fx, fy=0.0, fz=fz)


def test_computed_story_forces_from_the_column_top_forces():
    # columns C00 (00-01), C10 (10-11) in 0-3 m; C01 (01-02), C11 (11-12) in 3-7 m. At the tops:
    # Story 0-3: P = 500 + 700 = 1200, V_x = 30 + 20 = 50; Story 3-7: P = 200 + 300 = 500, V_x = 12 + 8 = 20
    model = _project().model
    ends = [_end("EQX", "C00", "01", 30.0, -500.0), _end("EQX", "C10", "11", 20.0, -700.0),
            _end("EQX", "C00", "00", -30.0, 520.0),  # a bottom end: not used
            _end("EQX", "C01", "02", 12.0, -200.0), _end("EQX", "C11", "12", 8.0, -300.0)]
    results = {"EQX": AnalysisResult(analysis_case_id="EQX", result_type="case"),
               "RSX": AnalysisResult(analysis_case_id="RSX", result_type="rsa")}
    messages: List[str] = []
    forces, not_read = computed_story_forces(model, ends, results, False, messages)
    assert [(f.bottom_elevation, f.top_elevation, f.p, f.vx, f.source) for f in forces] == [
        (0.0, 3.0, 1200.0, 50.0, "computed"), (3.0, 7.0, 500.0, 20.0, "computed")]
    assert [(n.item, n.name, n.reason_code) for n in not_read] == [("story_forces", "RSX", "drift_of_envelope")]
    # a column end missing: that story is not computed, and the read says so
    forces, _ = computed_story_forces(model, ends[:3], results, False, messages)
    assert len(forces) == 1 and "no end forces of columns C01, C11" in messages[-1]
    # a brace across a story, or dropped frame or area objects: the column forces are not the story forces
    braced = model.model_copy(update={"elements": model.elements + [
        BeamElement(id="BR", start_node="00", end_node="11", section_id="S")]})
    for m, dropped in ((braced, False), (model, True)):
        forces, not_read = computed_story_forces(m, ends, results, dropped, messages)
        assert forces == [] and ("story_forces", "EQX", "non_column_load_path") in [
            (n.item, n.name, n.reason_code) for n in not_read]


def _square_model() -> StructuralModel:
    xy = [(0.0, 0.0), (6.0, 0.0), (6.0, 6.0), (0.0, 6.0)]
    nodes = [Node(id=f"B{i}", x=x, y=y, z=0.0) for i, (x, y) in enumerate(xy)]
    nodes += [Node(id=f"T{i}", x=x, y=y, z=3.5) for i, (x, y) in enumerate(xy)]
    cols = [BeamElement(id=f"C{i}", start_node=f"B{i}", end_node=f"T{i}", section_id="S") for i in range(4)]
    sups = [Support(node_id=f"B{i}", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True) for i in range(4)]
    return StructuralModel(dimension="3D", nodes=nodes, elements=cols, supports=sups)


def _displaced(name: str, ux: Dict[str, float]) -> AnalysisResult:
    nodes = {f"B{i}": 0.0 for i in range(4)} | ux
    return AnalysisResult(analysis_case_id=name, result_type="case", node_results={
        n: NodeResult(node_id=n, displacement=NodeDisplacement(ux=u, uy=0.0, uz=0.0, rx=0.0, ry=0.0, rz=0.0))
        for n, u in nodes.items()})


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_computed_edge_drifts(sign: float):
    # along X the opposing edges are y = 0 (C0, C1: 0.010, 0.010) and y = 6 (C2, C3: 0.020, 0.019):
    # Delta_max = 0.020, Delta_avg = (0.010 + 0.020) / 2 = 0.015, TIR = 1.3333 (a load along -X gives the same)
    results = {"EQX": _displaced("EQX", {"T0": 0.010 * sign, "T1": 0.010 * sign, "T2": 0.020 * sign, "T3": 0.019 * sign})}
    messages: List[str] = []
    rows, not_read = computed_max_avg_drifts(_square_model(), results, messages)
    (row,) = rows  # no drift along Y: no row
    assert (row.direction, row.max_drift, row.avg_drift, row.edge_columns) == ("X", pytest.approx(0.020),
                                                                               pytest.approx(0.015), ("C0", "C2"))
    assert row.ratio == pytest.approx(0.020 / 0.015) and not_read == [] and messages == []
    # columns on one line (the base project): no opposing edges along X, said once
    line = _project().model
    still = AnalysisResult(analysis_case_id="EQX", result_type="case", node_results={
        n.id: NodeResult(node_id=n.id, displacement=NodeDisplacement(ux=0, uy=0, uz=0, rx=0, ry=0, rz=0))
        for n in line.nodes})
    rows, _ = computed_max_avg_drifts(line, {"EQX": still}, messages)
    assert rows == [] and any("stand on one line along X" in m for m in messages)
