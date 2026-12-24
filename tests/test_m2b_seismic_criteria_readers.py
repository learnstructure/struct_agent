"""
Milestone M2b end-to-end tests (`struct_core/SEISMIC_PARAMETERS_PLAN.md` §2.3 items 3, 4, 8, D2, D6, D9, Q1-Q4, Q6).

Hand-calculated expected values (ASCE 7-22):
- M2a 3D frame: S_DS = 1.0, S_D1 = 0.6, S_1 = 0.5, Risk Category II (I_e = 1.0),
  X = rc_smf (R = 8.0, Omega_0 = 3.0, C_d = 5.5, rho = 1.3),
  Y = rc_imf (R = 5.0, Omega_0 = 3.0, C_d = 4.5, rho = 1.0), SDC D (§11.6):
  - Combinations contain (1.2 + 0.2*1.0) D + 1.3 Q_Ex + 0.3*1.0 Q_Ey + 1.0 L
    and (0.9 - 0.2*1.0) D + 0.3*1.3 Q_Ex + 1.0 Q_Ey (§2.3.6, §12.4.2, §12.5.1.2(a), p. 122).
  - Drift limit in X: 0.020 * h_sx / 1.3 (Table 12.12-1, §12.12.1.1, pp. 133-134), C_d = 5.5 (X), 4.5 (Y).
  - run_design reports failing ASCE 7-22 §12.2.1 check (dcr=None, passed=False) for Y rc_imf and Q6 SMF column note.
- Same model in SDC B (S_DS = 0.30, S_D1 = 0.10, S_1 = 0.08, rho = 1.0): E_v = 0 (Exception 2(a), p. 122), reported.
- Site-less criteria without vertical_seismic_effect='omit': refused naming S_DS; with 'omit': E_v = 0, reported outside §12.4.2.2.
- Site-less, system-less criteria (Q2): explicit EQx combined; Chapter 18 skipped and noted; ELF / drift refused naming system.
"""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import pytest

from struct_load import EV_OMITTED_MESSAGE, EV_SDC_B_MESSAGE
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import inspect_design_results, run_design
from struct_agent.tools.loads import apply_gravity_loads, apply_seismic_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _build_m2a_3d_frame(*, story_height: float = 3.5):
    proj = create_frame_model(
        fc=34_470.0,
        fy=413_700.0,
        num_bays=1,
        bay_width=6.0,
        bays_y=1,
        bay_widths_y=[6.0],
        num_stories=2,
        story_height=story_height,
        dimension="3d",
        col_b=0.45,
        col_h=0.45,
        beam_b=0.35,
        beam_h=0.55,
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=2.0, two_way=True).ok
    return proj


def _combo_factor_sets(proj):
    return [{f.case_id: f.factor for f in c.factors} for c in proj.model.load_combinations]


def test_m2a_3d_frame_combinations_drift_and_design_checks():
    story_h = 3.5
    proj = _build_m2a_3d_frame(story_height=story_h)
    crit = set_seismic_criteria(
        proj,
        sds=1.0,
        sd1=0.6,
        s1=0.5,
        risk_category="II",
        system_type_x="rc_smf",
        system_type_y="rc_imf",
        redundancy_factor_x=1.3,
        redundancy_factor_y=1.0,
    )
    assert crit.ok, crit.error
    assert crit.data["seismic_design_category"] == "D"
    assert crit.data["system_limitations"]["y"]["status"] == "not_permitted"

    elf = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both", distribution="uniform")
    assert elf.ok, elf.error

    combs = generate_load_combinations(proj, orthogonal_seismic=True)
    assert combs.ok, combs.error
    sets = _combo_factor_sets(proj)
    assert {"Dead": 1.4, "Superimposed Dead": 1.4, "Live": 1.0, "EQ_X": 1.3, "EQ_Y": 0.3} in sets
    assert {"Dead": 0.7, "Superimposed Dead": 0.7, "EQ_X": 0.39, "EQ_Y": 1.0} in sets

    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    ana = run_analysis(proj)
    assert ana.ok, ana.error
    proj.design_preferences.second_order_method = "aci_moment_magnification"
    drift_x = [c for c in proj.analysis_results["EQ_X"].code_checks if c.clause == "ASCE 7-22 §12.12.1" and "(x)" in c.description]
    drift_y = [c for c in proj.analysis_results["EQ_Y"].code_checks if c.clause == "ASCE 7-22 §12.12.1" and "(y)" in c.description]
    assert len(drift_x) == 2 and len(drift_y) == 2
    assert drift_x[0].capacity == pytest.approx(0.020 * story_h / 1.3)
    assert drift_y[0].capacity == pytest.approx(0.020 * story_h / 1.0)
    assert "Cd=5.5" in drift_x[0].messages[0] and "rho=1.3" in drift_x[0].messages[0]
    assert "Cd=4.5" in drift_y[0].messages[0] and "rho=1" in drift_y[0].messages[0]

    des = run_design(proj, design_case_id="DES")
    assert des.ok, des.error
    assert des.data["passed"] is False
    assert isinstance(des.data["governing_dcr"], float) and des.data["governing_dcr"] > 0.0
    failing = des.data["failing_system_checks"]
    assert any("12.2.1" in f["clause"] and "rc_imf" in f["description"] and f["dcr"] is None for f in failing)
    assert any("more demanding system (SMF" in n for n in des.data["notes"])

    insp = inspect_design_results(proj, "DES")
    assert insp.ok and insp.data["passed"] is False
    assert any("12.2.1" in f["clause"] for f in insp.data["failing_system_checks"])


def test_sdc_b_omits_ev_and_reports_exception_2a():
    proj = _build_m2a_3d_frame()
    crit = set_seismic_criteria(
        proj,
        sds=0.30,
        sd1=0.10,
        s1=0.08,
        risk_category="II",
        system_type_x="rc_smf",
        system_type_y="rc_imf",
    )
    assert crit.ok, crit.error
    assert crit.data["seismic_design_category"] == "B"
    assert crit.data["ev_note"] == EV_SDC_B_MESSAGE
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both", distribution="uniform").ok

    combs = generate_load_combinations(proj, orthogonal_seismic=True)
    assert combs.ok, combs.error
    assert EV_SDC_B_MESSAGE in combs.data["messages"]
    sets = _combo_factor_sets(proj)
    assert {"Dead": 1.2, "Superimposed Dead": 1.2, "Live": 1.0, "EQ_X": 1.0, "EQ_Y": 0.3} in sets
    assert {"Dead": 0.9, "Superimposed Dead": 0.9, "EQ_X": 0.3, "EQ_Y": 1.0} in sets

    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert run_analysis(proj).ok
    des = run_design(proj, design_case_id="DES")
    assert des.ok, des.error
    assert not any("12.2.1" in f["clause"] for f in des.data["failing_system_checks"])
    assert EV_SDC_B_MESSAGE in des.data["notes"]


def test_site_less_and_system_less_criteria_q1_q2():
    from struct_core import LoadPattern, PointLoad

    proj = create_frame_model(
        fc=34_470.0, fy=413_700.0, num_bays=1, bay_width=6.0, num_stories=1, story_height=3.5, dimension="2d",
        col_b=0.45, col_h=0.45, beam_b=0.35, beam_h=0.55,
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=2.0).ok
    proj.model.load_patterns.append(
        LoadPattern(id="EQx", load_type="seismic", direction="x", point_loads=[PointLoad(node_id=2, fx=50.0)])
    )

    # 1. Site-less without vertical_seismic_effect='omit': combinations & design refuse naming S_DS
    assert set_seismic_criteria(proj, system_type="rc_smf", redundancy_factor=1.0).ok
    bad_comb = generate_load_combinations(proj)
    assert not bad_comb.ok and "S_DS" in bad_comb.error.message

    # 2. Cannot set 'omit' alongside site values (including on update from site-less to site-set)
    bad_omit = set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.4, vertical_seismic_effect="omit")
    assert not bad_omit.ok and "omit" in bad_omit.error.message

    # 3. Site-less & system-less (Q2) with explicit EQx and vertical_seismic_effect='omit'
    proj.seismic_criteria = None
    c_sl = set_seismic_criteria(proj, redundancy_factor=1.0, vertical_seismic_effect="omit")
    assert c_sl.ok, c_sl.error
    assert c_sl.data["missing_systems"] == ["x"]
    assert c_sl.data["ev_note"] == EV_OMITTED_MESSAGE
    assert proj.seismic_criteria.systems["x"].has_system is False

    # Updating to add site values without clearing 'omit' is refused
    upd_site = set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf")
    assert not upd_site.ok and "asce7" in upd_site.error.message

    # Site-less system-less allows combining explicit EQx and non-seismic ACI 318 design (noting Chapter 18 skipped)
    combs = generate_load_combinations(proj)
    assert combs.ok, combs.error
    assert EV_OMITTED_MESSAGE in combs.data["messages"]
    assert "outside ASCE 7-22 §12.4.2.2" in combs.data["messages"][-1]
    assert {"Dead": 1.2, "Superimposed Dead": 1.2, "Live": 1.0, "EQx": 1.0} in _combo_factor_sets(proj)

    # ELF fails naming missing system / site
    assert not apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok

    # Non-second-order static analysis + ACI 318 design skips Chapter 18 and records note
    assert run_analysis(proj).ok
    des = run_design(proj, design_case_id="DES")
    assert des.ok, des.error
    assert any("Chapter 18 not checked" in n for n in des.data["notes"])
    assert EV_OMITTED_MESSAGE in des.data["notes"]

    # Drift and stability check on system-less criteria refuses naming C_d
    from struct_agent.tools.frame_stability import drift_and_stability_checks
    report, checks = drift_and_stability_checks(
        proj, {(0, "x"): (0.01, 0.01)}, {(0, "x"): 50.0}, {0: 200.0}, [], procedure="elf",
        case_parameters={"x": __import__("types").SimpleNamespace(cd=5.5, importance_factor=1.0)},
    )
    assert report.unchecked_code == "no_system" and "allowable drift" in report.unchecked_reason and not checks


def test_results_drift_check_uses_criteria_without_overriding_program_values():
    """RC03 reads per-direction rho and system_type from Project.seismic_criteria when program states no rho,
    enforcing Delta_a / rho for moment frames in SDC D without overriding stated CSI program values."""
    from struct_core import (
        ModelReadReport,
        ProgramAnalysisCase,
        ProgramCaseLoad,
        ProgramDesignPreferences,
        ProgramInventory,
        ProgramLoadPattern,
        Project,
        ResultsCaseStatus,
        ResultsReadReport,
        ResultsStoryDrift,
        SeismicCriteria,
        SeismicSite,
        SeismicSystem,
    )
    from struct_agent.model_check.results_drift_check import check_rc03

    crit = SeismicCriteria(
        site=SeismicSite(sds=1.0, sd1=0.6, s1=0.5),
        risk_category="II",
        importance_factor=1.0,
        systems={
            "x": SeismicSystem(system_type="rc_smf", r_factor=8.0, omega_0=3.0, cd=5.5, redundancy_factor=1.3),
            "y": SeismicSystem(system_type="rc_imf", r_factor=5.0, omega_0=3.0, cd=4.5, redundancy_factor=1.0),
        },
        sources={
            p: {"kind": "user", "reference": "user"}
            for p in (
                "site.sds", "site.sd1", "site.s1", "risk_category", "importance_factor",
                "systems.x.system_type", "systems.x.r_factor", "systems.x.omega_0", "systems.x.cd", "systems.x.redundancy_factor",
                "systems.y.system_type", "systems.y.r_factor", "systems.y.omega_0", "systems.y.cd", "systems.y.redundancy_factor",
            )
        },
    )
    pat_x = ProgramLoadPattern(
        name="EQX", program_type="Seismic", self_weight_multiplier=0.0, auto_load="ASCE 7-22",
        seismic_directions=["X"], cd=5.5, importance_factor=1.0, sds=1.0, sd1=0.6, s1=0.5,
    )
    pat_y = ProgramLoadPattern(
        name="EQY", program_type="Seismic", self_weight_multiplier=0.0, auto_load="ASCE 7-22",
        seismic_directions=["Y"], cd=4.5, importance_factor=1.0, sds=1.0, sd1=0.6, s1=0.5,
    )
    inv = ProgramInventory(
        load_patterns=[pat_x, pat_y],
        analysis_cases=[
            ProgramAnalysisCase(name="EQX", case_type="Linear Static",
                                loads=[ProgramCaseLoad(load_type="load_pattern", name="EQX", scale_factor=1.0)]),
            ProgramAnalysisCase(name="EQY", case_type="Linear Static",
                                loads=[ProgramCaseLoad(load_type="load_pattern", name="EQY", scale_factor=1.0)]),
        ],
        design_preferences=ProgramDesignPreferences(concrete_seismic_design_category="D"),
    )
    # 5.5 * 0.0030 / 1.0 = 0.0165 > 0.020 / 1.3 = 0.01538 (error in X due to moment-frame §12.12.1.1)
    # 4.5 * 0.0040 / 1.0 = 0.0180 <= 0.020 / 1.0 (passes in Y since rho_y = 1.0)
    rr = ResultsReadReport(
        program="ETABS", units="kN, m, C", read_time="2026-12-05T00:00:00+00:00", model_locked=True,
        case_status=[
            ResultsCaseStatus(name="EQX", case_type="LinearStatic", status="finished"),
            ResultsCaseStatus(name="EQY", case_type="LinearStatic", status="finished"),
        ],
        story_drifts=[
            ResultsStoryDrift(name="EQX", story="Story1", direction="X", drift_ratio=0.0030, source="program", step_type="Max"),
            ResultsStoryDrift(name="EQY", story="Story1", direction="Y", drift_ratio=0.0040, source="program", step_type="Max"),
        ],
    )
    proj = Project(
        units="kN, m",
        read_report=ModelReadReport(program="ETABS", units="kN, m", read_time="2026-12-05T00:00:00+00:00", inventory=inv),
        results_read_report=rr,
        seismic_criteria=crit,
    )
    findings, nc = check_rc03(proj, drift_limit_structure_type="all_other", defaults_applied=None)
    assert not nc
    assert len(findings) == 1
    assert findings[0].severity == "error"
    assert findings[0].objects == [("analysis_case", "EQX")]
    assert "12.12.1.1" in findings[0].message
