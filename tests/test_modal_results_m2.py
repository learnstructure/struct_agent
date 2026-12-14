"""Tests for studio Phase 3 M2 Part A & Part B.1 in struct_agent:
- Part A: define_modal_analysis(..., automatic_mass_source=True) stores None with an active source,
  refuses True together with mass_source_id, and exposes automatic_mass_source in the LLM schema.
- Part B.1: modal_participation and run_analysis(analysis_type="modal") compute ASCE 7-22 §12.9.1.1
  90% Exception status per horizontal direction (X in 2D; X and Y in 3D Z-vertical) and note that the
  basic 100% rule is not checked (no residual rigid mode is computed).
"""

from __future__ import annotations

import math

from struct_agent import (
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    preliminary_sizing,
    run_analysis,
)
from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.analysis import modal_participation
from struct_core import MassSource, ModeShape


def _frame_2d(stories: int = 3):
    proj = create_frame_model(
        num_bays=1,
        bay_width=5.0,
        num_stories=stories,
        story_height=3.5,
        fc=27580.0,
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    return proj


def _frame_3d(stories: int = 3):
    proj = create_frame_model(
        bays_x=1,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=5.0,
        num_stories=stories,
        story_height=3.5,
        dimension="3d",
        units="kN, m",
        fc=28000.0,
    ).data["project"]
    assert preliminary_sizing(proj).ok
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    return proj


# ── Part A: explicit automatic_mass_source ────────────────────────────────────────────────────────────────────────

def test_automatic_mass_source_true_stores_none_with_active_source():
    proj = _frame_2d(stories=2)
    assert define_mass_source(proj, name="MS1", factors={"Dead": 1.0, "Live": 0.5}, include_element_mass=True).ok
    assert proj.model.mass_source is not None and proj.model.mass_source.id == "MS1"

    res = define_modal_analysis(proj, "MOD_AUTO", automatic_mass_source=True)
    assert res.ok, res.error
    assert res.data["mass_source_id"] is None
    assert "ASCE 7-22" in res.data["mass_source"]
    assert any("automatic ASCE 7-22 §12.7.2 source" in m and "MS1" in m for m in res.data["messages"])
    mc = next(ac for ac in proj.model.analysis_cases if ac.id == "MOD_AUTO")
    assert mc.mass_source_id is None

    # Running the modal case uses the automatic source (different from MS1 which includes Live 0.5)
    assert define_modal_analysis(proj, "MOD_MS1", mass_source_id="MS1").ok
    r_auto = run_analysis(proj, analysis_case_id="MOD_AUTO", analysis_type="modal")
    r_ms1 = run_analysis(proj, analysis_case_id="MOD_MS1", analysis_type="modal")
    assert r_auto.ok and r_ms1.ok
    assert "ASCE 7-22" in r_auto.data["mass_source"]
    assert r_ms1.data["mass_source"] == "MS1"
    # MS1 adds 0.5 Live mass while automatic ASCE 7-22 excludes general office Live -> T1 differs
    assert r_ms1.data["fundamental_period"] > r_auto.data["fundamental_period"]


def test_automatic_mass_source_true_bypasses_unregistered_active_source():
    proj = _frame_2d(stories=1)
    proj.model.mass_source = MassSource(id="MS_OLD", include_element_mass=True)
    assert proj.model.mass_sources == []

    res = define_modal_analysis(proj, "MOD_AUTO", automatic_mass_source=True)
    assert res.ok, res.error
    assert res.data["mass_source_id"] is None


def test_automatic_mass_source_true_with_mass_source_id_or_bad_type_is_refused():
    proj = _frame_2d(stories=1)
    assert define_mass_source(proj, name="MS1", asce7_auto=True).ok

    refused = define_modal_analysis(proj, "MOD_BAD", mass_source_id="MS1", automatic_mass_source=True)
    assert not refused.ok
    assert refused.error.error_type == "invalid_input"
    assert "mass_source_id" in refused.error.message and "automatic_mass_source" in refused.error.message
    assert all(ac.id != "MOD_BAD" for ac in proj.model.analysis_cases)

    bad_type = define_modal_analysis(proj, "MOD_BAD2", automatic_mass_source="yes")  # type: ignore[arg-type]
    assert not bad_type.ok
    assert bad_type.error.error_type == "invalid_input"


def test_define_modal_analysis_schema_and_runner_support_automatic_mass_source():
    class _Idle(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="contract")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    schema = next(s["function"] for s in get_tool_schemas() if s["function"]["name"] == "define_modal_analysis")
    prop = schema["parameters"]["properties"]["automatic_mass_source"]
    assert prop["type"] == "boolean"
    assert prop["default"] is False

    runner = AgentRunner(provider=_Idle())
    runner.project = _frame_2d(stories=1)
    assert runner.apply_tool_call("define_mass_source", {"name": "MS1", "asce7_auto": True}).ok
    ok_call = runner.apply_tool_call("define_modal_analysis", {"case_id": "M_AUTO", "automatic_mass_source": True})
    assert ok_call.ok, ok_call.error
    assert ok_call.data["mass_source_id"] is None
    bad_call = runner.apply_tool_call(
        "define_modal_analysis", {"case_id": "M_BAD", "mass_source_id": "MS1", "automatic_mass_source": True}
    )
    assert not bad_call.ok


# ── Part B.1: ASCE 7-22 §12.9.1.1 check ───────────────────────────────────────────────────────────────────────────

def test_asce7_12_9_1_1_independent_hand_calculation_and_basic_rule_note():
    proj = _frame_2d(stories=1)
    # 0.30 + 0.30 + 0.30 = 0.90 at mode 3, then 0.05 -> 0.95 at mode 4
    modes_met = [
        ModeShape(mode_number=1, period=0.5, frequency=2.0, circular_frequency=4 * math.pi, mass_participation_x=0.30),
        ModeShape(mode_number=2, period=0.3, frequency=10 / 3, circular_frequency=20 * math.pi / 3, mass_participation_x=0.30),
        ModeShape(mode_number=3, period=0.2, frequency=5.0, circular_frequency=10 * math.pi, mass_participation_x=0.30),
        ModeShape(mode_number=4, period=0.1, frequency=10.0, circular_frequency=20 * math.pi, mass_participation_x=0.05),
    ]
    part = modal_participation(proj, modes_met)
    check = part["asce7_12_9_1_1"]
    assert check["clause"] == "ASCE 7-22 §12.9.1.1"
    assert check["basic_100pct_checked"] is False
    assert "100%" in check["basic_rule_note"] and "not checked" in check["basic_rule_note"].lower()
    assert "rigid mode" in check["basic_rule_note"].lower()
    assert list(check["directions"]) == ["X"]
    assert check["all_directions_met"] is True
    dx = check["directions"]["X"]
    assert dx["first_mode_reaching_90pct"] == 3
    assert dx["last_mode"] == 4
    assert abs(dx["cumulative"] - 0.95) < 1e-12
    assert dx["exception_90pct_met"] is True

    # 0.40 + 0.49 = 0.89 < 0.90 -> not met
    modes_not_met = [
        ModeShape(mode_number=1, period=0.5, frequency=2.0, circular_frequency=4 * math.pi, mass_participation_x=0.40),
        ModeShape(mode_number=2, period=0.3, frequency=10 / 3, circular_frequency=20 * math.pi / 3, mass_participation_x=0.49),
    ]
    part_fail = modal_participation(proj, modes_not_met)
    check_fail = part_fail["asce7_12_9_1_1"]
    assert check_fail["all_directions_met"] is False
    dx_fail = check_fail["directions"]["X"]
    assert dx_fail["first_mode_reaching_90pct"] is None
    assert dx_fail["last_mode"] == 2
    assert abs(dx_fail["cumulative"] - 0.89) < 1e-12
    assert dx_fail["exception_90pct_met"] is False


def test_asce7_12_9_1_1_2d_frame_met_and_not_met():
    proj = _frame_2d(stories=4)
    # 1 mode on a 4-story frame carries < 90% X mass
    res_low = run_analysis(proj, analysis_case_id="M2D_LOW", analysis_type="modal", num_modes=1)
    assert res_low.ok, res_low.error
    c_low = res_low.data["asce7_12_9_1_1"]
    assert list(c_low["directions"]) == ["X"]
    assert c_low["basic_100pct_checked"] is False
    assert c_low["all_directions_met"] is False
    assert c_low["directions"]["X"]["first_mode_reaching_90pct"] is None
    assert c_low["directions"]["X"]["exception_90pct_met"] is False
    modes_low = proj.analysis_results["M2D_LOW"].modal_result.modes
    assert abs(c_low["directions"]["X"]["cumulative"] - sum(m.mass_participation_x for m in modes_low)) < 1e-12

    # 8 modes on a 4-story frame carries >= 90% X mass
    res_ok = run_analysis(proj, analysis_case_id="M2D_OK", analysis_type="modal", num_modes=8)
    assert res_ok.ok, res_ok.error
    c_ok = res_ok.data["asce7_12_9_1_1"]
    assert list(c_ok["directions"]) == ["X"]
    assert c_ok["all_directions_met"] is True
    assert c_ok["directions"]["X"]["exception_90pct_met"] is True
    assert 1 <= c_ok["directions"]["X"]["first_mode_reaching_90pct"] <= 8
    modes_ok = proj.analysis_results["M2D_OK"].modal_result.modes
    assert abs(c_ok["directions"]["X"]["cumulative"] - sum(m.mass_participation_x for m in modes_ok)) < 1e-12


def test_asce7_12_9_1_1_3d_frame_met_and_not_met():
    proj = _frame_3d(stories=4)
    # 2 modes on a 4-story 3D frame: one mode per horizontal direction -> < 90% in X and/or Y
    res_low = run_analysis(proj, analysis_case_id="M3D_LOW", analysis_type="modal", num_modes=2)
    assert res_low.ok, res_low.error
    c_low = res_low.data["asce7_12_9_1_1"]
    assert list(c_low["directions"]) == ["X", "Y"]
    assert c_low["basic_100pct_checked"] is False
    assert c_low["all_directions_met"] is False

    # 12 modes on a 4-story 3D frame meets >= 90% in both X and Y
    res_ok = run_analysis(proj, analysis_case_id="M3D_OK", analysis_type="modal", num_modes=12)
    assert res_ok.ok, res_ok.error
    c_ok = res_ok.data["asce7_12_9_1_1"]
    assert list(c_ok["directions"]) == ["X", "Y"]
    assert c_ok["basic_100pct_checked"] is False
    assert c_ok["all_directions_met"] is True
    modes_ok = proj.analysis_results["M3D_OK"].modal_result.modes
    for axis, key in (("X", "mass_participation_x"), ("Y", "mass_participation_y")):
        d = c_ok["directions"][axis]
        assert d["exception_90pct_met"] is True
        assert 1 <= d["first_mode_reaching_90pct"] <= len(modes_ok)
        assert abs(d["cumulative"] - sum(getattr(m, key) for m in modes_ok)) < 1e-12
