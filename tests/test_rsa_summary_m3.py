"""Studio Phase 3 M3, agent part.

- ``run_response_spectrum`` stores what the studio shows (``AnalysisResult.rsa_summary``) on the result of the run's
  case and of its paired case: the same values as its data (``elf_scaling``, ``story_results``, the acceleration
  factors, R, I_e), kept by a save and a load.
- A stored 100%-30% pair (``ResponseSpectrumAnalysis.paired_case_id``, ASCE 7-22 §12.5.1.2(a)): defined by
  ``define_response_spectrum_analysis(paired_case_id=...)``, run only together, unpaired when one case is deleted.
"""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import math

import pytest

from struct_agent import define_modal_analysis, define_response_spectrum_analysis, delete_analysis_case
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from struct_core import RSA_DRIFT_CHECK_TEXT, Project
from rsa_helpers import asce7_function, user_function


def _frame_3d():
    proj = create_frame_model(fc=30000.0, bays_x=2, bays_y=1, bay_width_x=5.0, bay_width_y=4.0, num_stories=2,
                              story_height=3.5, dimension="3d", slab_type="concrete_slab").data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    assert generate_load_combinations(proj).ok
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, s1=0.4, tl=8.0, site_class="D", risk_category="II",
                                system_type="rc_smf", redundancy_factor=1.0).ok
    assert define_modal_analysis(proj, "MODAL", mass_source_id="MS_ASCE7").ok
    return proj


def _pair(proj, cracked: bool):
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked" if cracked else "gross").ok
    assert define_response_spectrum_analysis(proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL").ok
    res = define_response_spectrum_analysis(proj, "RSY", "y", asce7_function(proj), modal_case_id="MODAL", paired_case_id="RSX")
    assert res.ok, res.error
    assert res.data["paired_case_id"] == "RSX"
    cases = {str(c.id): c for c in proj.model.analysis_cases}
    assert cases["RSX"].paired_case_id == "RSY" and cases["RSY"].paired_case_id == "RSX"


@pytest.mark.parametrize("cracked", [True, False])
def test_the_stored_summary_equals_the_tool_data(cracked):
    proj = _frame_3d()
    _pair(proj, cracked)
    assert generate_load_combinations(proj, orthogonal_seismic=True).ok
    from struct_agent import run_analysis
    assert run_analysis(proj).ok
    res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY")
    assert res.ok, res.error
    data = res.data
    summary_x = proj.analysis_results["RSX"].rsa_summary
    summary_y = proj.analysis_results["RSY"].rsa_summary
    assert summary_x is not None and summary_y is not None
    assert "RSX_design" not in proj.analysis_results
    assert [d.direction for d in summary_x.directions] == ["x"]
    assert [d.direction for d in summary_y.directions] == ["y"]
    summary = summary_x
    assert (summary.function_kind, summary.design, summary.modal_combination) == ("asce7_22_two_period", True, "CQC")
    assert summary.importance_factor == data["importance_factor"] and summary.mass_source_id == "MS_ASCE7"  # D17
    assert summary.scaling_applied and summary.scaling_reason == data["elf_scaling"]["reason"]
    assert summary.hn == pytest.approx(7.0) and summary.notes == data["elf_scaling"]["messages"]
    assert summary.drift_check == ("checked" if cracked else "gross_sections")
    assert summary.displacement_basis == data["displacement_basis"]
    for entry in (summary_x.direction("x"), summary_y.direction("y")):
        d = entry.direction
        info = data["elf_scaling"]["directions"][d]
        sc = entry.scaling
        assert entry.base_shear == data["base_shear_by_direction"][d]
        assert entry.acceleration_factor == data["acceleration_scale_factor"][d]
        assert entry.r_factor == data["r_factor_by_direction"][d] == 8.0
        # The summary holds full precision; the tool data shows six digits
        assert (sc.modal_base_shear, sc.elf_base_shear, sc.force_scale_factor, sc.drift_scale_factor) == pytest.approx((
            info["modal_base_shear"], info["elf_base_shear"], info["scale_factor"], info["drift_scale_factor"]), rel=5e-6)
        assert (sc.seismic_weight, sc.period_used, sc.ta, sc.cu, sc.cs) == pytest.approx((
            info["seismic_weight"], info["period_used"], info["ta"], info["cu"], info["cs"]), rel=5e-6)
        # Independent checks: §12.9.1.4.1 factor V/V_t where V_t < V; §12.8.2 T limited to C_u T_a; S_1 not
        # given, so Eq. 12.8-7 is not evaluated and §12.9.1.4.2 does not apply
        assert sc.force_scale_factor == pytest.approx(max(1.0, sc.elf_base_shear / sc.modal_base_shear), rel=1e-12)
        assert sc.period_used == pytest.approx(min(sc.modal_period, sc.cu * sc.ta), rel=1e-12)
        assert sc.period_basis == ("cu_ta" if sc.modal_period > sc.cu * sc.ta else "modal")
        assert sc.cs_eq_12_8_7 is None and not sc.drift_scaling_applied
        rows = data["story_results"][d]
        assert [s.model_dump() for s in entry.stories] == rows["stories"]
        assert sum(s.story_force for s in entry.stories) == pytest.approx(entry.base_shear, rel=1e-9)
        participation = rows["modal_participation"]["asce7_12_9_1_1"]
        assert entry.cumulative_mass_participation == participation["cumulative"]
        assert entry.mass_participation_90pct_met == participation["exception_90pct_met"]
        checked = [s.design_drift is not None for s in entry.stories]
        assert all(checked) if cracked else not any(checked)


def test_the_summary_survives_a_save_and_a_load(tmp_path):
    proj = _frame_3d()
    assert define_response_spectrum_analysis(proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL").ok
    assert run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSX").ok
    path = tmp_path / "rsa.json"
    proj.save_json(str(path))
    again = Project.load_json(str(path))
    assert again.analysis_results["RSX"].rsa_summary == proj.analysis_results["RSX"].rsa_summary
    assert [d.direction for d in again.analysis_results["RSX"].rsa_summary.directions] == ["x"]


def test_an_elastic_user_spectrum_records_no_scaling():
    proj = _frame_3d()
    assert define_response_spectrum_analysis(proj, "RSU", "x", user_function(proj, [[0.0, 0.4], [1.0, 0.4], [4.0, 0.1]]), modal_case_id="MODAL").ok
    res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSU")
    assert res.ok, res.error
    summary = proj.analysis_results["RSU"].rsa_summary
    assert not summary.scaling_applied and summary.scaling_reason == res.data["elf_scaling"]["reason"]
    assert summary.drift_check == "elastic_spectrum" and summary.drift_check in RSA_DRIFT_CHECK_TEXT
    entry = summary.direction("x")
    assert entry.scaling is None and entry.r_factor is None and summary.importance_factor is None
    assert math.isclose(entry.acceleration_factor, 9.80665, rel_tol=1e-9)  # g in m/s², spectrum_scale 1.0


def test_a_stored_pair_runs_only_together_and_is_unpaired_by_a_delete():
    proj = _frame_3d()
    _pair(proj, False)
    alone = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSX")
    assert not alone.ok and "paired_case_id='RSY'" in alone.error.message
    assert define_response_spectrum_analysis(proj, "RSY2", "y", asce7_function(proj), modal_case_id="MODAL").ok
    other = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY2")
    assert not other.ok and "is paired with 'RSY'" in other.error.message
    # Redefining a paired case without paired_case_id keeps its pair; pairing it with another case is refused
    again = define_response_spectrum_analysis(proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL", damping_ratio=0.04)
    assert again.ok and again.data["paired_case_id"] == "RSY"
    assert any("differ in damping_ratio" in m for m in again.data["messages"])  # the run refuses until they match
    refused = define_response_spectrum_analysis(proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL",
                                                paired_case_id="RSY2")
    assert not refused.ok and "delete 'RSY' to unpair it" in refused.error.message
    same_dir = define_response_spectrum_analysis(proj, "RSX2", "x", asce7_function(proj), modal_case_id="MODAL")
    assert same_dir.ok
    refused = define_response_spectrum_analysis(proj, "RSX3", "x", asce7_function(proj), modal_case_id="MODAL",
                                                paired_case_id="RSX2")
    assert not refused.ok and "one 'x' and one 'y'" in refused.error.message
    assert "RSX3" not in {str(c.id) for c in proj.model.analysis_cases}  # nothing applied
    deleted = delete_analysis_case(proj, "RSY")
    assert deleted.ok and deleted.data["unpaired_case_id"] == "RSX"
    assert next(c for c in proj.model.analysis_cases if str(c.id) == "RSX").paired_case_id is None
    assert run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSX").ok  # alone now


def test_a_pair_needs_a_3d_model():
    proj = create_frame_model(fc=27580.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.0,
                              dimension="2d").data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert define_response_spectrum_analysis(proj, "R1", "x", user_function(proj, [[0.0, 0.3]])).ok
    refused = define_response_spectrum_analysis(proj, "R2", "y", user_function(proj, [[0.0, 0.3]]),
                                                paired_case_id="R1")
    assert not refused.ok and "3D model" in refused.error.message


def _elf_pair():
    from struct_agent.tools.loads import apply_seismic_loads

    project = create_frame_model(fc=30000., bays_x=2, bays_y=1, bay_width_x=5., bay_width_y=4., num_stories=3,
                                 story_height=3.5, dimension="3d", slab_type="concrete_slab").data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5).ok
    assert set_seismic_criteria(project, sds=0.8, sd1=0.45, s1=0.4, tl=8., site_class="D", risk_category="II",
                                system_type="rc_smf", redundancy_factor=1.).ok
    assert apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="both", distribution="uniform").ok
    assert generate_load_combinations(project).ok
    assert define_modal_analysis(project, "MODAL", mass_source_id="MS_ASCE7").ok
    _pair(project, cracked=True)
    assert generate_load_combinations(project, orthogonal_seismic=True).ok
    return project


def _static_checks(project):
    from struct_agent.tools.analysis import run_analysis

    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    result = run_analysis(project, solver="fem3d")
    assert result.ok, result.error
    checks = list(project.analysis_results["EQ_X"].code_checks) + list(project.analysis_results["EQ_Y"].code_checks)
    for clause in ("ASCE 7-22 §12.12.1", "ASCE 7-22 §12.8.7"):
        assert sum(c.clause == clause for c in checks) == 6  # three stories in X and Y
    return checks


@pytest.mark.parametrize("order", ["static_first", "rsa_first", "reload"])
def test_c18_static_checks_across_pair(order, tmp_path):
    project = _elf_pair()
    baseline = _static_checks(_elf_pair() if order == "rsa_first" else project)
    result = run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY")
    assert result.ok, result.error
    if order == "reload":
        path = tmp_path / "pair.json"
        project.save_json(path)
        project = Project.load_json(path)
    assert _static_checks(project) == baseline


def test_c18_partial_elf_after_pair():
    from struct_agent.tools.loads import apply_seismic_loads

    project = _elf_pair()
    assert run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY").ok
    assert apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x", distribution="face").ok
    assert project.model.elf_patterns() == {"EQ_X": "x", "EQ_Y": "y"}


@pytest.mark.parametrize("procedure,cracked", [("elf", True), ("elf", False), ("rsa", True), ("rsa", False)])
def test_c19_persisted_checks(procedure, cracked, tmp_path):
    from struct_agent import run_analysis

    if procedure == "elf":
        project = _elf_pair()
        assert apply_aci_stiffness_modifiers(project, mode="aci_cracked" if cracked else "gross").ok
        result = run_analysis(project)
        keys = ["EQ_X", "EQ_Y"]
        count = 6
    else:
        project = _frame_3d()
        _pair(project, cracked)
        assert generate_load_combinations(project, orthogonal_seismic=True).ok
        from struct_agent import run_analysis
        assert run_analysis(project).ok
        result = run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY")
        keys = ["RSX", "RSY"]
        count = 4
    assert result.ok, result.error
    path = str(tmp_path / "report.json")
    project.save_json(path)
    results = Project.load_json(path).analysis_results
    reports = [results[k].drift_stability for k in keys]
    assert all(r is not None and r.procedure == procedure for r in reports)
    if not cracked:
        for report in reports:
            assert report.unchecked_code == "gross_sections" and "§12.7.3 item 1" in report.unchecked_reason
            assert report.status == "not_checked" and not report.rows
        return
    all_rows = [row for r in reports for row in r.rows]
    assert all(r.status == "checked" and r.structure_type == "all_other" for r in reports)
    assert len(all_rows) == count
    all_checks = [c for k in keys for c in results[k].code_checks]
    assert len(all_checks) == 2 * count
    for j, row in enumerate(all_rows):
        drift, stability = all_checks[2*j:2*j+2]
        assert (drift.demand, drift.capacity, drift.passed) == (row.design_drift, row.allowable_drift, row.drift_passed)
        assert (stability.demand, stability.capacity, stability.passed) == (
            row.stability_coefficient, row.stability_coefficient_max, row.stability_passed)
        assert row.allowable_drift_ratio == pytest.approx(.02)
        assert row.p_delta_amplification == 1 and row.stability_coefficient_max == .1
        if procedure == "rsa":
            owner = results["RSX" if row.direction == "x" else "RSY"]
            story = owner.rsa_summary.direction(row.direction).stories[row.story - 1]
            assert story.elastic_drift == row.elastic_drift_max
            for field in ("design_drift", "allowable_drift", "drift_ratio", "allowable_drift_ratio", "drift_passed",
                          "stability_coefficient", "stability_coefficient_max", "stability_passed"):
                assert getattr(story, field) == getattr(row, field)


def test_c19_elastic_pair(tmp_path):
    project = _frame_3d()
    for axis, pair in (("x", None), ("y", "RSX")):
        assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
        assert define_response_spectrum_analysis(
            project, "RS" + axis.upper(), axis, user_function(project, [[0., .4], [1., .4], [4., .1]]), modal_case_id="MODAL", paired_case_id=pair).ok
    assert generate_load_combinations(project, orthogonal_seismic=True).ok
    result = run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY")
    assert result.ok, result.error
    path = str(tmp_path / "elastic.json")
    project.save_json(path)
    results = Project.load_json(path).analysis_results
    assert "RSX_design" not in results
    for key in ("RSX", "RSY"):
        stored = results[key]
        assert stored.drift_stability.unchecked_code == stored.rsa_summary.drift_check == "elastic_spectrum"
        assert "§12.9.1.2" in stored.drift_stability.unchecked_reason


def test_c19_missing_elf_basis():
    from struct_agent import run_analysis

    project = _frame_3d()
    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    assert run_analysis(project).ok
    assert "envelope" not in project.analysis_results
    assert project.analysis_results["Dead"].drift_stability is None


def test_c19_static_no_criteria():
    from struct_agent import run_analysis

    project = _frame_3d()
    project.seismic_criteria = None
    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    run = run_analysis(project)
    assert run.ok, run.error
    assert "E" not in project.analysis_results
    assert project.analysis_results["Dead"].drift_stability is None


def test_c19_no_rsa_stories(monkeypatch):
    from struct_agent.tools import dynamics

    project = _frame_3d()
    _pair(project, True)
    assert generate_load_combinations(project, orthogonal_seismic=True).ok
    monkeypatch.setattr(dynamics, "_rsa_story_response", lambda *args: {})
    run = run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY")
    assert run.ok, run.error
    for key in ("RSX", "RSY"):
        assert project.analysis_results[key].drift_stability.unchecked_code == "no_frame_stories"
