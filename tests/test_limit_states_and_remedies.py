"""Tests for C35 (D26 stage 1): limit states and remedies through struct_agent and MCP schemas."""

from typing import get_args

from struct_core import LimitState
from struct_agent import (
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    generate_load_combinations,
    inspect_design_results,
    run_analysis,
    run_design,
    set_seismic_criteria,
)
from struct_agent.llm.prompts import REFLECTION_STAGE
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.mcp_server.output import KEPT_KEYS
from struct_agent.tools.dynamics import run_response_spectrum
from rsa_helpers import asce7_function

VALID_LIMIT_STATES = set(get_args(LimitState))


def _ok(res):
    assert res.ok, res.error
    return res


def _reviewer_frame():
    p = _ok(create_frame_model(
        fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5,
        num_stories=2, story_height=3.5, dimension="3d", slab_type="concrete_slab",
    )).data["project"]
    _ok(apply_gravity_loads(p, occupancy="office", superimposed_dead=4.0))
    _ok(apply_aci_stiffness_modifiers(p, mode="aci_cracked"))
    _ok(set_seismic_criteria(p, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf",
                             redundancy_factor=1.0))
    _ok(define_mass_source(p, name="MS1", include_element_mass=True,
                           factors={"Dead": 1.0, "Superimposed Dead": 1.0}))
    _ok(define_modal_analysis(p, "MODAL", num_modes=12, mass_source_id="MS1"))
    _ok(define_response_spectrum_analysis(p, "RSX", "x", asce7_function(p), modal_case_id="MODAL", spectrum_scale=1.0))
    _ok(define_response_spectrum_analysis(p, "RSY", "y", asce7_function(p), modal_case_id="MODAL", spectrum_scale=1.0,
                                          paired_case_id="RSX"))
    _ok(generate_load_combinations(p, standard="ACI318_LRFD", orthogonal_seismic=True))
    _ok(run_analysis(p))
    _ok(run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY"))
    run_res = _ok(run_design(p, design_case_id="D"))
    return p, run_res


def _failing_long_span_frame():
    p = _ok(create_frame_model(
        fc=30000, bays_x=2, bay_width_x=9.0, num_stories=1, story_height=4.0,
        dimension="2d", beam_b=0.30, beam_h=0.50, col_b=0.45, col_h=0.45,
    )).data["project"]
    _ok(apply_gravity_loads(p, occupancy="office", superimposed_dead=4.0, tributary_width=6.0))
    _ok(apply_aci_stiffness_modifiers(p, mode="aci_cracked"))
    _ok(generate_load_combinations(p, standard="ACI318_LRFD"))
    _ok(run_analysis(p))
    run_res = _ok(run_design(p, design_case_id="D"))
    return p, run_res


def test_reviewer_frame_every_check_has_limit_state():
    p, run_res = _reviewer_frame()
    des = p.design_results["D"]
    assert des.element_results
    assert des.system_checks
    for eid, edr in des.element_results.items():
        assert edr.governing_limit_state in VALID_LIMIT_STATES, f"{eid}: {edr.governing_limit_state}"
        for chk in edr.code_checks:
            assert chk.limit_state in VALID_LIMIT_STATES, f"{eid} {chk.clause}: {chk.limit_state}"
    for chk in des.system_checks:
        assert chk.limit_state in VALID_LIMIT_STATES, f"system {chk.clause}: {chk.limit_state}"
    assert run_res.data["governing_limit_state"] in VALID_LIMIT_STATES
    assert run_res.data["governing_remedy"] is None
    insp = _ok(inspect_design_results(p, design_case_id="D"))
    assert insp.data["governing_limit_state"] in VALID_LIMIT_STATES
    assert insp.data["governing_remedy"] is None


def test_failing_frame_reports_limit_states_and_remedies():
    p, run_res = _failing_long_span_frame()
    des = p.design_results["D"]
    assert not des.passed
    assert des.governing_limit_state in VALID_LIMIT_STATES
    assert des.governing_remedy is not None
    for eid, edr in des.element_results.items():
        assert edr.governing_limit_state in VALID_LIMIT_STATES
        if not edr.passed:
            assert edr.remedy is not None, f"failing {eid} missing remedy"
        for chk in edr.code_checks:
            assert chk.limit_state in VALID_LIMIT_STATES
            if not chk.passed:
                assert chk.remedy is not None, f"failing {eid} {chk.clause} missing remedy"
    assert run_res.data["governing_limit_state"] == des.governing_limit_state
    assert run_res.data["governing_remedy"] == des.governing_remedy.model_dump()
    insp = _ok(inspect_design_results(p, design_case_id="D"))
    assert insp.data["governing_remedy"] == des.governing_remedy.model_dump()
    failing_members = [e for e in insp.data["elements"].values() if not e["passed"]]
    assert failing_members
    assert all(e["governing_limit_state"] in VALID_LIMIT_STATES and e["remedy"] is not None for e in failing_members)


def test_prompt_schemas_and_mcp_use_structured_remedy():
    assert "governing_remedy" in REFLECTION_STAGE
    assert "call for a larger member" not in REFLECTION_STAGE
    assert "call for larger columns" not in REFLECTION_STAGE
    schemas = {s["function"]["name"]: s["function"]["description"] for s in get_tool_schemas()}
    assert "governing_remedy" in schemas["run_design"]
    assert "governing_limit_state" in schemas["run_design"]
    assert "governing_remedy" in schemas["inspect_design_results"]
    assert "governing_limit_state" in schemas["inspect_design_results"]
    assert "governing_remedy" in KEPT_KEYS


def test_governing_frame_summary_without_limit_state_returns_none():
    """B2: a pre-C35 design result without limit-state fields returns None and never derives text labels."""
    from struct_core import CodeCheckResult, DesignResult, ElementDesignResult, FlexureDesignResult
    from struct_agent.tools.design import governing_frame_summary

    flex = FlexureDesignResult(
        required_steel_area=1.0, provided_steel_area=1.0, phi_mn=100.0, mu=120.0, dcr=1.2, passed=False,
    )
    design_member = DesignResult(
        element_results={
            "B1": ElementDesignResult(element_id="B1", member_type="beam", flexure=flex, governing_dcr=1.2, passed=False)
        },
        governing_dcr=1.2,
        passed=False,
    )
    sm = governing_frame_summary(design_member)
    assert sm["governing_limit_state"] is None
    assert sm["governing_remedy"] is None

    design_sys = DesignResult(
        element_results={
            "B1": ElementDesignResult(element_id="B1", member_type="beam", governing_dcr=0.5, passed=True)
        },
        system_checks=[
            CodeCheckResult(
                clause="ASCE 7-22 §12.12.1",
                description="Story 1 (x): design story drift",
                demand=0.09, capacity=0.07, dcr=1.29, passed=False,
            )
        ],
        governing_dcr=1.29,
        passed=False,
    )
    ss = governing_frame_summary(design_sys)
    assert ss["governing_member_type"] == "frame"
    assert ss["governing_limit_state"] is None
    assert ss["governing_remedy"] is None

