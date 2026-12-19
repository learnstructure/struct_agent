"""
Cracked-section analysis, ACI 318-25 slenderness (Section 6.6.4), ASCE 7-22 drift and stability
checks, and the frame-level design checks (joints, Chapter 18).
"""

import pytest

from struct_core import frame_stories
from struct_load import seismic_design_category
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import run_design
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.frame_stability import (
    aci_cracked_stiffness_modifiers,
    story_drifts,
    story_shear,
)
from struct_agent.tools.loads import apply_gravity_loads, apply_seismic_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model, modify_project
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _elf_frame(system="rc_smf", r=8.0, *, gravity_ids=None, seismic_id=None):
    proj = create_frame_model(fc=27580.0, num_bays=3, bay_widths_x=[5.0, 6.0, 4.0], num_stories=3, story_height=3.5,
                              dimension="2d", col_b=0.45, col_h=0.45, beam_b=0.30, beam_h=0.55).data["project"]
    gravity = apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                                  **({} if gravity_ids is None else gravity_ids))
    assert gravity.ok, gravity.error
    crit = set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.5, r_factor=r, system_type=system, risk_category="II",
                                redundancy_factor=1.0)
    assert crit.ok, crit.error
    res = apply_seismic_loads(proj, direction="x", distribution="uniform", seismic_case_id=seismic_id)
    assert res.ok, res.error
    generate_load_combinations(proj)
    return proj


def test_c22_free_pattern_ids():
    def checks(ids, lateral):
        project = _elf_frame(gravity_ids=ids, seismic_id=lateral)
        analysis = run_analysis(project, analysis_case_id="env", cracked_sections=True, second_order=True)
        assert analysis.ok, analysis.error
        design = run_design(project, design_case_id="d", analysis_case_id="env")
        assert design.ok, design.error
        result = project.design_results["d"]
        return ([e.code_checks for e in result.element_results.values()], result.system_checks)

    assert checks(dict(dead_case_id="Dead", super_dead_case_id="Superimposed Dead",
                       live_case_id="Live", partition_case_id="PartitionWeight"), "EX") == checks(
        dict(dead_case_id="D1", super_dead_case_id="G2", live_case_id="LL", partition_case_id="P3"), "H4")


@pytest.mark.parametrize("procedure", ["elf", "rsa"])
def test_c22_story_gravity_and_untyped_refusal(monkeypatch, procedure):
    from struct_core import AnalysisResult, BeamSectionForce, ElementResult, LoadCase
    from struct_agent.tools import frame_stability
    from struct_agent.tools.analysis import _elf_drift_checks
    from struct_agent.tools.dynamics import _rsa_drift_checks

    project = _elf_frame()
    story = frame_stories(project.model)[0]
    eid = story.column_ids[0]
    loads = [("D1", "dead", 100), ("G2", "super_dead", 20), ("LL", "live", 30),
             ("Q", "storage_live", 10), ("live", "partition", 15), ("dead", "roof_live", 40)]
    lateral = [lc for lc in project.model.load_cases if lc.load_type == "seismic"]
    project.model.load_cases = lateral + [LoadCase(id=cid, load_type=kind) for cid, kind, _ in loads]
    results = {
        cid: AnalysisResult(analysis_case_id=cid, element_results={
            eid: ElementResult(element_id=eid, forces=[BeamSectionForce(station=.5, P=-p)])})
        for cid, _, p in loads
    }
    results.update({lc.id: AnalysisResult(analysis_case_id=lc.id) for lc in lateral})
    monkeypatch.setattr(frame_stability, "story_drifts", lambda *args: [0.001])
    monkeypatch.setattr(frame_stability, "drift_and_stability_checks",
                        lambda project, drifts, shears, px, *args, **kwargs: px)

    def story_loads():
        if procedure == "elf":
            return _elf_drift_checks(project, results, [], True)
        return _rsa_drift_checks(project, {"x": {story.index: (.001, .001, 25)}}, results,
                                 {"x": 1.}, defaults_applied=[])

    px = story_loads()
    assert px[story.index] == pytest.approx(100 + 20 + .4 * (30 + 10))
    project.model.load_cases.append(LoadCase(id="DeadGuess"))
    with pytest.raises(ValueError, match="DeadGuess"):
        story_loads()


def test_cracked_modifiers_follow_aci_table_6_6_3_1_1():
    proj = _elf_frame()
    mods = aci_cracked_stiffness_modifiers(proj.model)
    assert set(mods.values()) == {0.70, 0.35}
    assert all(mods[e.id] == (0.70 if str(e.id).startswith("C") else 0.35) for e in proj.model.elements)


def test_elf_records_seismic_basis_with_table_12_2_1_coefficients():
    proj = _elf_frame("rc_imf", 5.0)
    sys_x = proj.seismic_criteria.systems["x"]
    analysis = proj.seismic_analysis
    assert (sys_x.system_type, sys_x.r_factor, sys_x.omega_0, sys_x.cd) == ("rc_imf", 5.0, 3.0, 4.5)
    assert analysis.procedure == "elf" and analysis.lateral_case_ids == ["EQ_X"] and analysis.directions == ["x"]
    assert seismic_design_category(proj.seismic_criteria) == "D"


def test_seismic_system_is_validated_not_dropped():
    """A system string outside the accepted keys fails the tool instead of silently skipping Chapter 18."""
    proj = create_frame_model(fc=27580.0, bay_widths_x=[5.0, 6.0], story_heights=[3.5, 3.5]).data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    bad = set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="special moment frame",
                               redundancy_factor=1.0)
    assert not bad.ok and "rc_smf" in bad.error.message
    assert proj.seismic_criteria is None
    # Case and spaces are normalised to the canonical key that design reads
    ok = set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type=" RC_SMF ", redundancy_factor=1.0)
    assert ok.ok and proj.seismic_criteria.systems["x"].system_type == "rc_smf"
    # Design-level RSA needs a system (R) in criteria
    no_sys_proj = create_frame_model(fc=27580.0, bay_widths_x=[5.0, 6.0], story_heights=[3.5, 3.5]).data["project"]
    assert set_seismic_criteria(no_sys_proj, redundancy_factor=1.0, vertical_seismic_effect="omit").ok
    rsa = run_response_spectrum(no_sys_proj, analysis_case_id="rsa", ground_motion="elcentro", design_level=True, direction="x")
    assert not rsa.ok and "system" in rsa.error.message.lower()


def test_second_order_requires_cracked_sections():
    proj = _elf_frame()
    res = run_analysis(proj, analysis_case_id="env", second_order=True)
    assert not res.ok and "cracked_sections" in res.error.message


def test_drift_check_matches_hand_calculation():
    proj = _elf_frame()
    res = run_analysis(proj, analysis_case_id="env", cracked_sections=True)
    assert res.ok, res.error
    env = proj.analysis_results["env"]
    assert env.stiffness_basis == "cracked"
    story = frame_stories(proj.model)[0]
    eq = proj.analysis_results["EQ_X"]
    drift_e = max(story_drifts(proj.model, eq, story, "x"), key=abs)
    expected = 5.5 * abs(drift_e) / 1.0  # Cd delta_xe / Ie
    check = next(c for c in env.code_checks if c.clause == "ASCE 7-22 §12.12.1" and c.description.startswith("Story 1 "))
    assert check.capacity == pytest.approx(0.020 * story.height)  # Table 12.12-1, Risk Category II, rho = 1.0
    theta = next(c for c in env.code_checks if c.clause == "ASCE 7-22 §12.8.7" and c.description.startswith("Story 1 "))
    amplification = 1.0 / (1.0 - theta.demand) if theta.demand > 0.10 else 1.0
    assert check.demand == pytest.approx(expected * amplification, rel=1e-9)


def test_drift_check_reports_the_table_12_12_1_row_default():
    """The row of ASCE 7-22 Table 12.12-1 (the model states no structure type) is reported like the other applied
    defaults (RESULTS_QUESTIONS_PLAN.md R2b, A4)."""
    proj = _elf_frame()
    res = run_analysis(proj, analysis_case_id="env", cracked_sections=True)
    assert res.ok, res.error
    assert [(d["name"], d["value"], d["applies_to"]) for d in res.data["defaults_applied"]] == [
        ("drift_limit_structure_type", "all_other", "ASCE 7-22 §12.12.1 story drift")]
    # without the drift checks (gross sections) nothing is applied, so nothing is reported
    assert "defaults_applied" not in run_analysis(_elf_frame(), analysis_case_id="env").data


def test_cracked_stiffness_increases_drift():
    gross = _elf_frame()
    run_analysis(gross, analysis_case_id="env")
    cracked = _elf_frame()
    run_analysis(cracked, analysis_case_id="env", cracked_sections=True)
    story = frame_stories(gross.model)[0]
    d_gross = max(map(abs, story_drifts(gross.model, gross.analysis_results["EQ_X"], story, "x")))
    d_cracked = max(map(abs, story_drifts(cracked.model, cracked.analysis_results["EQ_X"], story, "x")))
    assert d_cracked > 1.5 * d_gross


def test_second_order_magnifies_lateral_combinations():
    proj = _elf_frame()
    res = run_analysis(proj, analysis_case_id="env", cracked_sections=True, second_order=True)
    assert res.ok, res.error
    story = frame_stories(proj.model)[0]
    s1 = next(s for s in res.data["second_order"] if s["story"] == 1)
    # Q = sum(Pu) delta_o / (Vus lc) with delta_o / Vus from the ELF case
    eq_case = next(lc for lc in proj.model.load_cases if lc.id == "EQ_X")
    drifts = story_drifts(proj.model, proj.analysis_results["EQ_X"], story, "x")
    flexibility = abs(sum(drifts) / len(drifts)) / story_shear(proj.model, eq_case, story, "x")
    assert s1["Q"] == pytest.approx(s1["sum_pu"] * flexibility / story.height, rel=1e-9)
    assert s1["delta_s"] == pytest.approx(1.0 / (1.0 - s1["Q"]), rel=1e-9)
    clauses = {c.clause for c in proj.analysis_results["env"].code_checks}
    assert {"ACI 318-25 §6.6.4.6.2", "ACI 318-25 §6.6.4.5.2", "ACI 318-25 §6.2.5.3",
            "ASCE 7-22 §12.12.1", "ASCE 7-22 §12.8.7"} <= clauses


def test_design_reports_joint_and_chapter_18_checks():
    proj = _elf_frame()
    run_analysis(proj, analysis_case_id="env", cracked_sections=True, second_order=True)
    des = run_design(proj, design_case_id="d", analysis_case_id="env")
    assert des.ok, des.error
    design = proj.design_results["d"]
    system_clauses = {c.clause for c in design.system_checks}
    assert {"ACI 318-25 §18.8.4", "ACI 318-25 §18.7.3.2", "ASCE 7-22 §12.12.1"} <= system_clauses
    member_clauses = {c.clause for e in design.element_results.values() for c in e.code_checks}
    assert {"ACI 318-25 §18.6.5", "ACI 318-25 §18.7.6.1", "ACI 318-25 §18.7.5.4"} <= member_clauses
    worst = max([c.dcr for c in design.system_checks]
                + [e.governing_dcr for e in design.element_results.values() if e.member_type in ("beam", "column")])
    assert des.data["governing_dcr"] == pytest.approx(worst)


def test_smf_column_bars_are_designed_for_strength_and_strong_column():
    """Column bars rise above the 1 % minimum where strong-column/weak-beam needs it, within 6 % Ag."""
    proj = create_frame_model(fc=27580.0, num_bays=3, bay_widths_x=[5.0, 6.0, 4.0], num_stories=3, story_height=3.5,
                              dimension="2d", col_b=0.40, col_h=0.40, beam_b=0.30, beam_h=0.55).data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", risk_category="II",
                                redundancy_factor=1.0).ok
    apply_seismic_loads(proj, direction="x", distribution="uniform")
    generate_load_combinations(proj)
    run_analysis(proj, analysis_case_id="env", cracked_sections=True, second_order=True)
    assert run_design(proj, design_case_id="d", analysis_case_id="env").ok
    design = proj.design_results["d"]
    ag = (0.40 / 0.0254) ** 2  # in^2
    ratios = [e.flexure.provided_steel_area / ag for e in design.element_results.values() if e.member_type == "column"]
    assert min(ratios) >= 0.01 and max(ratios) <= 0.06 and max(ratios) > 0.012
    assert all(c.passed for c in design.system_checks if c.clause == "ACI 318-25 §18.7.3.2")


def test_rsa_cracked_reports_drift_from_modal_story_drifts():
    proj = create_frame_model(fc=27580.0, num_bays=3, bay_widths_x=[5.0, 6.0, 4.0], num_stories=3, story_height=3.5,
                              dimension="2d").data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design",
                                direction="x", cracked_sections=True, second_order=True)
    assert res.ok, res.error
    assert res.data["seismic_analysis"]["recorded"] and proj.seismic_analysis.procedure == "rsa"
    checks = proj.analysis_results[res.data["design_case_id"]].code_checks
    assert sum(c.clause == "ASCE 7-22 §12.12.1" for c in checks) == 3
    assert sum(c.clause == "ACI 318-25 §6.6.4.6.2" for c in checks) == 3
    assert res.data["stiffness_basis"] == "cracked"


def test_resizing_changes_elf_story_forces_at_the_next_analysis():
    """ELF forces follow the seismic weight: a member resize leaves the stored forces as they are, and the next
    analysis recomputes them (D9), with the same values as a model built with the new sections from the start."""
    proj = _elf_frame()
    v_before = sum(abs(pl.fx) for lc in proj.model.load_cases if lc.id == "EQ_X" for pl in lc.point_loads)
    col_id = next(s.id for s in proj.model.sections if s.id.startswith("COL"))
    res = modify_project(proj, sections=[{"id": col_id, "b": 0.60, "h": 0.60}])
    assert res.ok and "seismic_loads" not in res.data and "next analysis" in res.data["generated_loads"]
    eq_x = next(lc for lc in proj.model.load_cases if lc.id == "EQ_X")
    assert sum(abs(pl.fx) for pl in eq_x.point_loads) == pytest.approx(v_before)
    run = run_analysis(proj, analysis_case_id="after", load_case_id="EQ_X")
    assert run.ok, run.error
    v_after = sum(abs(pl.fx) for pl in eq_x.point_loads)
    assert v_after > v_before
    # Story forces are rounded to 0.001 (struct_load) before they are split over the floor nodes
    assert run.data["generated_loads"]["elf"]["EQ_X"]["base_shear"] == pytest.approx(v_after, abs=1e-3)
    fresh = create_frame_model(fc=27580.0, num_bays=3, bay_widths_x=[5.0, 6.0, 4.0], num_stories=3, story_height=3.5,
                               dimension="2d", col_b=0.60, col_h=0.60, beam_b=0.30, beam_h=0.55).data["project"]
    apply_gravity_loads(fresh, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(fresh, sds=1.0, sd1=0.6, s1=0.5, r_factor=8.0, system_type="rc_smf", risk_category="II",
                                redundancy_factor=1.0).ok
    ref = apply_seismic_loads(fresh, direction="x", distribution="uniform")
    assert ref.data["seismic_base_shear"] == {"X": pytest.approx(v_after, abs=1e-3)}
    assert [lc.id for lc in proj.model.load_cases].count("EQ_X") == 1


def test_resizing_recomputes_elf_forces_applied_one_direction_per_call():
    """nemotron applied EQ_X and EQ_Y in two calls; the old project-level replay kept only EQ_Y. The inputs now
    live on each pattern, so both directions follow a resize, even with different inputs per call."""
    def frame(col):
        proj = create_frame_model(fc=27580.0, num_bays=2, num_stories=2, bay_width=5.0, story_height=3.5, dimension="3d",
                                  bays_y=1, col_b=col, col_h=col, beam_b=0.30, beam_h=0.50).data["project"]
        apply_gravity_loads(proj, occupancy="office", superimposed_dead=5.1, two_way=True)
        return proj

    crit = dict(sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", risk_category="II", redundancy_factor=1.0)
    for dist_y in ("uniform", "face"):
        proj = frame(0.40)
        assert set_seismic_criteria(proj, **crit).ok
        assert apply_seismic_loads(proj, direction="x", distribution="uniform").ok
        assert apply_seismic_loads(proj, direction="y", distribution=dist_y).ok
        assert proj.seismic_analysis.lateral_case_ids == ["EQ_X", "EQ_Y"]
        assert modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
        run = run_analysis(proj, analysis_case_id="env")
        assert run.ok, run.error
        assert sorted(run.data["generated_loads"]["elf"]) == ["EQ_X", "EQ_Y"]

        ref = frame(0.60)
        assert set_seismic_criteria(ref, **crit).ok
        v_x = apply_seismic_loads(ref, direction="x", distribution="uniform").data["seismic_base_shear"]["X"]
        v_y = apply_seismic_loads(ref, direction="y", distribution=dist_y).data["seismic_base_shear"]["Y"]
        cases = {lc.id: lc for lc in proj.model.load_cases}
        assert sum(abs(pl.fx) for pl in cases["EQ_X"].point_loads) == pytest.approx(v_x, rel=1e-4)
        assert sum(abs(pl.fy) for pl in cases["EQ_Y"].point_loads) == pytest.approx(v_y, rel=1e-4)
        assert cases["EQ_Y"].elf_record.inputs.distribution == dist_y


def test_design_needs_factored_load_combinations():
    """nemotron (ablated): an analysis without load combinations is the unfactored sum of the load cases;
    designing it is refused instead of reported as a design check."""
    proj = create_frame_model(fc=27580.0, num_bays=1, bay_widths_x=[6.0], num_stories=1, story_height=3.5, dimension="2d",
                              col_b=0.40, col_h=0.40, beam_b=0.30, beam_h=0.55).data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert run_analysis(proj, analysis_case_id="raw").ok
    refused = run_design(proj, design_case_id="d", analysis_case_id="raw")
    assert not refused.ok and "generate_load_combinations" in refused.error.message
    assert not run_design(proj, design_case_id="d").ok  # the active analysis is the same unfactored one
    generate_load_combinations(proj)
    assert run_analysis(proj, analysis_case_id="env").ok
    assert run_design(proj, design_case_id="d", analysis_case_id="env").ok


def test_p_delta_stability_uses_vertical_load_px_not_directional_w():
    """ASCE 7-22 §12.8.7 Eq. (12.8-18): the stability coefficient theta = Px Delta_xe / (Vx h_sx)
    uses the vertical design gravity load Px (1.0D + 0.4L per §12.8.6.1), never W_X or W_Y.
    """
    from struct_core import NodalMass
    from struct_load import calculate_mass_source, stability_coefficient
    from struct_agent.tools.frame_stability import gravity_story_load

    def _build_3d_case(*, with_unequal_mass: bool):
        proj = create_frame_model(
            fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5,
            dimension="3d", bays_y=1, col_b=0.40, col_h=0.40, beam_b=0.30, beam_h=0.50,
        ).data["project"]
        if with_unequal_mass:
            for nd in proj.model.nodes:
                if nd.z > 0.1:
                    nd.added_mass = NodalMass(ux=80_000.0, uy=20_000.0)
        apply_gravity_loads(proj, occupancy="office", superimposed_dead=2.0, two_way=True)
        assert set_seismic_criteria(
            proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", risk_category="II", redundancy_factor=1.0,
        ).ok
        res = apply_seismic_loads(proj, direction="both", distribution="uniform")
        assert res.ok, res.error
        generate_load_combinations(proj, orthogonal_seismic=True)
        ana = run_analysis(proj, analysis_case_id="env", cracked_sections=True)
        assert ana.ok, ana.error
        return proj

    base_proj = _build_3d_case(with_unequal_mass=False)
    asym_proj = _build_3d_case(with_unequal_mass=True)

    # Confirm EQ_X and EQ_Y have very different seismic weights and base shears (W_X != W_Y)
    ms_asym = calculate_mass_source(asym_proj)
    assert ms_asym.total_seismic_weight["X"] > 1.5 * ms_asym.total_seismic_weight["Y"]
    vx_asym = sum(pl.fx for lc in asym_proj.model.load_cases if lc.id == "EQ_X" for pl in lc.point_loads)
    vy_asym = sum(pl.fy for lc in asym_proj.model.load_cases if lc.id == "EQ_Y" for pl in lc.point_loads)
    assert vx_asym > 1.5 * vy_asym

    # Gravity story loads Px come solely from 1.0D + 0.4L and match the zero-added-mass model identically
    from struct_agent.tools.analysis import _dead_and_live_ids
    dead_ids, live_ids = _dead_and_live_ids(asym_proj.model)
    px_base = gravity_story_load(base_proj, base_proj.analysis_results, dead_ids, live_ids)
    px_asym = gravity_story_load(asym_proj, asym_proj.analysis_results, dead_ids, live_ids)
    for s_idx in px_base:
        assert px_asym[s_idx] == pytest.approx(px_base[s_idx], rel=1e-12)

    # Verify reported ASCE 7-22 §12.8.7 stability coefficients equal Px * Delta_xe / (Vx * hsx)
    stories = frame_stories(asym_proj.model)
    for story in stories:
        for axis_dir, eq_id in (("x", "EQ_X"), ("y", "EQ_Y")):
            eq_case = next(lc for lc in asym_proj.model.load_cases if lc.id == eq_id)
            drifts = story_drifts(asym_proj.model, asym_proj.analysis_results[eq_id], story, axis_dir)
            delta_mean = abs(sum(drifts) / len(drifts))
            vx = story_shear(asym_proj.model, eq_case, story, axis_dir)
            expected_theta = stability_coefficient(px_asym[story.index], delta_mean, vx, story.height)
            check = next(
                c for c in asym_proj.analysis_results["env"].code_checks
                if c.clause == "ASCE 7-22 §12.8.7" and c.description.startswith(f"Story {story.index + 1} ({axis_dir})")
            )
            assert check.demand == pytest.approx(expected_theta, rel=1e-12)


def test_cracked_sections_refuses_pre_cracked_model_and_reports_brace_assumption():
    from struct_core import BeamElement
    from struct_agent.tools.link import verify_with_csi

    # 1. Model with existing 0.35 beam modifiers is refused by every caller
    proj = _elf_frame()
    beam = next(e for e in proj.model.elements if str(e.id).startswith("B"))
    beam.stiffness_modifiers = {"I2": 0.35, "I3": 0.35}

    r_static = run_analysis(proj, analysis_case_id="env_dc", cracked_sections=True)
    assert not r_static.ok and "0.1225 Ig" in r_static.error.message and str(beam.id) in r_static.error.message

    r_modal = run_analysis(proj, analysis_case_id="mod_dc", analysis_type="modal", cracked_sections=True)
    assert not r_modal.ok and "0.1225 Ig" in r_modal.error.message

    r_rsa = run_response_spectrum(proj, analysis_case_id="rsa_dc", spectrum="design", cracked_sections=True)
    assert not r_rsa.ok and "0.1225 Ig" in r_rsa.error.message

    # Pre-seed an analysis result with stiffness_basis='cracked' so verify_with_csi invokes aci_cracked_stiffness_modifiers
    from struct_core import AnalysisResult
    proj.analysis_results["DEAD"] = AnalysisResult(analysis_case_id="DEAD", stiffness_basis="cracked")
    proj.active_analysis_case = "DEAD"
    r_csi = verify_with_csi(proj, program="sap2000", include_modal=False)
    assert not r_csi.ok and "0.1225 Ig" in r_csi.error.message

    # 2. Model with a diagonal brace gets 0.70 and reports "braces taken as columns" citing Table 6.6.3.1.1(a)
    proj_br = _elf_frame()
    c_nodes = [e for e in proj_br.model.elements if str(e.id).startswith("C")]
    col0 = c_nodes[0]
    col1 = c_nodes[1]
    proj_br.model.elements.append(
        BeamElement(id="BR1", start_node=col0.start_node, end_node=col1.end_node, section_id=col0.section_id)
    )
    notes_br: list[str] = []
    mods_br = aci_cracked_stiffness_modifiers(proj_br.model, notes=notes_br)
    assert mods_br["BR1"] == 0.70 and any("braces taken as columns" in n for n in notes_br)

    res_br = run_analysis(proj_br, analysis_case_id="env_br", cracked_sections=True)
    assert res_br.ok, res_br.error
    assert any("braces taken as columns" in n and "Table 6.6.3.1.1(a)" in n for n in res_br.data["notes"])
    assert any("braces taken as columns" in n for n in proj_br.analysis_results["env_br"].notes)

    rsa_br = run_response_spectrum(proj_br, analysis_case_id="rsa_br", spectrum="design", cracked_sections=True)
    assert rsa_br.ok, rsa_br.error
    assert any("braces taken as columns" in m and "Table 6.6.3.1.1(a)" in m for m in rsa_br.data["messages"])
    assert any("braces taken as columns" in n for n in proj_br.analysis_results["rsa_br"].notes)
