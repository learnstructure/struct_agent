"""Tests for C7b: ResponseSpectrumAnalysis definition, stored/paired runs, staleness, 2D result_type, and spectrum_curve."""

from __future__ import annotations

import copy
import math

import pytest

from struct_agent import (
    AgentRunner,
    BaseLLMProvider,
    LLMResponse,
    analysis_case_statuses,
    defaults,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    delete_analysis_case,
)
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS, get_tool_schemas, normalize_tool_arguments
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.loads import apply_gravity_loads
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from struct_core import ResponseSpectrumAnalysis, parse_units


def _frame_2d():
    res = create_frame_model(fc=27580.0, num_bays=2, bay_width=5.0, num_stories=3, story_height=3.5, dimension="2d")
    assert res.ok, res.error
    proj = res.data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    return proj


def _frame_3d(*, set_criteria: bool = True, asymmetric_y: bool = False):
    res = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=4.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
    )
    assert res.ok, res.error
    proj = res.data["project"]
    if asymmetric_y:
        from struct_core import RectangularSection

        sec_stiff = RectangularSection(
            id="COL_STIFF",
            material_id="CONCRETE",
            rebar_material_id="REBAR",
            transverse_rebar_material_id="REBAR",
            cover=proj.model.sections[0].cover,
            b=0.65,
            h=0.65,
        )
        proj.model.sections.append(sec_stiff)
        nodes = {n.id: n for n in proj.model.nodes}
        for el in proj.model.elements:
            ni, nj = nodes[el.start_node], nodes[el.end_node]
            if abs(ni.x - nj.x) < 1e-6 and abs(ni.y - nj.y) < 1e-6 and abs(ni.y) < 1e-6:
                el.section_id = "COL_STIFF"
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    if set_criteria:
        assert set_seismic_criteria(
            proj,
            sds=0.8,
            sd1=0.45,
            tl=8.0,
            site_class="D",
            risk_category="II",
            system_type="rc_smf",
            redundancy_factor=1.0,
        ).ok
    return proj


def test_define_response_spectrum_analysis_design_user_defaults_and_refusals():
    proj = _frame_3d()
    assert define_mass_source(proj, name="MS1", factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MOD_1", num_modes=6, mass_source_id="MS1").ok

    # Design spectrum: defaults for combination, damping_ratio, eccentricity_ratio reported; Ax=1.0 reported
    res_d = define_response_spectrum_analysis(proj, "RSA_X", "x", "design", modal_case_id="MOD_1")
    assert res_d.ok, res_d.error
    assert res_d.data["action"] == "created"
    assert res_d.data["direction"] == "X"
    assert res_d.data["spectrum"] == "design"
    assert res_d.data["design_level"] is True
    assert res_d.data["combination"] == "CQC"
    assert res_d.data["damping_ratio"] == pytest.approx(0.05)
    assert res_d.data["eccentricity_ratio"] == pytest.approx(0.05)
    assert res_d.data["diaphragm_ax"] == {"D1": 1.0, "D2": 1.0}
    applied_names = {d["name"] for d in res_d.data["defaults_applied"]}
    assert {
        defaults.MODAL_COMBINATION.name,
        defaults.MODAL_DAMPING_RATIO.name,
        defaults.ECCENTRICITY_RATIO.name,
    } <= applied_names
    assert any("Ax = 1.0" in m for m in res_d.data["messages"])

    g = float(parse_units(proj.metadata.units).gravity_acceleration)
    stored = next(ac for ac in proj.model.analysis_cases if ac.id == "RSA_X")
    assert isinstance(stored, ResponseSpectrumAnalysis)
    assert stored.spectrum_scale == pytest.approx(1.0, rel=1e-12)
    assert res_d.data["spectrum_scale"] == pytest.approx(1.0, rel=1e-12)

    # User spectrum: elastic default (design_level=False) and design_level=True store spectrum_scale cleanly
    pts = [[0.0, 0.4], [0.2, 1.0], [1.0, 0.5], [4.0, 0.1]]
    res_u = define_response_spectrum_analysis(
        proj, "RSA_U_EL", "Y", "user", spectrum_points=pts, combination="SRSS", eccentricity_ratio=0.0,
        spectrum_scale=1.35,
    )
    assert res_u.ok, res_u.error
    assert res_u.data["design_level"] is False
    assert res_u.data["spectrum_scale"] == pytest.approx(1.35, rel=1e-12)
    assert res_u.data["n_spectrum_points"] == 4

    res_u_dl = define_response_spectrum_analysis(
        proj, "RSA_U_DL", "Y", "user", spectrum_points=pts, design_level=True, spectrum_scale=1.25,
    )
    assert res_u_dl.ok, res_u_dl.error
    assert res_u_dl.data["design_level"] is True
    assert res_u_dl.data["spectrum_scale"] == pytest.approx(1.25, rel=1e-12)

    # Delete RSA case and verify referenced ModalAnalysis cannot be deleted while referenced
    assert not delete_analysis_case(proj, "MOD_1").ok
    assert delete_analysis_case(proj, "RSA_U_DL").ok
    assert delete_analysis_case(proj, "RSA_U_EL").ok
    assert delete_analysis_case(proj, "RSA_X").ok
    assert delete_analysis_case(proj, "MOD_1").ok

    # Refusals
    assert not define_response_spectrum_analysis(proj, "BAD_DIR", "both", "design").ok
    assert not define_response_spectrum_analysis(proj, "BAD_DIR2", "W", "design").ok
    assert not define_response_spectrum_analysis(proj, "BAD_MC", "X", "design", modal_case_id="MISSING").ok
    proj.model.analysis_cases.append(
        ResponseSpectrumAnalysis(id="OTHER_RSA", direction="X", spectrum="user", spectrum_points=[(0.0, 0.5)], spectrum_scale=1.0)
    )
    assert not define_response_spectrum_analysis(proj, "BAD_MC2", "X", "design", modal_case_id="OTHER_RSA").ok
    assert not define_response_spectrum_analysis(proj, "BAD_U_NOPTS", "X", "user").ok
    assert not define_response_spectrum_analysis(proj, "BAD_D_PTS", "X", "design", spectrum_points=pts).ok
    assert not define_response_spectrum_analysis(proj, "BAD_D_FALSE", "X", "design", design_level=False).ok
    assert not define_response_spectrum_analysis(proj, "BAD_AX", "X", "design", diaphragm_ax={"D1": 4.0, "D2": 1.0}).ok

    proj_no_crit = _frame_3d(set_criteria=False)
    assert not define_response_spectrum_analysis(proj_no_crit, "NO_CRIT_D", "X", "design").ok
    assert not define_response_spectrum_analysis(
        proj_no_crit, "NO_CRIT_U", "X", "user", spectrum_points=pts, design_level=True
    ).ok


def test_stored_rsa_case_run_equals_explicit_conflicts_refused_and_uses_modal_mass_source():
    proj_stored = _frame_3d(asymmetric_y=True)
    # The superimposed dead load is in its own pattern (D17); Dead holds the self-weight, whose mass is the element mass
    assert define_mass_source(proj_stored, name="MS_LIGHT", factors={"Superimposed Dead": 0.4},
                              include_added_mass=False).ok
    assert define_mass_source(proj_stored, name="MS_HEAVY", factors={"Superimposed Dead": 1.0},
                              include_added_mass=True).ok
    # Make MS_HEAVY the active model.mass_source so we prove stored RSA follows MOD_LIGHT -> MS_LIGHT instead
    assert define_modal_analysis(proj_stored, "MOD_LIGHT", num_modes=6, mass_source_id="MS_LIGHT").ok
    assert define_modal_analysis(proj_stored, "MOD_HEAVY", num_modes=6, mass_source_id="MS_HEAVY").ok

    pts = [[0.0, 0.4], [0.2, 1.0], [1.0, 0.5], [4.0, 0.1]]
    assert define_response_spectrum_analysis(
        proj_stored,
        "RSA_X",
        "X",
        "design",
        modal_case_id="MOD_LIGHT",
        combination="CQC",
        damping_ratio=0.04,
        eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 1.0, "D2": 1.25},
        spectrum_scale=1.0,
    ).ok
    assert define_response_spectrum_analysis(
        proj_stored,
        "RSA_USER_Y",
        "Y",
        "user",
        modal_case_id="MOD_HEAVY",
        spectrum_points=pts,
        design_level=False,
        spectrum_scale=1.1,
        combination="SRSS",
        eccentricity_ratio=0.0,
    ).ok

    proj_explicit = copy.deepcopy(proj_stored)

    res_s = run_response_spectrum(proj_stored, analysis_case_id="RSA_X")
    assert res_s.ok, res_s.error
    assert res_s.data["stored_case_id"] == "RSA_X"
    assert res_s.data["mass_source"] == "MS_LIGHT"

    res_e = run_response_spectrum(
        proj_explicit,
        analysis_case_id="ADHOC_X",
        spectrum="design",
        direction="x",
        modal_case_id="MOD_LIGHT",
        combination="CQC",
        damping_ratio=0.04,
        eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 1.0, "D2": 1.25},
        spectrum_scale=1.0,
    )
    assert res_e.ok, res_e.error
    assert res_s.data["combined_base_shear"] == pytest.approx(res_e.data["combined_base_shear"], rel=1e-12)
    assert res_s.data["elf_scaling"]["factors"] == pytest.approx(res_e.data["elf_scaling"]["factors"], rel=1e-12)
    assert res_s.data["elf_scaling"]["seismic_weight"] == pytest.approx(res_e.data["elf_scaling"]["seismic_weight"], rel=1e-12)
    assert res_s.data["max_moment_envelope"] == pytest.approx(res_e.data["max_moment_envelope"], rel=1e-12)
    assert proj_stored.analysis_results["RSA_X"].element_results.keys() == proj_explicit.analysis_results["ADHOC_X"].element_results.keys()
    for eid in proj_stored.analysis_results["RSA_X"].element_results:
        assert proj_stored.analysis_results["RSA_X"].element_results[eid].max_moment == pytest.approx(
            proj_explicit.analysis_results["ADHOC_X"].element_results[eid].max_moment, rel=1e-12
        )

    # Matching stored user case matches explicit user run and uses MOD_HEAVY -> MS_HEAVY
    res_su = run_response_spectrum(proj_stored, analysis_case_id="RSA_USER_Y")
    assert res_su.ok, res_su.error
    assert res_su.data["mass_source"] == "MS_HEAVY"
    res_eu = run_response_spectrum(
        proj_explicit,
        analysis_case_id="ADHOC_UY",
        spectrum="user",
        spectrum_curve=pts,
        design_level=False,
        spectrum_scale=1.1,
        direction="y",
        modal_case_id="MOD_HEAVY",
        combination="SRSS",
        eccentricity_ratio=0.0,
    )
    assert res_eu.ok, res_eu.error
    assert res_su.data["combined_base_shear"] == pytest.approx(res_eu.data["combined_base_shear"], rel=1e-12)

    # Different mass source on MOD_LIGHT vs MOD_HEAVY shifts periods and base shear
    assert res_s.data["fundamental_period"] != pytest.approx(res_su.data["fundamental_period"], rel=1e-3)

    # Conflicting explicit arguments are refused; non-conflicting explicit arguments are accepted
    conflicts = [
        {"direction": "y"},
        {"combination": "SRSS"},
        {"damping_ratio": 0.05},
        {"eccentricity_ratio": 0.0},
        {"diaphragm_ax": {"D1": 1.0, "D2": 1.0}},
        {"spectrum": "user"},
        {"design_level": False},
        {"spectrum_scale": 1.5},
        {"cracked_sections": True},
        {"modal_case_id": "MOD_HEAVY"},
        {"n_modes": 4},
        {"spectrum_curve": pts},
        {"ground_motion": "elcentro"},
    ]
    for bad in conflicts:
        fail = run_response_spectrum(proj_stored, analysis_case_id="RSA_X", **bad)
        assert not fail.ok, f"Expected conflict refusal for {bad}"

    ok_match = run_response_spectrum(proj_stored, analysis_case_id="RSA_X", direction="x", combination="CQC", damping_ratio=0.04)
    assert ok_match.ok, ok_match.error


def test_paired_rsa_xy_run_equals_direction_both_and_refuses_mismatch():
    proj_pair = _frame_3d()
    assert define_mass_source(proj_pair, name="MS1", factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj_pair, "MOD1", num_modes=6, mass_source_id="MS1").ok
    for cid, dir_ch in (("RSA_X", "X"), ("RSA_Y", "Y")):
        assert define_response_spectrum_analysis(
            proj_pair,
            cid,
            dir_ch,
            "design",
            modal_case_id="MOD1",
            combination="CQC",
            damping_ratio=0.05,
            eccentricity_ratio=0.05,
            diaphragm_ax={"D1": 1.0, "D2": 1.3},
        ).ok

    proj_ref = copy.deepcopy(proj_pair)
    proj_ref.model.analysis_cases = [c for c in proj_ref.model.analysis_cases if not isinstance(c, ResponseSpectrumAnalysis)]
    res_pair = run_response_spectrum(proj_pair, analysis_case_id="RSA_X", paired_case_id="RSA_Y")
    assert res_pair.ok, res_pair.error
    assert res_pair.data["direction"] == "both"
    assert res_pair.data["stored_case_id"] == "RSA_X"
    assert res_pair.data["paired_case_id"] == "RSA_Y"

    res_both = run_response_spectrum(
        proj_ref,
        analysis_case_id="RSA_X",
        spectrum="design",
        direction="both",
        modal_case_id="MOD1",
        combination="CQC",
        damping_ratio=0.05,
        eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 1.0, "D2": 1.3},
    )
    assert res_both.ok, res_both.error

    # Identical stored keys, base shears, scaling, and forces
    expected_keys = {
        "RSA_X",
        "RSA_X_EX",
        "RSA_X_EX_CENTERED",
        "RSA_X_EX_TORS",
        "RSA_X_EY",
        "RSA_X_EY_CENTERED",
        "RSA_X_EY_TORS",
        "RSA_X_design",
        "dynamic_envelope",
    }
    assert expected_keys <= set(proj_ref.analysis_results)
    assert (expected_keys | {"RSA_Y"}) <= set(proj_pair.analysis_results)
    assert proj_pair.analysis_results["RSA_X"].paired_case_id == "RSA_Y"
    assert proj_pair.analysis_results["RSA_X_design"].paired_case_id == "RSA_Y"
    assert res_pair.data["base_shear_by_direction"] == pytest.approx(res_both.data["base_shear_by_direction"], rel=1e-12)
    assert res_pair.data["elf_scaling"]["factors"] == pytest.approx(res_both.data["elf_scaling"]["factors"], rel=1e-12)
    assert res_pair.data["elf_scaling"]["seismic_weight"] == pytest.approx(res_both.data["elf_scaling"]["seismic_weight"], rel=1e-12)
    assert res_pair.data["max_moment_envelope"] == pytest.approx(res_both.data["max_moment_envelope"], rel=1e-12)

    # Both stored cases show as current in analysis_case_statuses
    st = analysis_case_statuses(proj_pair).data["rows"]
    by_id = {row["case_id"]: row for row in st}
    assert by_id["RSA_X"]["status"] == "current"
    assert by_id["RSA_Y"]["status"] == "current"

    # Pairs differing in any field are refused naming the differing field
    assert define_response_spectrum_analysis(
        proj_pair, "RSA_X2", "X", "design", modal_case_id="MOD1", diaphragm_ax={"D1": 1.0, "D2": 1.3}
    ).ok
    same_dir = run_response_spectrum(proj_pair, analysis_case_id="RSA_X", paired_case_id="RSA_X2")
    assert not same_dir.ok

    mismatches = [
        ("combination", {"combination": "SRSS"}),
        ("damping_ratio", {"damping_ratio": 0.03}),
        ("diaphragm_ax", {"diaphragm_ax": {"D1": 1.0, "D2": 1.0}}),
        ("eccentricity_ratio", {"eccentricity_ratio": 0.0, "diaphragm_ax": None}),
        ("cracked_sections", {"cracked_sections": True}),
    ]
    for expected_field, kwargs in mismatches:
        p = copy.deepcopy(proj_ref)
        base_kw = dict(modal_case_id="MOD1", combination="CQC", damping_ratio=0.05, eccentricity_ratio=0.05,
                       diaphragm_ax={"D1": 1.0, "D2": 1.3})
        assert define_response_spectrum_analysis(p, "RSA_X", "X", "design", **base_kw).ok
        base_kw.update(kwargs)
        assert define_response_spectrum_analysis(p, "RSA_Y_DIFF", "Y", "design", **base_kw).ok
        fail = run_response_spectrum(p, analysis_case_id="RSA_X", paired_case_id="RSA_Y_DIFF")
        assert not fail.ok
        assert expected_field in fail.error.message

    # spectrum_scale mismatch on both design and user pairs
    p_dl_sf = copy.deepcopy(proj_ref)
    assert define_response_spectrum_analysis(p_dl_sf, "RSA_DX", "X", "design", modal_case_id="MOD1", eccentricity_ratio=0.0, spectrum_scale=1.0).ok
    assert define_response_spectrum_analysis(p_dl_sf, "RSA_DY", "Y", "design", modal_case_id="MOD1", eccentricity_ratio=0.0, spectrum_scale=1.2).ok
    fail_dl_sf = run_response_spectrum(p_dl_sf, analysis_case_id="RSA_DX", paired_case_id="RSA_DY")
    assert not fail_dl_sf.ok
    assert "spectrum_scale" in fail_dl_sf.error.message

    pts = [[0.0, 0.4], [1.0, 0.5]]
    p_sf = copy.deepcopy(proj_ref)
    assert define_response_spectrum_analysis(p_sf, "RSA_UX", "X", "user", spectrum_points=pts, modal_case_id="MOD1", eccentricity_ratio=0.0, spectrum_scale=1.0).ok
    assert define_response_spectrum_analysis(p_sf, "RSA_UY", "Y", "user", spectrum_points=pts, modal_case_id="MOD1", eccentricity_ratio=0.0, spectrum_scale=1.5).ok
    fail_sf = run_response_spectrum(p_sf, analysis_case_id="RSA_UX", paired_case_id="RSA_UY")
    assert not fail_sf.ok
    assert "spectrum_scale" in fail_sf.error.message


def test_d14_design_rsa_follows_criteria_r_and_ie_change_at_run_time():
    """D14 reproduction: R=8 -> R=5 in seismic_criteria marks case stale and scales unscaled base shear by 8/5."""
    proj = _frame_3d()
    g = float(parse_units(proj.metadata.units).gravity_acceleration)
    assert define_modal_analysis(proj, "MOD_1", num_modes=6).ok
    res_def = define_response_spectrum_analysis(proj, "RSA_X", "x", "design", modal_case_id="MOD_1")
    assert res_def.ok, res_def.error
    assert res_def.data["spectrum_scale"] == pytest.approx(1.0)

    r1 = run_response_spectrum(proj, analysis_case_id="RSA_X")
    assert r1.ok, r1.error
    assert r1.data["spectrum_scale"] == pytest.approx(1.0)
    assert r1.data["acceleration_scale_factor"]["x"] == pytest.approx(g * 1.0 / 8.0, rel=1e-12)
    assert r1.data["r_factor_by_direction"] == {"x": pytest.approx(8.0)}
    assert r1.data["importance_factor"] == pytest.approx(1.0)
    vt1 = float(r1.data["elf_scaling"]["directions"]["x"]["modal_base_shear"])

    # Change seismic system to rc_imf (R = 5) -> stored RSA_X becomes stale
    assert set_seismic_criteria(
        proj,
        sds=0.8,
        sd1=0.45,
        tl=8.0,
        site_class="D",
        risk_category="II",
        system_type="rc_imf",
        redundancy_factor=1.0,
    ).ok
    st = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st["RSA_X"]["status"] == "stale"
    assert st["RSA_X"]["reason_codes"] == ["seismic_criteria_changed"]  # C14: the criteria, not the model

    # Re-run succeeds with updated R=5 and unscaled modal base shear = (8/5) * vt1
    r2 = run_response_spectrum(proj, analysis_case_id="RSA_X")
    assert r2.ok, r2.error
    assert r2.data["acceleration_scale_factor"]["x"] == pytest.approx(g * 1.0 / 5.0, rel=1e-12)
    assert r2.data["r_factor_by_direction"] == {"x": pytest.approx(5.0)}
    vt2 = float(r2.data["elf_scaling"]["directions"]["x"]["modal_base_shear"])
    assert vt2 == pytest.approx((8.0 / 5.0) * vt1, rel=1e-9)
    st_after = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st_after["RSA_X"]["status"] == "current"


def test_rsa_analysis_case_statuses_lifecycle():
    proj = _frame_3d()
    assert define_mass_source(proj, name="MS1", factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MOD1", num_modes=6, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(proj, "RSA_X", "X", "design", modal_case_id="MOD1").ok
    assert define_response_spectrum_analysis(proj, "RSA_Y", "Y", "design", modal_case_id="MOD1").ok

    # not_run before running
    st0 = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st0["RSA_X"]["status"] == "not_run"
    assert st0["RSA_Y"]["status"] == "not_run"

    # current after paired run
    assert run_response_spectrum(proj, analysis_case_id="RSA_X", paired_case_id="RSA_Y").ok
    st1 = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st1["RSA_X"]["status"] == "current"
    assert st1["RSA_Y"]["status"] == "current"

    # Editing RSA_X case definition stales RSA_X (case_definition_changed)
    assert define_response_spectrum_analysis(proj, "RSA_X", "X", "design", modal_case_id="MOD1", damping_ratio=0.03).ok
    st2 = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st2["RSA_X"]["status"] == "stale"
    assert "case_definition_changed" in st2["RSA_X"]["reason_codes"]

    # Re-run single stored RSA_X -> current again; then edit MS1 -> stale with mass_source_changed
    assert run_response_spectrum(proj, analysis_case_id="RSA_X").ok
    st3 = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st3["RSA_X"]["status"] == "current"

    assert define_mass_source(proj, name="MS1", factors={"Dead": 0.75}).ok
    st4 = {r["case_id"]: r for r in analysis_case_statuses(proj).data["rows"]}
    assert st4["RSA_X"]["status"] == "stale"
    assert "mass_source_changed" in st4["RSA_X"]["reason_codes"]


def test_2d_rsa_result_type_and_spectrum_curve_through_llm_schema():
    proj = _frame_2d()
    pts = [[0.0, 0.3], [0.2, 0.8], [1.0, 0.4], [3.0, 0.1]]

    # 1. spectrum_curve exists in ENGINEERING_TOOL_SCHEMAS for run_response_spectrum and normalizes cleanly
    by_name = {s["function"]["name"]: s for s in ENGINEERING_TOOL_SCHEMAS}
    rsa_props = by_name["run_response_spectrum"]["function"]["parameters"]["properties"]
    assert "spectrum_curve" in rsa_props
    assert "spectrum_points" in by_name["define_response_spectrum_analysis"]["function"]["parameters"]["properties"]
    assert "spectrum_points" not in rsa_props  # one name per tool; spectrum_curve on run_response_spectrum

    norm, norm_warnings = normalize_tool_arguments(
        "run_response_spectrum",
        {"analysis_case_id": "RSA_2D", "spectrum": "user", "spectrum_curve": pts, "direction": "x"},
    )
    assert norm_warnings is None
    assert norm["spectrum_curve"] == pts

    # 2. Dispatch via AgentRunner / tool registry runs 2D RSA and sets result_type == "rsa"
    class _Idle(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="contract")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    import inspect

    tool_map = AgentRunner(provider=_Idle())._tool_map
    assert "spectrum_curve" in inspect.signature(tool_map["run_response_spectrum"]).parameters
    assert any(s["function"]["name"] == "define_response_spectrum_analysis" for s in get_tool_schemas())

    res = tool_map["run_response_spectrum"](proj, **norm)
    assert res.ok, res.error
    assert res.data["solver_used"] == "fem2d"
    assert proj.analysis_results["RSA_2D"].result_type == "rsa"
    assert proj.analysis_results["RSA_2D_EX"].result_type == "rsa"
