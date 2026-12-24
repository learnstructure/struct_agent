"""Part B tests: C4 roof inputs, SnowRecord p_f tracking into ELF W, mass source units, and area-load marker."""

from __future__ import annotations

import inspect

import pytest
from struct_core import AreaLoad, DistributedLoad, LoadPattern, SnowRecord

from struct_agent import defaults
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.loads import apply_gravity_loads, apply_roof_loads, apply_seismic_loads, distribute_area_loads
from struct_agent.tools.model import create_frame_model, modify_project
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _portal(units: str = "kN, m"):
    if units == "lbf, ft":
        kwargs = dict(
            fc=576000.0,
            unit_weight=150.0,
            bay_width=20.0,
            story_height=12.0,
            col_b=1.3,
            col_h=1.3,
            beam_b=1.0,
            beam_h=1.6,
        )
    else:
        kwargs = dict(
            fc=27580.0,
            unit_weight=24.0,
            bay_width=6.0,
            story_height=3.5,
            col_b=0.4,
            col_h=0.4,
            beam_b=0.3,
            beam_h=0.5,
        )
    res = create_frame_model(
        num_bays=1,
        num_stories=1,
        dimension="2d",
        units=units,
        **kwargs,
    )
    assert res.ok, res.error
    return res.data["project"]


def _3d_frame():
    res = create_frame_model(
        fc=27580.0,
        unit_weight=24.0,
        bays_x=1,
        bay_width_x=6.0,
        bays_y=1,
        bay_width_y=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        units="kN, m",
    )
    assert res.ok, res.error
    return res.data["project"]


def test_apply_roof_loads_uses_seismic_criteria_risk_category_refuses_mismatch_and_reports_default():
    assert not hasattr(defaults, "THERMAL_FACTOR_CT")

    # Without seismic_criteria: RISK_CATEGORY default II applies and is reported; C_t is NOT defaulted
    plain = _portal()
    res_def = apply_roof_loads(plain, tributary_width=5.0, ground_snow_load=1.8, thermal_factor_ct=1.0)
    assert res_def.ok, res_def.error
    assert res_def.data["snow"]["flat_roof_snow_load"] == pytest.approx(1.44)  # Table 7.3-4 RC II pm,max
    assert res_def.data["snow"]["risk_category"] == {"value": "II", "source": defaults.RISK_CATEGORY.source}
    def_names = {d["name"] for d in res_def.data["defaults_applied"]}
    assert def_names == {"risk_category", "exposure_factor_ce"}
    assert "thermal_factor_ct" not in def_names
    assert {d.name for d in plain.defaults_applied} >= {"risk_category", "exposure_factor_ce"}

    # With Project.seismic_criteria risk_category='IV': reads IV (pm,max=1.92 -> pf=pg=1.8 kPa) and does not report default
    crit_proj = _portal()
    assert set_seismic_criteria(crit_proj, sds=1.0, sd1=0.6, s1=0.4, risk_category="IV", system_type="rc_smf",
                                redundancy_factor=1.0).ok
    res_crit = apply_roof_loads(crit_proj, tributary_width=5.0, ground_snow_load=1.8, thermal_factor_ct=1.0)
    assert res_crit.ok, res_crit.error
    assert res_crit.data["snow"]["flat_roof_snow_load"] == pytest.approx(1.8)
    assert res_crit.data["snow"]["risk_category"] == {"value": "IV", "source": "Project.seismic_criteria"}
    assert {d["name"] for d in res_crit.data["defaults_applied"]} == {"exposure_factor_ce"}

    # Stated risk_category differing from Project.seismic_criteria is refused and leaves model unchanged
    before = crit_proj.model.model_copy(deep=True)
    refused = apply_roof_loads(crit_proj, tributary_width=5.0, ground_snow_load=1.8,
                               thermal_factor_ct=1.0, risk_category="II")
    assert not refused.ok and "differs from Project.seismic_criteria.risk_category='IV'" in refused.error.message
    assert crit_proj.model == before


def test_apply_roof_loads_computes_ct_from_tables_supports_override_and_refuses_bad_inputs():
    # US customaries (lbf, ft): Table 7.3-3 hand values and Eq. 7.3-1 pf
    us = _portal("lbf, ft")
    r_30 = apply_roof_loads(us, tributary_width=15.0, ground_snow_load=25.0,
                            thermal_condition="heated_unventilated", roof_r_value=30.0)
    assert r_30.ok, r_30.error
    assert r_30.data["snow"]["thermal_factor_ct"]["value"] == pytest.approx(1.155)
    assert "Table 7.3-3" in r_30.data["snow"]["thermal_factor_ct"]["table"]
    assert r_30.data["snow"]["roof_r_value"] == {"value": 30.0, "unit": "h·ft²·°F/Btu"}
    assert r_30.data["snow"]["exposure_factor_ce"]["value"] == 1.0

    # R=25, pg=40 psf -> Ct=1.07; with Ce=1.2, pf = 0.7 * 1.2 * 1.07 * 40 = 35.952 psf (> pm=30 psf)
    r_25 = apply_roof_loads(us, tributary_width=15.0, ground_snow_load=40.0, exposure_factor_ce=1.2,
                            thermal_condition="heated_unventilated", roof_r_value=25.0)
    assert r_25.ok, r_25.error
    assert r_25.data["snow"]["thermal_factor_ct"]["value"] == pytest.approx(1.07)
    assert r_25.data["snow"]["flat_roof_snow_load"] == pytest.approx(0.7 * 1.2 * 1.07 * 40.0)

    # R=60 -> 1.2 (Note b); pg=5 psf -> 1.20 (first column clamp)
    assert apply_roof_loads(us, tributary_width=15.0, ground_snow_load=40.0,
                            thermal_condition="heated_unventilated", roof_r_value=60.0).data["snow"]["thermal_factor_ct"]["value"] == pytest.approx(1.2)
    assert apply_roof_loads(us, tributary_width=15.0, ground_snow_load=5.0,
                            thermal_condition="heated_unventilated", roof_r_value=20.0).data["snow"]["thermal_factor_ct"]["value"] == pytest.approx(1.20)

    # SI (kN, m): R=5.28 m²·K/W, pg=1.44 kPa -> Ct=1.14
    si = _portal("kN, m")
    r_si = apply_roof_loads(si, tributary_width=5.0, ground_snow_load=1.44,
                            thermal_condition="heated_unventilated", roof_r_value=5.28)
    assert r_si.ok, r_si.error
    assert r_si.data["snow"]["thermal_factor_ct"]["value"] == pytest.approx(1.14)
    assert r_si.data["snow"]["roof_r_value"] == {"value": 5.28, "unit": "m²·K/W"}

    # Table 7.3-2 fixed conditions: unheated 1.2, freezer 1.3, greenhouse 0.85 (with pg=4.0 kPa so Eq. 7.3-1 governs)
    for cond, expected_ct in (("unheated", 1.2), ("freezer", 1.3), ("greenhouse", 0.85)):
        res_c = apply_roof_loads(si, tributary_width=5.0, ground_snow_load=4.0, thermal_condition=cond)
        assert res_c.ok, res_c.error
        assert res_c.data["snow"]["thermal_condition"] == cond
        assert res_c.data["snow"]["thermal_factor_ct"]["value"] == pytest.approx(expected_ct)
        assert res_c.data["snow"]["flat_roof_snow_load"] == pytest.approx(0.7 * 1.0 * expected_ct * 4.0)

    # Stated thermal_factor_ct overrides (clears C_e default when C_e is also given)
    override = apply_roof_loads(
        si,
        tributary_width=5.0,
        ground_snow_load=3.0,
        exposure_factor_ce=1.2,
        thermal_factor_ct=1.1,
    )
    assert override.ok, override.error
    assert override.data["snow"]["flat_roof_snow_load"] == pytest.approx(0.7 * 1.2 * 1.1 * 3.0)
    assert override.data["snow"]["exposure_factor_ce"] == {"value": 1.2, "source": "given"}
    assert override.data["snow"]["thermal_factor_ct"] == {"value": 1.1, "source": "given"}
    assert override.data["snow"]["thermal_condition"] is None
    assert override.data["defaults_applied"] == [defaults.RISK_CATEGORY.record().model_dump()]
    assert not ({"exposure_factor_ce", "thermal_factor_ct"} & {d.name for d in si.defaults_applied})
    snow_lc = next(lc for lc in si.model.load_patterns if lc.id == "Snow")
    assert snow_lc.snow_record is not None
    assert snow_lc.snow_record.flat_roof_snow_load == pytest.approx(2.772)
    assert snow_lc.snow_record.ground_snow_load == 3.0
    assert snow_lc.snow_record.exposure_factor_ce == 1.2
    assert snow_lc.snow_record.thermal_factor_ct == 1.1
    assert snow_lc.snow_record.thermal_condition is None
    assert snow_lc.snow_record.roof_r_value is None

    # Refusals: both stated, neither stated, heated_unventilated without R-value
    both = apply_roof_loads(si, tributary_width=5.0, ground_snow_load=3.0,
                            thermal_condition="unheated", thermal_factor_ct=1.2)
    assert not both.ok and "not both" in both.error.message
    neither = apply_roof_loads(si, tributary_width=5.0, ground_snow_load=3.0)
    assert not neither.ok and "no default for C_t" in neither.error.message
    no_r = apply_roof_loads(si, tributary_width=5.0, ground_snow_load=3.0, thermal_condition="heated_unventilated")
    assert not no_r.ok and "roof_r_value is required" in no_r.error.message


def test_elf_reads_pf_from_snow_record_recomputes_after_resize_and_handles_light_and_manual_snow():
    # Self-weight above base: beam 0.3*0.5*6*24 = 21.6 kN; 2 half-columns 2*(0.4*0.4*1.75*24) = 13.44 kN -> 35.04 kN
    w_sw = 21.6 + 13.44

    # Case 1: Heavy snow pf > 45 psf (pg = 4.0 kPa, R=3.52 m^2*K/W -> Ct=1.0 -> pf = 2.8 kPa > 2.1546 kPa):
    # 15% of 2.8*5*6 = 84 kN -> +12.6 kN
    heavy = _portal()
    assert set_seismic_criteria(heavy, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    roof_hi = apply_roof_loads(heavy, tributary_width=5.0, ground_snow_load=4.0,
                               thermal_condition="heated_unventilated", roof_r_value=3.52)
    assert roof_hi.ok, roof_hi.error
    # D17: the generated MS_ASCE7 follows the new snow pattern at 15% and the roof tool reports why
    assert "Mass source MS_ASCE7 updated: Snow added ×0.15." in roof_hi.data["messages"]
    assert any("from snow pattern 'Snow' record" in m and "exceeds 45 psf" in m for m in roof_hi.data["messages"])
    res_hi = apply_seismic_loads(heavy, mass_source_id="MS_ASCE7", direction="x")
    assert res_hi.ok, res_hi.error
    assert res_hi.data["mass_source"] == "MS_ASCE7"
    assert res_hi.data["seismic_weight"]["x"] == pytest.approx(w_sw + 0.15 * (2.8 * 5.0 * 6.0), abs=0.02)
    eq_rec = next(lc for lc in heavy.model.load_patterns if lc.id == "EQ_X").elf_record
    assert eq_rec.inputs.flat_roof_snow_pressure is None

    # Resize columns to 0.6 x 0.6: new half-columns 2*(0.6*0.6*1.75*24) = 30.24 kN; W still includes 12.6 kN snow
    col_sec_id = next(s.id for s in heavy.model.sections if s.b == 0.4 and s.h == 0.4)
    assert modify_project(heavy, sections=[{"id": col_sec_id, "b": 0.6, "h": 0.6}]).ok
    run = run_analysis(heavy, pattern_id="EQ_X")
    assert run.ok, run.error
    assert run.data["generated_loads"]["elf"]["EQ_X"]["seismic_weight"] == pytest.approx(
        21.6 + 30.24 + 12.6, abs=0.02
    )

    # Case 2: Light snow pf <= 45 psf (pg = 2.5 kPa, thermal_factor_ct=1.0 -> pf = 1.75 kPa <= 2.1546 kPa): left out of W
    light = _portal()
    assert set_seismic_criteria(light, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    roof_lo = apply_roof_loads(light, tributary_width=5.0, ground_snow_load=2.5, thermal_factor_ct=1.0)
    assert roof_lo.ok, roof_lo.error
    assert not any("updated" in m for m in roof_lo.data["mass_source_updates"])  # snow left out: no change
    assert any("['Snow']" in m and "does not exceed 45 psf" in m for m in roof_lo.data["messages"])
    res_lo = apply_seismic_loads(light, mass_source_id="MS_ASCE7", direction="x")
    assert res_lo.ok, res_lo.error
    assert res_lo.data["seismic_weight"]["x"] == pytest.approx(w_sw, abs=0.02)

    # Case 2b: Multiple snow patterns (pf 1.75 kPa and 2.8 kPa): largest governs and both enter W at 15%
    multi = _portal()
    assert set_seismic_criteria(multi, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    assert apply_roof_loads(multi, tributary_width=5.0, ground_snow_load=2.5, thermal_factor_ct=1.0,
                            snow_case_id="SnowLow", roof_live_case_id="RoofLive1").ok
    roof_multi = apply_roof_loads(multi, tributary_width=5.0, ground_snow_load=4.0, thermal_factor_ct=1.0,
                                  snow_case_id="SnowHigh", roof_live_case_id="RoofLive2")
    assert roof_multi.ok, roof_multi.error
    assert "Mass source MS_ASCE7 updated: SnowLow added ×0.15; SnowHigh added ×0.15." in roof_multi.data["messages"]
    assert any("largest of snow records" in m and "governing 'SnowHigh'" in m for m in roof_multi.data["messages"])
    res_multi = apply_seismic_loads(multi, mass_source_id="MS_ASCE7", direction="x")
    assert res_multi.ok, res_multi.error
    # Total snow = (1.75 + 2.8) * 5.0 * 6.0 = 136.5 kN -> 15% = 20.475 kN
    assert res_multi.data["seismic_weight"]["x"] == pytest.approx(w_sw + 0.15 * (1.75 + 2.8) * 5.0 * 6.0, abs=0.02)

    # Case 3: Manual snow pattern without snow_record and without stated flat_roof_snow_pressure -> refused
    manual = _portal()
    assert set_seismic_criteria(manual, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    beam_id = next(e.id for e in manual.model.elements if manual.model.nodes[e.start_node - 1].y > 0
                   and manual.model.nodes[e.end_node - 1].y > 0)
    manual.model.load_patterns.append(
        LoadPattern(id="ManualSnow", load_type="snow", element_loads=[DistributedLoad(element_id=beam_id, wy=-14.0)])
    )
    # Added by hand, without a rebuild: the generated MS_ASCE7 no longer matches the patterns, and it cannot be
    # rebuilt without p_f, so the ELF is refused with the reason (D17: a stale generated source is never used)
    refused = apply_seismic_loads(manual, mass_source_id="MS_ASCE7", direction="x")
    assert not refused.ok and "have no recorded flat roof snow load p_f" in refused.error.message
    assert "generated mass source MS_ASCE7 cannot be rebuilt" in refused.error.message
    stated = apply_seismic_loads(manual, direction="x", flat_roof_snow_pressure=2.8)
    assert stated.ok, stated.error
    assert stated.data["seismic_weight"]["x"] == pytest.approx(w_sw + 0.15 * 84.0, abs=0.02)
    assert any("(stated) exceeds 45 psf" in m for m in stated.data["messages"])


def test_distribute_area_loads_tool_returns_pattern_ids_replaces_on_rerun_and_refuses_manual():
    proj = _3d_frame()
    nodes_by_coord = {(round(n.x, 4), round(n.y, 4), round(n.z, 4)): n.id for n in proj.model.nodes}
    corner_ids = [
        nodes_by_coord[(0.0, 0.0, 3.5)],
        nodes_by_coord[(6.0, 0.0, 3.5)],
        nodes_by_coord[(6.0, 5.0, 3.5)],
        nodes_by_coord[(0.0, 5.0, 3.5)],
    ]
    al = AreaLoad(
        id="SLAB",
        pressure=3.0,
        load_type="live",
        node_ids=corner_ids,
        one_way=True,
        span_direction_axis="x",
    )
    proj.model.load_patterns = [LoadPattern(id="Live", load_type="live", area_loads=[al])]

    r1 = distribute_area_loads(proj, target_case_id="Live")
    assert r1.ok, r1.error
    assert r1.data["distributed_loads_created"] == 2
    assert r1.data["created_pattern_ids"] == ["Live"]
    assert r1.data["replaced_pattern_ids"] == []
    assert r1.data["pattern_ids"] == ["Live"]
    first_loads = [dl.model_copy(deep=True) for dl in proj.model.load_patterns[0].element_loads]
    assert all(dl.generated_by == "area" for dl in first_loads)

    r2 = distribute_area_loads(proj, target_case_id="Live")
    assert r2.ok, r2.error
    assert r2.data["created_pattern_ids"] == []
    assert r2.data["replaced_pattern_ids"] == ["Live"]
    assert r2.data["pattern_ids"] == ["Live"]
    assert proj.model.load_patterns[0].element_loads == first_loads

    loaded_eid = first_loads[0].element_id
    proj.model.load_patterns[0].element_loads.append(DistributedLoad(element_id=loaded_eid, wz=-2.0))
    before = proj.model.model_copy(deep=True)
    refused = distribute_area_loads(proj, target_case_id="Live")
    assert not refused.ok and "area generator did not create" in refused.error.message
    assert proj.model == before


def test_apply_gravity_loads_reports_live_load_and_partition_weight_decisions() -> None:
    # 1. Office with no partition weight -> §12.7.2 item 2 minimum (10 psf)
    proj_min = _portal("lbf, ft")
    res_min = apply_gravity_loads(
        proj_min, occupancy="office", superimposed_dead=15.0, tributary_width=10.0, include_self_weight=True
    )
    assert res_min.ok, res_min.error
    assert res_min.data["live_load"] == {
        "value": 65.0,
        "unit": "psf",
        "source": "Table 4.3-1 'office' (with partition allowance)",
    }
    assert res_min.data["partition_weight"] == {
        "value": 10.0,
        "unit": "psf",
        "reason": "ASCE 7-22 §12.7.2 item 2 minimum",
    }
    assert res_min.data["self_weight_case_id"] == "Dead"

    # 2. Office with custom live load = 100 psf -> §4.3.2 Exception (no partition load)
    proj_exc = _portal("lbf, ft")
    res_exc = apply_gravity_loads(
        proj_exc, occupancy="office", custom_live_load=100.0, superimposed_dead=15.0, tributary_width=10.0
    )
    assert res_exc.ok, res_exc.error
    assert res_exc.data["live_load"] == {"value": 100.0, "unit": "psf", "source": "custom"}
    assert res_exc.data["partition_weight"] == {
        "value": None,
        "unit": "psf",
        "reason": "ASCE 7-22 §4.3.2 Exception (no partition load)",
    }

    # 3. Given partition weight above minimum, no self-weight
    proj_given = _portal("lbf, ft")
    res_given = apply_gravity_loads(
        proj_given,
        occupancy="office",
        superimposed_dead=15.0,
        partition_weight=20.0,
        tributary_width=10.0,
        include_self_weight=False,
    )
    assert res_given.ok, res_given.error
    assert res_given.data["partition_weight"] == {"value": 20.0, "unit": "psf", "reason": "given"}
    assert res_given.data["self_weight_case_id"] is None


def test_apply_roof_loads_reports_lr_and_pm_governs_and_non_governs() -> None:
    proj_gov = _portal("lbf, ft")
    r_gov = apply_roof_loads(
        proj_gov, tributary_width=10.0, ground_snow_load=25.0, thermal_condition="unheated", risk_category="II"
    )
    assert r_gov.ok, r_gov.error
    assert r_gov.data["roof_live_load"]["value"] == pytest.approx(20.0)
    assert r_gov.data["roof_live_load"]["unit"] == "psf"
    assert "minimum" in r_gov.data["roof_live_load"]["source"]
    pm_gov = r_gov.data["snow"]["p_m"]
    assert pm_gov["value"] == pytest.approx(25.0)
    assert pm_gov["pf_basic"] == pytest.approx(21.0)
    assert pm_gov["governs"] is True
    assert pm_gov["unit"] == "psf"

    proj_non = _portal("lbf, ft")
    r_non = apply_roof_loads(
        proj_non,
        tributary_width=10.0,
        tributary_area=400.0,
        ground_snow_load=50.0,
        thermal_condition="unheated",
        risk_category="II",
    )
    assert r_non.ok, r_non.error
    assert r_non.data["roof_live_load"]["value"] == pytest.approx(16.0)
    assert "Eq. 4.8-1 with A_t = 400" in r_non.data["roof_live_load"]["source"]
    pm_non = r_non.data["snow"]["p_m"]
    assert pm_non["value"] == pytest.approx(30.0)
    assert pm_non["pf_basic"] == pytest.approx(42.0)
    assert pm_non["governs"] is False


def test_distribute_area_loads_signature_and_gravity_schema_occupancy_export() -> None:
    from struct_load import OCCUPANCY_LIVE_LOADS

    assert "use_equivalent_uniform" not in inspect.signature(distribute_area_loads).parameters
    schema = next(s for s in get_tool_schemas() if s["function"]["name"] == "apply_gravity_loads")
    assert schema["function"]["parameters"]["properties"]["occupancy"]["enum"] == list(OCCUPANCY_LIVE_LOADS)
