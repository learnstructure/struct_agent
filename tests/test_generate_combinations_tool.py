"""
generate_load_combinations keeps the combinations it did not create, reports the IDs created, replaced, and kept,
and refuses a clash or an untyped pattern before the project changes (ROADMAP.md §2, step C5 of studio Phase 2).
Factors: ASCE 7-22 §2.3.1 combinations 1 and 2 (1.4D; 1.2D + 1.6L).
"""

import pytest
from struct_core import LoadPattern, CombinationFactor, LoadCombination, Project, StructuralModel

from struct_agent.tools.loads import generate_load_combinations
from rsa_helpers import run_design_rsa


def _project(*cases: LoadPattern, manual_ids=("SERV1",)) -> Project:
    manual = [LoadCombination(id=cid, kind="service", factors=[CombinationFactor(case_id="DEAD", factor=1.0)])
              for cid in manual_ids]
    return Project(units="kN, m", model=StructuralModel(load_patterns=list(cases), load_combinations=manual))


def test_c26_static_warning_until_regeneration():
    from tests.test_rsa_case import _frame_2d
    from struct_agent import run_analysis
    p = _frame_2d()
    assert generate_load_combinations(p).ok
    live = next(c for c in p.model.load_patterns if c.load_type == "live")
    p.model.load_patterns.append(live.model_copy(deep=True, update={"id": "Late"}))
    before = p.model.model_dump()["load_combinations"]
    result = run_analysis(p)
    assert result.ok, result.error
    warning = "Loaded patterns outside all combinations: Late. Please generate the combinations again: generated combinations are built by load type."
    assert warning in result.data["warnings"]
    assert p.model.model_dump()["load_combinations"] == before
    assert generate_load_combinations(p).ok
    after = run_analysis(p)
    assert after.ok and ("warnings" not in after.data or warning not in after.data["warnings"])


def test_c26_generator_warns_about_uncovered_duplicate():
    from struct_core import PointLoad
    p = _project(LoadPattern(id="DEAD", load_type="dead"), LoadPattern(id="Roof", load_type="roof_live"),
                 LoadPattern(id="Annex", load_type="roof_live", point_loads=[PointLoad(node_id=1, fy=-2.)]))
    out = generate_load_combinations(p)
    assert out.ok, out.error
    assert any("Annex" in w and "generate the combinations again" in w for w in out.data["warnings"])


def test_c26_rsa_envelope_solves_fluid_and_refuses_soil():
    from struct_agent.tools.analysis import run_analysis
    from tests.test_run_inputs import frame, run_response_spectrum
    p = frame()
    live = next(c for c in p.model.load_patterns if c.load_type == "live")
    tank = live.model_copy(deep=True, update={"id": "Tank", "load_type": "fluid"})
    p.model.load_patterns.append(tank)
    from struct_agent.tools.loads import define_mass_source
    assert define_mass_source(p, factors={"Dead": 1.0}).ok
    from rsa_fixture import visible_rsa
    visible_rsa(p, "RS", source="Default")
    assert run_analysis(p).ok
    assert "Tank" in p.analysis_results
    rsa = run_response_spectrum(p, mass_source="Default", analysis_case_id="RS")
    assert rsa.ok, rsa.error
    from struct_agent.tools.design import service_result_keys, _service_results
    keys = service_result_keys(p, ("RS",))
    assert keys["Tank"] == "Tank"
    assert "Tank" in _service_results(p, keys)[1]


def test_c26_service_refusal_is_reported():
    from struct_agent.tools.analysis import run_analysis
    from struct_agent.tools.design import run_design
    from test_roll_angle_180 import _portal_project

    p = _portal_project(0.)
    next(lc for lc in p.model.load_patterns if lc.id == "LIVE").load_type = "temperature"
    assert run_analysis(p).ok
    result = run_design(p, design_case_id="DES")
    assert result.ok, result.error
    assert result.data["foundations"]["not_checked"]
    assert "LIVE" in result.data["foundations"]["reason"]


def test_tool_keeps_manual_combinations_and_returns_created_replaced_kept():
    project = _project(LoadPattern(id="DEAD", load_type="dead"))
    first = generate_load_combinations(project)
    assert first.ok, first.error
    assert first.data["kept_combination_ids"] == ["SERV1"]
    assert first.data["replaced_combination_ids"] == []
    created = first.data["created_combination_ids"]
    assert len(created) == first.data["n_combinations"] == 2
    assert "ENV_STRENGTH" in created

    project.model.load_patterns.append(LoadPattern(id="LIVE", load_type="live"))
    second = generate_load_combinations(project)
    assert second.ok, second.error
    assert second.data["replaced_combination_ids"] == created
    assert second.data["kept_combination_ids"] == ["SERV1"]
    ids = [str(c.id) for c in project.model.load_combinations]
    assert ids == ["SERV1"] + second.data["created_combination_ids"]
    factors = [{f.case_id: f.factor for f in c.factors} for c in project.model.load_combinations[1:]
               if c.combination_type == "linear_add"]
    assert {"DEAD": 1.4} in factors and {"DEAD": 1.2, "LIVE": 1.6} in factors
    assert any("SERV1" in m for m in second.data["messages"])


def test_tool_refuses_a_manual_id_clash_and_leaves_the_project_unchanged():
    project = _project(LoadPattern(id="DEAD", load_type="dead"), manual_ids=("SERV1", "COMB_1.4D"))
    before = project.model_dump()
    res = generate_load_combinations(project)
    assert not res.ok
    assert "COMB_1.4D" in res.error.message and "no tool that removes" in res.error.message
    assert "Loads → Combinations → Define…" in res.error.message
    assert "Model > Load Combinations" not in res.error.message
    assert project.model_dump() == before


@pytest.mark.parametrize("pattern, field, cause", [
    ("WIND", "direction", "pattern WIND has no direction"),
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
    setattr(next(lc for lc in project.model.load_patterns if lc.id == pattern), field, None)
    assert run_analysis(project).ok
    res = run_design(project, design_case_id="DES")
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


def test_a_gravity_pattern_cannot_lose_its_load_type():
    """The response spectrum run reads the gravity patterns by their stated load type. D27 S2: the type is required,
    so removing it is refused at once and no run meets an untyped pattern."""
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
    with pytest.raises(ValueError, match="load_type"):
        next(lc for lc in proj.model.load_patterns if lc.id == "Live").load_type = None
    res = run_design_rsa(proj, mass_source="Default", analysis_case_id="RSA", direction="x")
    assert res.ok, res.error


def test_tool_refuses_undirected_patterns():
    project = _project(LoadPattern(load_type="dead", id="DEAD"), LoadPattern(id="Wind_Y", load_type="wind"))
    res = generate_load_combinations(project)
    assert not res.ok
    assert "Wind_Y (wind, direction None)" in res.error.message
    assert [str(c.id) for c in project.model.load_combinations] == ["SERV1"]
