"""
Optional target pattern IDs of the load tools (ROADMAP §2): apply_gravity_loads (dead_case_id,
live_case_id, partition_case_id, super_dead_case_id of D17), apply_seismic_loads (seismic_case_id), apply_wind_loads (wind_case_id), and
apply_roof_loads (snow_case_id, roof_live_case_id). Loads go into the named patterns, the generator's
own IDs apply when omitted, colliding targets are refused, and later stages use the named patterns.

Expected combinations follow ASCE 7-22 §2.3.1 (1a 1.4D, 2a 1.2D + 1.6L, 3a 1.2D + 1.6Lr + L,
5a 0.9D + 1.0W) and §2.3.6 (7. 0.9D - Ev + Eh, Ev = 0.2 SDS D by §12.4.2.2).
"""

from struct_core import LoadPattern, PointLoad

from struct_agent import (
    apply_gravity_loads,
    apply_seismic_loads,
    apply_roof_loads,
    apply_wind_loads,
    generate_load_combinations,
    set_seismic_criteria,
)
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.generated_loads import recompute_generated_loads
from struct_agent.tools.model import modify_project

from test_loads_integration import _build_3d_frame, _build_bare_frame

_CRITERIA = dict(sds=0.75, sd1=0.40, s1=0.4, system_type="rc_smf", redundancy_factor=1.0)


def _factor_sets(project) -> list:
    return [{f.case_id: f.factor for f in c.factors} for c in project.model.load_combinations]


def _types(project) -> dict:
    return {lc.id: lc.load_type for lc in project.model.load_patterns}


# ── apply_gravity_loads ────────────────────────────────────────────────────────

def test_gravity_tool_loads_custom_patterns_and_combinations_use_them():
    project = _build_bare_frame()
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              dead_case_id="SW", live_case_id="LL", partition_case_id="PW", super_dead_case_id="SDL")
    assert res.ok, res.error
    assert (res.data["dead_case_id"], res.data["live_case_id"], res.data["partition_weight_case_id"],
            res.data["super_dead_case_id"]) == ("SW", "LL", "PW", "SDL")
    assert res.data["total_dead_load"] > res.data["total_super_dead_load"] > 0 and res.data["total_partition_weight"] > 0
    assert "defaults_applied" not in res.data  # the superimposed dead target was given
    assert _types(project) == {"SW": "dead", "SDL": "super_dead", "LL": "live", "PW": "partition"}

    combos = generate_load_combinations(project)
    assert combos.ok, combos.error
    factor_sets = _factor_sets(project)
    # ASCE 7-22 §2.3.1: the superimposed dead pattern is dead load D, at the factor of the self-weight
    assert {"SW": 1.4, "SDL": 1.4} in factor_sets
    assert {"SW": 1.2, "SDL": 1.2, "LL": 1.6} in factor_sets


def test_gravity_tool_default_ids_when_omitted():
    project = _build_bare_frame()
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert res.ok, res.error
    assert (res.data["dead_case_id"], res.data["live_case_id"], res.data["partition_weight_case_id"]) == (
        "Dead", "Live", "PartitionWeight")


def test_gravity_tool_reports_no_partition_case_when_none_is_created():
    """Regression: the partition case was found by the fixed ID 'PartitionWeight', not from the call."""
    project = _build_bare_frame()
    project.model.load_patterns.append(LoadPattern(id="PartitionWeight", load_type="partition"))
    # Live load 4.0 kPa >= 3.83 kPa: no partition provision is required (ASCE 7-22 §4.3.2 Exception)
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              custom_live_load=4.0, partition_case_id="PW")
    assert res.ok, res.error
    assert res.data["partition_weight_case_id"] is None
    assert "total_partition_weight" not in res.data


def test_gravity_tool_refuses_a_target_of_another_load_type():
    project = _build_bare_frame()
    project.model.load_patterns.append(LoadPattern(id="EQ", load_type="seismic", direction="x", point_loads=[PointLoad(node_id=2, fx=5.0)]))
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              dead_case_id="EQ")
    assert not res.ok
    assert "load type 'seismic'" in res.error.message
    assert [lc.id for lc in project.model.load_patterns] == ["EQ"]


def test_gravity_tool_refuses_duplicate_targets():
    project = _build_bare_frame()
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              live_case_id="Q", partition_case_id="Q")
    assert not res.ok
    assert "name the same load pattern" in res.error.message
    assert project.model.load_patterns == []


# ── apply_seismic_loads ────────────────────────────────────────────────────────

def test_lateral_tool_loads_custom_patterns_and_combinations_use_them():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    assert set_seismic_criteria(project, **_CRITERIA).ok
    res = apply_seismic_loads(project, mass_source_id="MS_ASCE7", seismic_case_id="E")
    assert res.ok, res.error
    assert res.data["seismic_case_ids"] == ["E_X", "E_Y"]
    wind = apply_wind_loads(project, wind_speed=40.0, tributary_width=5.0, wind_case_id="W")
    assert wind.ok, wind.error
    assert wind.data["wind_case_ids"] == ["W_X", "W_Y"]
    assert list(project.model.elf_patterns()) == ["E_X", "E_Y"]

    assert generate_load_combinations(project).ok
    factor_sets = _factor_sets(project)
    for wind in ("W_X", "W_Y"):
        assert {"Dead": 0.9, "Superimposed Dead": 0.9, wind: 1.0} in factor_sets  # 5a
    for seismic in ("E_X", "E_Y"):
        # 7. 0.9D - Ev + Eh with Ev = 0.2 SDS D (§12.4.2.2, SDS = 0.75 from criteria): 0.75 D
        assert {"Dead": 0.75, "Superimposed Dead": 0.75, seismic: 1.0} in factor_sets


def test_lateral_tool_default_ids_when_omitted():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    assert set_seismic_criteria(project, **_CRITERIA).ok
    res = apply_seismic_loads(project, mass_source_id="MS_ASCE7")
    assert res.ok, res.error
    assert res.data["seismic_case_ids"] == ["EQ_X", "EQ_Y"]
    wind = apply_wind_loads(project, wind_speed=40.0, tributary_width=5.0)
    assert wind.ok, wind.error
    assert wind.data["wind_case_ids"] == ["Wind_X", "Wind_Y"]


def test_lateral_tool_refuses_a_target_of_another_load_type():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    assert set_seismic_criteria(project, **_CRITERIA).ok
    res = apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x", seismic_case_id="Live")
    assert not res.ok
    assert "load type 'live'" in res.error.message
    assert not project.model.elf_patterns()


def test_wind_tool_refuses_the_seismic_patterns_as_its_target():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    assert set_seismic_criteria(project, **_CRITERIA).ok
    assert apply_seismic_loads(project, mass_source_id="MS_ASCE7", seismic_case_id="LAT").ok
    seismic = {lc.id: lc.model_dump() for lc in project.model.load_patterns if lc.id.startswith("LAT")}
    res = apply_wind_loads(project, wind_speed=40.0, tributary_width=5.0, wind_case_id="LAT")
    assert not res.ok
    assert "load type 'seismic'" in res.error.message
    assert {lc.id: lc.model_dump() for lc in project.model.load_patterns if lc.id.startswith("LAT")} == seismic


def test_member_resize_recomputes_elf_into_the_custom_patterns():
    """The stored ELF inputs are recomputed into the engineer's patterns, not into EQ_X and EQ_Y."""
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    assert set_seismic_criteria(project, **_CRITERIA).ok
    assert apply_seismic_loads(project, mass_source_id="MS_ASCE7", seismic_case_id="E").ok
    assert modify_project(project, sections=[{"id": "COL", "b": 0.60, "h": 0.60}]).ok
    report = recompute_generated_loads(project)
    assert sorted(report["elf"]) == ["E_X", "E_Y"]
    assert all(entry["changed"] for entry in report["elf"].values())
    assert not {"EQ_X", "EQ_Y"} & set(_types(project))


# ── apply_roof_loads ───────────────────────────────────────────────────────────

def test_roof_tool_loads_custom_patterns_and_combinations_use_them():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    res = apply_roof_loads(project, ground_snow_load=1.5, one_way_span="y",
                           thermal_condition="unheated", snow_case_id="S1", roof_live_case_id="LR1")
    assert res.ok, res.error
    assert res.data["pattern_ids"] == ["S1", "LR1"]
    assert (_types(project)["S1"], _types(project)["LR1"]) == ("snow", "roof_live")
    assert generate_load_combinations(project).ok
    assert {"Dead": 1.2, "Superimposed Dead": 1.2, "LR1": 1.6, "Live": 1.0} in _factor_sets(project)


def test_roof_tool_default_ids_when_omitted():
    project = _build_3d_frame()
    res = apply_roof_loads(project, ground_snow_load=1.5, one_way_span="y", thermal_condition="unheated")
    assert res.ok, res.error
    assert res.data["pattern_ids"] == ["Snow", "RoofLive"]


def test_roof_tool_refuses_type_mismatch_and_duplicates():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    res = apply_roof_loads(project, one_way_span="y", roof_live_case_id="Live")
    assert not res.ok and "load type 'live'" in res.error.message
    res = apply_roof_loads(project, ground_snow_load=1.5, one_way_span="y", thermal_condition="unheated",
                           snow_case_id="R", roof_live_case_id="R")
    assert not res.ok and "name the same load pattern" in res.error.message
    assert sorted(_types(project)) == ["Dead", "Live", "PartitionWeight", "Superimposed Dead"]


# ── Schemas and later stages ───────────────────────────────────────────────────

def test_tool_schemas_expose_the_target_ids():
    props = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in get_tool_schemas()}
    assert {"dead_case_id", "live_case_id", "partition_case_id"} <= set(props["apply_gravity_loads"])
    assert "seismic_case_id" in props["apply_seismic_loads"] and "wind_case_id" not in props["apply_seismic_loads"]
    assert "wind_case_id" in props["apply_wind_loads"] and "seismic_case_id" not in props["apply_wind_loads"]
    for name in ("apply_gravity_loads", "apply_seismic_loads", "apply_wind_loads"):
        for key in ("dead_case_id", "live_case_id", "partition_case_id", "seismic_case_id", "wind_case_id"):
            assert "default" not in props[name].get(key, {})


def test_response_spectrum_design_envelope_uses_a_superimposed_dead_target_pattern():
    """Regression: the RSA design envelope found gravity patterns by ID keywords and missed a
    'super_dead' pattern named 'Finishes', so no design envelope was built."""
    from struct_agent.tools.dynamics import run_response_spectrum
    from struct_agent.tools.model import create_frame_model

    proj = create_frame_model(fc=27580.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.2,
                              dimension="2d").data["project"]
    proj.model.load_patterns.append(LoadPattern(id="Finishes", load_type="super_dead"))
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                               super_dead_case_id="Finishes", live_case_id="Occupancy").ok
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, s1=0.4, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    from rsa_fixture import visible_rsa
    from struct_agent import evaluate_combination, run_analysis
    visible_rsa(proj, "RSA", modes=6)
    assert run_analysis(proj).ok
    res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA")
    assert res.ok, res.error
    assert {"Finishes", "Occupancy", "RSA"} <= set(proj.analysis_results)
    assert not {"RSA_Finishes", "RSA_Occupancy", "RSA_design"} & set(proj.analysis_results)
    env_combo = next(c for c in proj.model.load_combinations if c.id == "ENV_STRENGTH")
    env, needs = evaluate_combination(proj, env_combo)
    assert not needs and env is not None


# ── Existing patterns and self-weight (rules of struct_load.engine.target_patterns) ──

def test_gravity_tool_refuses_a_pattern_with_manual_loads_and_offers_existing_load_choices():
    from struct_core import DistributedLoad

    project = _build_bare_frame()
    project.model.load_patterns.append(
        LoadPattern(id="Live", load_type="live", element_loads=[DistributedLoad(element_id=2, wy=-4.0)]))
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert not res.ok
    assert "'Live' holds 1 loads the gravity generator did not create." in (
        res.error.message)
    assert "existing_loads='add'" in res.error.message
    assert [lc.id for lc in project.model.load_patterns] == ["Live"]
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              live_case_id="Live_gravity")
    assert res.ok, res.error


def test_lateral_and_roof_tools_rerun_into_their_own_patterns():
    project = _build_3d_frame()
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0).ok
    assert set_seismic_criteria(project, **_CRITERIA).ok
    for _ in range(2):
        assert apply_seismic_loads(project, mass_source_id="MS_ASCE7").ok
        assert apply_wind_loads(project, wind_speed=40.0, tributary_width=5.0).ok
        assert apply_roof_loads(project, ground_snow_load=1.5, one_way_span="y", thermal_condition="unheated").ok
    assert sorted(_types(project)) == ["Dead", "EQ_X", "EQ_Y", "Live", "PartitionWeight", "RoofLive", "Snow",
                                       "Superimposed Dead", "Wind_X", "Wind_Y"]


def test_gravity_tool_states_that_a_super_dead_target_keeps_its_type():
    project = _build_bare_frame()
    project.model.load_patterns.append(LoadPattern(id="SDL", load_type="super_dead"))
    # partition_weight at the §12.7.2 item 2 minimum: no partition message, so the super_dead note is the only one
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              dead_case_id="SDL", partition_weight=0.48, include_self_weight=False)
    assert res.ok, res.error
    assert res.data["messages"] == [
        "Load pattern 'SDL' keeps its load type super_dead and now carries the dead loads: the superimposed dead "
        "load."]
    assert _types(project)["SDL"] == "super_dead"


def test_self_weight_tools_refuse_a_second_self_weight_pattern():
    from struct_agent import apply_self_weight

    project = _build_bare_frame()
    assert apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    res = apply_self_weight(project, target_case_id="SW")
    assert not res.ok and "load pattern(s) ['Dead'] already carry it" in res.error.message
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              dead_case_id="D2", live_case_id="L2", partition_case_id="P2")
    assert not res.ok and "load pattern(s) ['Dead'] already carry it" in res.error.message
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                              dead_case_id="D2", live_case_id="L2", partition_case_id="P2", include_self_weight=False)
    assert res.ok, res.error


def test_gravity_rerun_after_a_member_resize_keeps_its_pattern():
    """The resize recomputes the self-weight loads; they keep the gravity mark, so a rerun may replace them."""
    from struct_agent import modify_project

    project = _build_bare_frame()
    assert apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert modify_project(project, sections=[{"id": "BEAM", "b": 0.3, "h": 0.5}]).ok
    dead = next(lc for lc in project.model.load_patterns if lc.id == "Dead")
    assert {dl.generated_by for dl in dead.element_loads if dl.is_self_weight} == {"gravity"}
    res = apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert res.ok, res.error
