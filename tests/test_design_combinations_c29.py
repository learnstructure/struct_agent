"""Regression tests for C29/C32: explicit RSA combinations, case-only storage, and selection."""

import inspect
import pytest

from struct_core import LoadCaseFactor, LoadCombination
from struct_agent import (
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    evaluate_combination,
    generate_load_combinations,
    run_analysis,
    run_design,
    select_design_combinations,
    set_seismic_criteria,
)
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.model_state import is_current


def _build_3d_rsa_project(*, with_diaphragm: bool = False):
    res = create_frame_model(
        fc=30000.0,
        bays_x=1,
        bays_y=1,
        bay_width_x=6.0,
        bay_width_y=6.0,
        num_stories=1,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab" if with_diaphragm else "none",
    )
    assert res.ok, res.error
    proj = res.data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=4.0).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert set_seismic_criteria(
        proj, sds=0.6, sd1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(proj, "RSX", "x", "design", modal_case_id="MODAL", spectrum_scale=1.0).ok
    assert define_response_spectrum_analysis(
        proj, "RSY", "y", "design", modal_case_id="MODAL", spectrum_scale=1.0, paired_case_id="RSX",
    ).ok
    return proj


def test_run_analysis_skips_rsa_combinations_cleanly():
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    rsa_combo_ids = [
        c.id for c in proj.model.load_combinations
        if c.combination_type == "linear_add" and any(f.load_case_id in ("RSX", "RSY") for f in c.factors)
    ]
    assert len(rsa_combo_ids) == 24

    ares = run_analysis(proj, analysis_case_id="Static_1")
    assert ares.ok, ares.error
    assert set(proj.analysis_results) == {lc.id for lc in proj.model.load_cases}
    assert "COMB_1.4D" not in proj.analysis_results
    assert rsa_combo_ids[0] not in proj.analysis_results

    bad = run_analysis(proj, analysis_case_id="Bad_RSA", load_case_id=rsa_combo_ids[0])
    assert not bad.ok
    assert bad.error.error_type == "invalid_input"


@pytest.mark.parametrize("second_order", [False, True])
def test_run_response_spectrum_visible_combinations_only(second_order):
    proj = _build_3d_rsa_project(with_diaphragm=False)
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    if second_order:
        proj.second_order_method = "aci_moment_magnification"
    # Stored keys are case IDs only
    assert set(proj.analysis_results) == {lc.id for lc in proj.model.load_cases} | {"RSX", "RSY"}
    # Flexibility is always stored regardless of second_order_method
    assert proj.analysis_results["RSX"].rsa_pattern_flexibility
    assert proj.analysis_results["RSY"].rsa_pattern_flexibility
    # ENV_STRENGTH evaluates all 26 linear_add combinations on demand
    env_combo = next(c for c in proj.model.load_combinations if c.id == "ENV_STRENGTH")
    env, needs = evaluate_combination(proj, env_combo)
    assert not needs
    assert len(env.combination_factors) == 26
    assert env.moment_magnified == second_order


def test_select_design_combinations_validation_and_staleness():
    sig = inspect.signature(select_design_combinations)
    assert sig.parameters["combination_ids"].default is inspect.Parameter.empty

    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    dead_id = next(lc.id for lc in proj.model.load_cases if lc.load_type == "dead")

    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert run_design(proj, design_case_id="D1").ok
    assert is_current(proj, proj.analysis_results["Dead"])
    assert is_current(proj, proj.design_results["D1"])

    proj.model.load_combinations.append(
        LoadCombination(id="ASD_TEST", factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.0)], kind="service", method="ASD")
    )
    proj.model.load_combinations.append(
        LoadCombination(id="SVC_LRFD", factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.0)], kind="service", method="LRFD")
    )

    for bad in ([], ["COMB_1.4D", "COMB_1.4D"], ["MISSING"], ["ASD_TEST"], ["SVC_LRFD"], ["ENV_STRENGTH"]):
        r_bad = select_design_combinations(proj, combination_ids=bad)
        assert not r_bad.ok, f"Expected refusal for {bad!r}"
        assert r_bad.error.error_type == "invalid_input"

    proj.model.load_combinations = [c for c in proj.model.load_combinations if c.id not in ("ASD_TEST", "SVC_LRFD")]

    r_sel = select_design_combinations(proj, combination_ids=["COMB_1.4D", "COMB_1.2D+1.6L"])
    assert r_sel.ok, r_sel.error
    assert proj.design_combinations == ["COMB_1.4D", "COMB_1.2D+1.6L"]
    assert is_current(proj, proj.analysis_results["Dead"])
    assert not is_current(proj, proj.design_results["D1"])

    r_rst = select_design_combinations(proj, combination_ids=None)
    assert r_rst.ok, r_rst.error
    assert proj.design_combinations is None
    assert is_current(proj, proj.design_results["D1"])


def test_run_design_subset_envelopes_zero_solves_and_preserves_footings_and_stamps(monkeypatch):
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok

    dead_id = next(lc.id for lc in proj.model.load_cases if lc.load_type == "dead")
    live_id = next(lc.id for lc in proj.model.load_cases if lc.load_type == "live")
    proj.model.load_combinations.append(
        LoadCombination(
            id="CUSTOM_RSA",
            factors=[
                LoadCaseFactor(load_case_id=dead_id, factor=1.25),
                LoadCaseFactor(load_case_id=live_id, factor=0.5),
                LoadCaseFactor(load_case_id="RSX", factor=1.0),
            ],
            kind="strength",
            method="LRFD",
        )
    )
    selected = ["COMB_1.32D+1.0L+1.0RSX+0.3RSY", "CUSTOM_RSA"]
    assert select_design_combinations(proj, combination_ids=selected).ok

    import fem3d
    orig_solve = fem3d.Structure.solve

    def _forbid_solve(self, *args, **kwargs):
        raise AssertionError("run_design must perform zero extra FEM solves")

    monkeypatch.setattr(fem3d.Structure, "solve", _forbid_solve)
    try:
        dres = run_design(proj, design_case_id="D_SUB")
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", orig_solve)

    assert dres.ok, dres.error
    dr = proj.design_results["D_SUB"]
    assert dr.design_combination_ids == selected
    assert {"Dead", "Live", "RSX", "RSY"} <= set(dr.source_analysis_stamps)
    assert dr.foundations is not None and dr.foundations.status == "checked"
    for sk in dr.foundations.service_source_keys:
        assert sk in dr.source_analysis_stamps
    assert is_current(proj, dr)
