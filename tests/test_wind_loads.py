"""
apply_wind_loads inputs and report (ROADMAP §2 P1 "The lateral tool schemas lack inputs and state the wind speed in
m/s only"; user decisions of 12 December 2026).

Hand values (ASCE 7-22): q_z = 0.00256 K_z K_zt K_e V^2 (lb/ft^2, V in mi/h, Eq. 26.10-1) or 0.613 K_z K_zt K_e V^2
(N/m^2, V in m/s, Eq. 26.10-1.SI), with K_z of Table 26.10-1. Net wall pressure p = K_d G (0.8 q_z + |C_p| q_h)
(Eq. 27.3-1; windward C_p = 0.8 with q_z, leeward C_p of Fig. 27.3-1 for L/B with q_h at the roof; the internal
pressure cancels), K_d = 0.85 (Table 26.6-1), G = 0.85 (§26.11.4). The tool applies p at each level over the
tributary width times the story height below the level.

The frames have plan 60 ft x 30 ft (kip, ft) or 18 m x 9 m (kN, m), so L/B = 2 for wind in X (leeward C_p = -0.3)
and 0.5 for wind in Y (C_p = -0.5), and three stories at 20 ft (6.1 m), the heights of Table 26.10-1 rows 20, 40,
60 ft (6.1, 12.2, 18.3 m).
"""

import pytest

from struct_agent import defaults
from struct_agent.tools.loads import apply_wind_loads
from struct_agent.tools.model import create_frame_model

KD_G = 0.85 * 0.85
# Table 26.10-1, Exposure B and C, at 20, 40, 60 ft (6.1, 12.2, 18.3 m)
KZ_B = {1: 0.62, 2: 0.74, 3: 0.83}
KZ_C = {1: 0.90, 2: 1.04, 3: 1.13}


def _frame(units: str, *, dimension: str = "3d"):
    if units == "kip, ft":
        geometry = dict(fc=576.0, bays_x=2, bay_width_x=30.0, bays_y=1, bay_width_y=30.0, story_height=20.0)
    else:
        geometry = dict(fc=27580.0, bays_x=2, bay_width_x=9.0, bays_y=1, bay_width_y=9.0, story_height=6.1)
    if dimension == "2d":
        geometry = {k: v for k, v in geometry.items() if not k.endswith("_y")}
    res = create_frame_model(units=units, num_stories=3, dimension=dimension, **geometry)
    assert res.ok, res.error
    return res.data["project"]


def _hand_forces(q_per_kz: float, kz: dict, cp_leeward: float, area: float) -> dict:
    """Story forces: K_d G (0.8 q_z + |C_p| q_h) x tributary area, with q = q_per_kz x K_z."""
    q = {level: q_per_kz * k for level, k in kz.items()}
    return {level: KD_G * (0.8 * q[level] + abs(cp_leeward) * q[3]) * area for level in q}


def test_a_kip_ft_frame_reads_v_in_mph_and_gives_the_hand_story_forces():
    """V = 115 mi/h: q_z = 0.00256 K_z (1.0)(1.0)(115)^2 = 33.856 K_z psf: 20.99, 25.05, 28.10 psf (Table 26.10-1 K_z
    0.62, 0.74, 0.83). X (C_p -0.3): p = 18.22, 20.57, 22.33 psf; x 30 ft x 20 ft = 10.93, 12.34, 13.40 kips.
    Before this change the schema asked for m/s, and 51.4 (115 mph in m/s) gave (51.4/115)^2 = 0.20 of these."""
    project = _frame("kip, ft")
    res = apply_wind_loads(project, wind_speed=115.0, tributary_width=30.0)
    assert res.ok, res.error
    assert res.data["wind_speed_used"] == {"value": 115.0, "unit": "mph"} and "wind_speed_given" not in res.data
    q_per_kz = 0.00256 * 115.0 ** 2 / 1000.0  # ksf per unit K_z
    for d, cp in (("x", -0.3), ("y", -0.5)):
        hand = _hand_forces(q_per_kz, KZ_B, cp, 30.0 * 20.0)
        assert res.data["wind_story_forces"][d] == pytest.approx(hand, rel=0.006)  # Table K_z to two decimals
        assert res.data["wind_base_shear"][d] == pytest.approx(sum(hand.values()), rel=0.006)
    assert res.data["wind_story_forces"]["x"] == pytest.approx({1: 10.934, 2: 12.343, 3: 13.400}, rel=0.006)
    vp = res.data["velocity_pressure"]
    assert vp["unit"] == "ksf" and vp["K_z"] == pytest.approx(KZ_B, abs=0.005)
    assert vp["q_z"][1] == pytest.approx(0.00256 * vp["K_z"][1] * 115.0 ** 2 / 1000.0, rel=1e-5)


def test_the_same_v_in_m_s_with_wind_speed_unit_gives_the_same_forces_within_the_conversion():
    """51.4 m/s = 114.98 mi/h (1 mi/h = 0.44704 m/s): forces scale by (114.98/115)^2 = 0.99963."""
    mph = apply_wind_loads(_frame("kip, ft"), wind_speed=115.0, tributary_width=30.0)
    ms = apply_wind_loads(_frame("kip, ft"), wind_speed=51.4, wind_speed_unit="m/s", tributary_width=30.0)
    assert ms.ok, ms.error
    v_used = 51.4 / 0.44704
    assert ms.data["wind_speed_used"] == {"value": pytest.approx(v_used, abs=1e-6), "unit": "mph"}
    assert ms.data["wind_speed_given"] == {"value": 51.4, "unit": "m/s"}
    assert any("converted to 115 mph" in m and "Eq. 26.10-1 " in m for m in ms.data["messages"])
    ratio = (v_used / 115.0) ** 2
    for d in ("x", "y"):
        assert ms.data["wind_base_shear"][d] == pytest.approx(ratio * mph.data["wind_base_shear"][d], rel=1e-5)  # six digits
        assert ms.data["wind_base_shear"][d] == pytest.approx(mph.data["wind_base_shear"][d], rel=5e-4)


def test_a_kn_m_frame_reads_v_in_m_s_and_gives_the_hand_story_forces():
    """V = 51.4 m/s: q_z = 0.613 K_z (51.4)^2 = 1.6195 K_z kPa: 1.004, 1.198, 1.344 kPa. X (C_p -0.3): p = 0.872,
    0.984, 1.068 kPa; x 9 m x 6.1 m = 47.86, 54.02, 58.65 kN."""
    res = apply_wind_loads(_frame("kN, m"), wind_speed=51.4, tributary_width=9.0)
    assert res.ok, res.error
    assert res.data["wind_speed_used"] == {"value": 51.4, "unit": "m/s"}
    q_per_kz = 0.613 * 51.4 ** 2 / 1000.0  # kPa per unit K_z
    for d, cp in (("x", -0.3), ("y", -0.5)):
        hand = _hand_forces(q_per_kz, KZ_B, cp, 9.0 * 6.1)
        assert res.data["wind_story_forces"][d] == pytest.approx(hand, rel=0.006)
    assert res.data["wind_story_forces"]["x"] == pytest.approx({1: 47.857, 2: 54.024, 3: 58.650}, rel=0.006)
    with_mph = apply_wind_loads(_frame("kN, m"), wind_speed=115.0, wind_speed_unit="mph", tributary_width=9.0)
    assert with_mph.data["wind_speed_used"]["value"] == pytest.approx(51.4096, abs=1e-4)


@pytest.mark.parametrize("units, speed, unit", [
    ("kN, m", 10.0, None), ("kN, m", 200.0, None),  # m/s in an SI model
    ("kip, ft", 10.0 / 0.44704, None), ("kip, ft", 200.0 / 0.44704, None),  # the same in mph in a US model
    ("kip, ft", 10.0, "m/s"), ("kip, ft", 200.0, "m/s"), ("kN, m", 22.4, "mph"), ("kN, m", 447.4, "mph"),
])
def test_a_wind_speed_outside_20_to_150_m_s_is_refused(units: str, speed: float, unit):
    project = _frame(units)
    before = project.model.model_copy(deep=True)
    res = apply_wind_loads(project, wind_speed=speed, tributary_width=9.0,
                           **({} if unit is None else {"wind_speed_unit": unit}))
    assert not res.ok and "basic wind speed V" in res.error.message
    assert "outside realistic bounds (20 to 150 m/s = 44.74 to 335.5 mph)" in res.error.message
    assert project.model == before


def test_the_range_edges_are_accepted_and_an_unknown_unit_is_refused():
    assert apply_wind_loads(_frame("kN, m"), wind_speed=20.0, tributary_width=9.0).ok
    assert apply_wind_loads(_frame("kN, m"), wind_speed=150.0, tributary_width=9.0).ok
    res = apply_wind_loads(_frame("kN, m"), wind_speed=40.0, wind_speed_unit="km/h", tributary_width=9.0)
    assert not res.ok and "wind_speed_unit must be 'mph' or 'm/s'" in res.error.message


def test_exposure_c_changes_kz_by_table_26_10_1():
    """Exposure C K_z at 20, 40, 60 ft: 0.90, 1.04, 1.13 (B: 0.62, 0.74, 0.83); forces follow K_z."""
    b = apply_wind_loads(_frame("kip, ft"), wind_speed=115.0, tributary_width=30.0)
    c = apply_wind_loads(_frame("kip, ft"), wind_speed=115.0, tributary_width=30.0, exposure_category="C")
    assert c.ok, c.error
    assert c.data["velocity_pressure"]["K_z"] == pytest.approx(KZ_C, abs=0.005)
    assert b.data["velocity_pressure"]["K_z"] == pytest.approx(KZ_B, abs=0.005)
    assert c.data["wind_factors"]["exposure_category"] == {"value": "C", "source": "given"}
    hand = _hand_forces(0.00256 * 115.0 ** 2 / 1000.0, KZ_C, -0.3, 30.0 * 20.0)
    assert c.data["wind_story_forces"]["x"] == pytest.approx(hand, rel=0.006)


def test_a_two_to_one_plan_gives_the_leeward_cp_of_l_over_b_2_and_0_5():
    """Fig. 27.3-1: L/B = 2, C_p = -0.3 (wind in X, L = 60 ft); L/B = 0.5, C_p = -0.5 (wind in Y, L = 30 ft). At the
    roof (level 3, q_h = 28.10 psf): X p = 0.7225 (0.8 + 0.3)(28.10) = 22.33 psf, Y p = 0.7225 (1.3)(28.10) = 26.39."""
    res = apply_wind_loads(_frame("kip, ft"), wind_speed=115.0, tributary_width=30.0)
    plan = res.data["wind_plan"]
    assert plan["x"] == {"L": 60.0, "B": 30.0, "L_over_B": 2.0, "leeward_Cp": -0.3, "windward_Cp": 0.8}
    assert plan["y"] == {"L": 30.0, "B": 60.0, "L_over_B": 0.5, "leeward_Cp": -0.5, "windward_Cp": 0.8}
    qh = 0.00256 * 0.83 * 115.0 ** 2  # psf
    assert res.data["wind_story_forces"]["x"][3] == pytest.approx(KD_G * 1.1 * qh * 600.0 / 1000.0, rel=0.006)
    assert res.data["wind_story_forces"]["y"][3] == pytest.approx(KD_G * 1.3 * qh * 600.0 / 1000.0, rel=0.006)


def test_the_result_reports_kd_g_kzt_ke_with_their_sources_and_the_rigid_assumption():
    project = _frame("kip, ft")
    res = apply_wind_loads(project, wind_speed=115.0, tributary_width=30.0)
    f = res.data["wind_factors"]
    assert f["K_d"] == {"value": 0.85, "source": "ASCE 7-22 Table 26.6-1 (buildings, main wind force resisting system)"}
    assert f["G"]["value"] == 0.85 and "§26.11.4 (rigid building" in f["G"]["source"]
    assert f["K_zt"] == {"value": 1.0, "source": defaults.TOPOGRAPHIC_FACTOR_KZT.source}
    assert f["K_e"] == {"value": 1.0, "source": defaults.GROUND_ELEVATION_FACTOR_KE.source}
    assert f["exposure_category"] == {"value": "B", "source": defaults.EXPOSURE_CATEGORY.source}
    assert any("assumes a rigid building" in m and "not checked" in m for m in res.data["messages"])
    names = {d["name"] for d in res.data["defaults_applied"]}
    assert names == {"exposure_category", "topographic_factor_kzt", "ground_elevation_factor_ke"}

    # Stated K_zt and K_e scale q by K_zt K_e and replace the earlier default records
    stated = apply_wind_loads(project, wind_speed=115.0, tributary_width=30.0, topographic_factor_kzt=1.2,
                              ground_elevation_factor_ke=0.96)
    assert stated.ok, stated.error
    assert stated.data["wind_factors"]["K_zt"] == {"value": 1.2, "source": "given"}
    assert stated.data["wind_base_shear"]["x"] == pytest.approx(1.2 * 0.96 * res.data["wind_base_shear"]["x"], rel=1e-5)
    assert {d.name for d in project.defaults_applied} >= {"exposure_category"}
    assert not {d.name for d in project.defaults_applied} & {"topographic_factor_kzt", "ground_elevation_factor_ke"}
    refused = apply_wind_loads(project, wind_speed=115.0, tributary_width=30.0, topographic_factor_kzt=0.8)
    assert not refused.ok and "Eq. 26.8-1" in refused.error.message


def test_a_plane_frame_without_plan_extent_is_refused():
    project = _frame("kN, m", dimension="2d")
    res = apply_wind_loads(project, wind_speed=40.0, tributary_width=6.0)
    assert not res.ok and "no plan extent along" in res.error.message and "Fig. 27.3-1" in res.error.message
    assert "building_width" in res.error.message
    assert not any(lc.load_type == "wind" for lc in project.model.load_patterns)


def test_a_2d_frame_with_building_width_gives_hand_l_over_b_cp_and_story_forces():
    """Part A: 2D kip-ft frame (L = 60 ft) with building_width = 30 ft gives L/B = 2.0, Cp = -0.3 (Fig. 27.3-1), and
    the hand story forces {1: 10.934, 2: 12.343, 3: 13.400} kips; a 3D frame refuses building_width."""
    project = _frame("kip, ft", dimension="2d")
    res = apply_wind_loads(project, wind_speed=115.0, tributary_width=30.0, building_width=30.0)
    assert res.ok, res.error
    assert res.data["wind_plan"] == {
        "x": {"L": 60.0, "B": 30.0, "L_over_B": 2.0, "leeward_Cp": -0.3, "windward_Cp": 0.8}
    }
    q_per_kz = 0.00256 * 115.0 ** 2 / 1000.0
    hand = _hand_forces(q_per_kz, KZ_B, -0.3, 30.0 * 20.0)
    assert res.data["wind_story_forces"]["x"] == pytest.approx(hand, rel=0.006)
    assert res.data["wind_story_forces"]["x"] == pytest.approx({1: 10.934, 2: 12.343, 3: 13.400}, rel=0.006)
    assert res.data["wind_base_shear"]["x"] == pytest.approx(sum(hand.values()), rel=0.006)

    # Wide building_width = 120 ft -> L/B = 0.5 -> leeward Cp = -0.5
    wide = apply_wind_loads(_frame("kip, ft", dimension="2d"), wind_speed=115.0, tributary_width=30.0,
                            building_width=120.0)
    assert wide.ok, wide.error
    assert wide.data["wind_plan"]["x"] == {
        "L": 60.0, "B": 120.0, "L_over_B": 0.5, "leeward_Cp": -0.5, "windward_Cp": 0.8
    }
    hand_wide = _hand_forces(q_per_kz, KZ_B, -0.5, 30.0 * 20.0)
    assert wide.data["wind_story_forces"]["x"] == pytest.approx(hand_wide, rel=0.006)

    # 3D frame with plan extent in both directions refuses building_width
    frame3d = _frame("kip, ft", dimension="3d")
    before = frame3d.model.model_copy(deep=True)
    refused = apply_wind_loads(frame3d, wind_speed=115.0, tributary_width=30.0, building_width=30.0)
    assert not refused.ok and "building_width" in refused.error.message
    assert frame3d.model == before


def test_the_schemas_state_the_wind_unit_and_offer_the_new_inputs():
    from struct_agent.llm.schemas import get_tool_schemas

    tools = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in get_tool_schemas()}
    wind = tools["apply_wind_loads"]
    assert "mi/h in models with inch or foot lengths, in m/s in models with SI lengths" in wind["wind_speed"]["description"]
    assert wind["wind_speed_unit"]["enum"] == ["mph", "m/s"] and wind["exposure_category"]["enum"] == ["B", "C", "D"]
    assert {"topographic_factor_kzt", "ground_elevation_factor_ke", "building_width"} <= set(wind)
    assert "default" not in wind["building_width"]
    assert "planar model" in wind["building_width"]["description"]
    assert defaults.TOPOGRAPHIC_FACTOR_KZT.source in wind["topographic_factor_kzt"]["description"]
    seismic = tools["apply_seismic_loads"]
    for name in ("storage_live_cases", "partition_cases", "snow_cases"):
        assert seismic[name]["type"] == "array" and "Refused with mass_source_id" in seismic[name]["description"]
    assert seismic["flat_roof_snow_pressure"]["type"] == "number" and "default" not in seismic["flat_roof_snow_pressure"]
    assert "snow_record" in seismic["flat_roof_snow_pressure"]["description"]
