import pytest
from test_frame_stability import _elf_frame
from rsa_helpers import run_design_rsa


@pytest.mark.parametrize("procedure", ["static", "rsa"])
def test_partial(procedure):
    from struct_agent import set_second_order_method
    from struct_agent.tools.analysis import run_analysis
    from struct_agent.tools.dynamics import run_response_spectrum

    project = _elf_frame()
    for member in project.model.elements[1:]:
        member.stiffness_modifiers = {"I3": .5}
    missing = str(project.model.elements[0].id)
    solve = run_analysis if procedure == "static" else run_design_rsa
    kwargs = {} if procedure == "static" else {"mass_source": "MS_ASCE7", "analysis_case_id": "E", "direction": "x"}
    result = solve(project, **kwargs)
    assert result.ok, result.error
    target_key = "EQ_X" if procedure == "static" else "E"
    report = project.analysis_results[target_key].drift_stability
    assert report.status == "not_checked" and missing in report.unchecked_reason
    refused = set_second_order_method(project, "aci_moment_magnification")
    assert not refused.ok and missing in refused.error.message


def test_shared_section_and_reset():
    from struct_agent import apply_aci_stiffness_modifiers
    from struct_core import ElasticMaterial, RectangularSection, BeamElement

    project = _elf_frame()
    model = project.model
    member = model.elements[0]
    section = model.get_section(member.section_id)
    keep = {"J": .2, "mass": .8, "weight": .9}
    section.stiffness_modifiers = dict(keep, I2=.5, I3=.5)
    for e in model.elements:
        e.section_id = section.id
        e.stiffness_modifiers = dict(keep, I2=.3, I3=.3)
    model.materials.append(ElasticMaterial(id="steel", E=2e8))
    model.sections.append(RectangularSection(id="s", material_id="steel", b=.2, h=.3,
                                             stiffness_modifiers={"I2": .4}))
    model.elements.append(BeamElement(id="other", section_id="s", start_node=member.start_node,
                                      end_node=member.end_node, stiffness_modifiers={"I3": .6}))
    nodes = {n.id: n for n in model.nodes}
    for _ in range(2):
        result = apply_aci_stiffness_modifiers(project, mode="aci_cracked")
        assert result.ok and result.data["skipped_element_ids"] == ["other"]
        assert result.data["skipped_section_ids"] == ["s"]
        assert section.stiffness_modifiers == keep
        for e in model.elements[:-1]:
            factor = .35 if nodes[e.start_node].y == nodes[e.end_node].y else .7
            assert e.stiffness_modifiers == dict(keep, I2=factor, I3=factor)
    assert apply_aci_stiffness_modifiers(project, mode="gross").ok
    assert section.stiffness_modifiers == keep
    assert all(e.stiffness_modifiers == keep for e in model.elements[:-1])
    assert model.sections[-1].stiffness_modifiers == {"I2": .4}
    assert model.elements[-1].stiffness_modifiers == {"I3": .6}


def test_explicit_elf_matches_archived_analysis_and_design():
    """Static second-order baseline from struct_agent c567cdd evaluated via second_order_method. C36b recomputed it with
    that solver for the unrounded story forces V w_i h_i / sum(w h), V = 0.125 W: 17.4718003, 34.9436007, 46.0170706 kN
    (they were 17.47, 34.94, 46.02 kN with weights to 0.01 kN, and forces to 0.0001 kN)."""
    from struct_agent import apply_aci_stiffness_modifiers, evaluate_combination, run_analysis, run_design

    project = _elf_frame()
    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    assert run_analysis(project).ok
    project.design_preferences.second_order_method = "aci_moment_magnification"
    env_combo = next(c for c in project.model.load_combinations if c.id == "ENV_STRENGTH")
    env, needs = evaluate_combination(project, env_combo)
    assert not needs
    beam = env.element_results["B_1_1"]
    assert (beam.max_moment, beam.max_shear, beam.max_axial) == pytest.approx(
        (-113.76679858234061, 101.01875782592458, 8.23216586831404), rel=1e-9)
    roof = project.analysis_results["EQ_X"].node_results[16].displacement
    assert roof.ux == pytest.approx(.010187196649269299, rel=1e-9)
    rows = project.analysis_results["EQ_X"].drift_stability.rows
    assert [row.design_drift for row in rows] == pytest.approx(
        [.01712827143424486, .02337049136176229, .015576986425616982], rel=1e-9)
    assert [row.stability_coefficient for row in rows] == pytest.approx(
        [.008676122897920685, .009424919181497085, .005231808831919941], rel=1e-9)
    assert run_design(project, design_case_id="d").ok
    # Beam B_2_3, 5 #4 top bars at its start for 1012.4 kip-in. Until C36 its strength left out the bottom bars, which
    # lie in the compression zone (1014.2 kip-in, DCR 0.9982); with them it is 1017.4 kip-in.
    governing = project.design_results["d"].element_results["B_2_3"].flexure
    assert (governing.location, governing.face, governing.mu) == ("start", "top", pytest.approx(1012.4, abs=0.1))
    assert project.design_results["d"].governing_dcr == governing.dcr == pytest.approx(.9950872871255518, rel=1e-9)


def test_current_model_controls_verification_and_reset():
    from struct_agent import apply_aci_stiffness_modifiers
    from struct_agent.tools.link import _select_verification_inputs

    project = _elf_frame()
    for section in project.model.sections:
        section.stiffness_modifiers = {"I3": .7}
    assert _select_verification_inputs(project, include_modal=False)[2] == "cracked"
    assert apply_aci_stiffness_modifiers(project, mode="gross").ok
    assert all(s.stiffness_modifiers is None for s in project.model.sections)
    assert all(e.stiffness_modifiers is None for e in project.model.elements)
    assert _select_verification_inputs(project, include_modal=False)[2] == "gross"


@pytest.mark.parametrize("concrete", [True, False])
def test_unchecked_guidance(concrete):
    from struct_agent import run_analysis, set_second_order_method
    from struct_core import ElasticMaterial

    project = _elf_frame()
    if not concrete:
        model = project.model
        model.materials.append(ElasticMaterial(id="steel", E=2e8, unit_weight=77))
        for section in model.sections:
            section.material_id = "steel"
    result = run_analysis(project)
    assert result.ok, result.error
    report = project.analysis_results["EQ_X"].drift_stability
    remedy = 'apply_aci_stiffness_modifiers(mode="aci_cracked")' if concrete else "no concrete frames"
    assert report.status == "not_checked" and remedy in report.unchecked_reason
    refusal = set_second_order_method(project, "aci_moment_magnification")
    assert not refusal.ok and remedy in refusal.error.message
