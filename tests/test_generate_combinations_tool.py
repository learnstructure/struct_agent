"""
generate_load_combinations keeps the combinations it did not create, reports the IDs created, replaced, and kept,
and refuses a clash or an untyped pattern before the project changes (ROADMAP.md §2, step C5 of studio Phase 2).
Factors: ASCE 7-22 §2.3.1 combinations 1 and 2 (1.4D; 1.2D + 1.6L).
"""

import pytest
from struct_core import LoadCase, LoadCaseFactor, LoadCombination, Project, StructuralModel

from struct_agent.tools.loads import generate_load_combinations


def _project(*cases: LoadCase, manual_ids=("SERV1",)) -> Project:
    manual = [LoadCombination(id=cid, kind="service", factors=[LoadCaseFactor(load_case_id="DEAD", factor=1.0)])
              for cid in manual_ids]
    return Project(model=StructuralModel(load_cases=list(cases), load_combinations=manual))


def test_c26_static_warning_until_regeneration():
    from tests.test_rsa_case import _frame_2d
    from struct_agent import run_analysis
    p = _frame_2d()
    assert generate_load_combinations(p).ok
    live = next(c for c in p.model.load_cases if c.load_type == "live")
    p.model.load_cases.append(live.model_copy(deep=True, update={"id": "Late"}))
    before = p.model.model_dump()["load_combinations"]
    result = run_analysis(p, analysis_case_id="S")
    assert result.ok, result.error
    warning = "Loaded patterns outside all combinations: Late. Please generate the combinations again: generated combinations are built by load type."
    assert warning in result.data["warnings"]
    assert p.model.model_dump()["load_combinations"] == before
    assert generate_load_combinations(p).ok
    after = run_analysis(p, analysis_case_id="S")
    assert after.ok and ("warnings" not in after.data or warning not in after.data["warnings"])


def test_c26_generator_warns_about_uncovered_duplicate():
    from struct_core import PointLoad
    p = _project(LoadCase(id="DEAD", load_type="dead"), LoadCase(id="Roof", load_type="roof_live"),
                 LoadCase(id="Annex", load_type="roof_live", point_loads=[PointLoad(node_id=1, fy=-2.)]))
    out = generate_load_combinations(p)
    assert out.ok, out.error
    assert any("Annex" in w and "generate the combinations again" in w for w in out.data["warnings"])


def test_c26_rsa_envelope_solves_fluid_and_refuses_soil():
    from tests.test_run_inputs import frame, USER_SPECTRUM, run_response_spectrum
    p = frame()
    live = next(c for c in p.model.load_cases if c.load_type == "live")
    tank = live.model_copy(deep=True, update={"id": "Tank", "load_type": "fluid"})
    p.model.load_cases.append(tank)
    from struct_agent.tools.loads import define_mass_source
    assert define_mass_source(p, factors={"Dead": 1.0}).ok
    rsa = run_response_spectrum(p, analysis_case_id="RS", spectrum="user", spectrum_curve=USER_SPECTRUM)
    assert rsa.ok, rsa.error
    assert "RS_Tank" in p.analysis_results
    from struct_agent.tools.design import service_result_keys, _service_results
    keys = service_result_keys(p, p.analysis_results["RS_design"])
    assert keys["Tank"] == "RS_Tank"
    assert "RS_Tank" in _service_results(p, keys)[1]
    tank.load_type = "soil"
    refused = run_response_spectrum(p, analysis_case_id="RS2", spectrum="user", spectrum_curve=USER_SPECTRUM)
    assert not refused.ok and "Tank" in refused.error.message and "2.3.1" in refused.error.message


def test_c26_service_refusal_is_reported():
    from struct_agent.tools.analysis import run_analysis
    from struct_agent.tools.design import run_design
    from test_roll_angle_180 import _portal_project

    p = _portal_project(0.)
    next(lc for lc in p.model.load_cases if lc.id == "LIVE").load_type = "temperature"
    assert run_analysis(p, analysis_case_id="ENV").ok
    result = run_design(p, design_case_id="DES", analysis_case_id="ENV")
    assert result.ok, result.error
    assert result.data["foundations"]["not_checked"]
    assert "LIVE" in result.data["foundations"]["reason"]


def test_tool_keeps_manual_combinations_and_returns_created_replaced_kept():
    project = _project(LoadCase(id="DEAD", load_type="dead"))
    first = generate_load_combinations(project)
    assert first.ok, first.error
    assert first.data["kept_combination_ids"] == ["SERV1"]
    assert first.data["replaced_combination_ids"] == []
    created = first.data["created_combination_ids"]
    assert len(created) == first.data["n_combinations"] == 1

    project.model.load_cases.append(LoadCase(id="LIVE", load_type="live"))
    second = generate_load_combinations(project)
    assert second.ok, second.error
    assert second.data["replaced_combination_ids"] == created
    assert second.data["kept_combination_ids"] == ["SERV1"]
    ids = [str(c.id) for c in project.model.load_combinations]
    assert ids == ["SERV1"] + second.data["created_combination_ids"]
    factors = [{f.load_case_id: f.factor for f in c.factors} for c in project.model.load_combinations[1:]]
    assert {"DEAD": 1.4} in factors and {"DEAD": 1.2, "LIVE": 1.6} in factors
    assert any("SERV1" in m for m in second.data["messages"])


def test_tool_refuses_a_manual_id_clash_and_leaves_the_project_unchanged():
    project = _project(LoadCase(id="DEAD", load_type="dead"), manual_ids=("SERV1", "COMB_1.4D"))
    before = project.model_dump()
    res = generate_load_combinations(project)
    assert not res.ok
    assert "COMB_1.4D" in res.error.message and "no tool that removes" in res.error.message
    assert "Loads → Combinations → Define…" in res.error.message
    assert "Model > Load Combinations" not in res.error.message
    assert project.model_dump() == before


@pytest.mark.parametrize("pattern, field, cause", [
    ("WIND", "direction", "pattern WIND has no direction"),
    ("LIVE", "load_type", "untyped pattern LIVE"),
])
def test_run_design_without_pattern_data_designs_the_members_and_reports_footings_not_checked(pattern, field, cause):
    """run_design builds the ASCE 7-22 §2.4 service combinations of the footing check with generate_combinations,
    which never guesses a pattern's type or a wind pattern's direction from its ID: without them, the members are
    designed and the footing check is reported as not checked, with a reason that names the cause, in the result
    and in the governing summary."""
    from struct_agent.tools.analysis import run_analysis
    from struct_agent.tools.design import run_design
    from test_roll_angle_180 import _portal_project

    project = _portal_project(0.0)
    setattr(next(lc for lc in project.model.load_cases if lc.id == pattern), field, None)
    assert run_analysis(project, analysis_case_id="ENV").ok
    res = run_design(project, design_case_id="DES", analysis_case_id="ENV")
    assert res.ok, res.error
    design = project.design_results["DES"]
    members = [r for r in design.element_results.values() if r.member_type in ("beam", "column")]
    assert len(members) == 3 and not any(r.member_type == "footing" for r in design.element_results.values())
    foundations = res.data["foundations"]
    assert foundations["designed"] is False and foundations["not_checked"] is True
    assert foundations["reason"].startswith(f"Footings not checked: {cause}.")
    assert "set_load_pattern_types" in foundations["reason"] and "Loads → Load Patterns…" in foundations["reason"]
    assert "Model > Load Patterns" not in foundations["reason"]
    assert foundations["reason"] in res.data["notes"]
    assert res.data["governing_member_type"] in ("beam", "column")


def test_rsa_design_envelope_refuses_an_untyped_gravity_pattern():
    """The response spectrum design envelope (ASCE 7-22 §2.3.6 with the spectral E) reads the gravity patterns by
    their stated load type; an untyped pattern named 'Live' is refused, not taken for a live pattern by its ID."""
    from struct_agent.tools.dynamics import run_response_spectrum
    from struct_agent.tools.loads import apply_gravity_loads, define_mass_source
    from struct_agent.tools.model import create_frame_model
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = create_frame_model(fc=27580.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.2,
                              dimension="2d").data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0).ok
    # A stated mass source, so the automatic §12.7.2 one (which refuses an untyped pattern too) is not built
    assert define_mass_source(proj, factors={"Dead": 1.0}).ok
    next(lc for lc in proj.model.load_cases if lc.id == "Live").load_type = None
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", direction="x")
    assert not res.ok
    assert res.error.error_type == "design_envelope_failed"
    assert "without a load_type: ['Live']" in res.error.message


def test_tool_refuses_untyped_and_undirected_patterns():
    project = _project(LoadCase(id="DEAD"), LoadCase(id="Wind_Y", load_type="wind"))
    res = generate_load_combinations(project)
    assert not res.ok
    assert "['DEAD']" in res.error.message and "Wind_Y (wind, direction None)" in res.error.message
    assert [str(c.id) for c in project.model.load_combinations] == ["SERV1"]
