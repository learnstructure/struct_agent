"""Regression tests for C29 (struct_agent): explicit visible RSA combinations,
run_analysis skipping RSA combos, run_response_spectrum explicit superposition (including
second_order=True), select_design_combinations, and run_design subset enveloping."""

import inspect
import pytest

from struct_core import (
    LoadCaseFactor,
    LoadCombination,
    ResponseSpectrumAnalysis,
)
from struct_load import LoadGenerator
from struct_agent import (
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    define_rigid_diaphragms,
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
    gres = apply_gravity_loads(proj, occupancy="office", superimposed_dead=4.0)
    assert gres.ok, gres.error
    mres = apply_aci_stiffness_modifiers(proj, mode="aci_cracked")
    assert mres.ok, mres.error
    sres = set_seismic_criteria(
        proj,
        sds=0.6,
        sd1=0.4,
        risk_category="II",
        system_type="rc_smf",
        redundancy_factor=1.0,
    )
    assert sres.ok, sres.error
    msres = define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0})
    assert msres.ok, msres.error
    modres = define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1")
    assert modres.ok, modres.error
    rx = define_response_spectrum_analysis(
        proj, "RSX", "x", "design", modal_case_id="MODAL", spectrum_scale=1.0
    )
    assert rx.ok, rx.error
    ry = define_response_spectrum_analysis(
        proj, "RSY", "y", "design", modal_case_id="MODAL", spectrum_scale=1.0,
        paired_case_id="RSX",
    )
    assert ry.ok, ry.error
    return proj


def test_run_analysis_skips_rsa_combinations_cleanly():
    proj = _build_3d_rsa_project()
    cres = generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True)
    assert cres.ok, cres.error
    rsa_combo_ids = [
        c.id for c in proj.model.load_combinations
        if any(f.load_case_id in ("RSX", "RSY") for f in c.factors)
    ]
    assert len(rsa_combo_ids) == 24

    # Static run succeeds and skips RSA combos cleanly
    ares = run_analysis(proj, analysis_case_id="Static_1")
    assert ares.ok, ares.error
    assert sorted(ares.data["skipped_rsa_combinations"]) == sorted(rsa_combo_ids)
    assert "COMB_1.4D" in proj.analysis_results
    assert rsa_combo_ids[0] not in proj.analysis_results

    # Requesting an RSA combo explicitly in run_analysis is refused clearly
    bad = run_analysis(proj, analysis_case_id="Bad_RSA", load_case_id=rsa_combo_ids[0])
    assert not bad.ok
    assert bad.error.error_type == "invalid_input"
    assert "run_response_spectrum" in bad.error.message


@pytest.mark.parametrize("second_order", [False, True])
def test_run_response_spectrum_explicit_rsa_combos_match_internal_1e9(second_order):
    # Project A: NO explicit RSA combos in model.load_combinations (internal generation path)
    proj_internal = _build_3d_rsa_project(with_diaphragm=False)
    r_int = run_response_spectrum(
        proj_internal, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=second_order,
    )
    assert r_int.ok, r_int.error
    env_int = proj_internal.analysis_results["RSX_design"]

    # Project B: explicit visible RSA combos generated in model.load_combinations
    proj_explicit = _build_3d_rsa_project(with_diaphragm=False)
    cres = generate_load_combinations(proj_explicit, standard="ACI318_LRFD", orthogonal_seismic=True)
    assert cres.ok, cres.error
    rsa_combo_ids = [
        c.id for c in proj_explicit.model.load_combinations
        if any(f.load_case_id in ("RSX", "RSY") for f in c.factors)
    ]
    assert len(rsa_combo_ids) == 24

    r_exp = run_response_spectrum(
        proj_explicit, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=second_order,
    )
    assert r_exp.ok, r_exp.error
    env_exp = proj_explicit.analysis_results["RSX_design"]

    # Every explicit RSA combination is stored directly in project.analysis_results
    for cid in rsa_combo_ids:
        assert cid in proj_explicit.analysis_results
        assert proj_explicit.analysis_results[cid].result_type == "combination"

    # Match internal generation numerically to 1e-9 on every element
    assert set(env_exp.element_results.keys()) == set(env_int.element_results.keys())
    for eid in env_int.element_results:
        ei = env_int.element_results[eid]
        ee = env_exp.element_results[eid]
        assert ee.max_axial == pytest.approx(ei.max_axial, rel=1e-9, abs=1e-9)
        assert ee.max_moment == pytest.approx(ei.max_moment, rel=1e-9, abs=1e-9)
        assert ee.max_shear == pytest.approx(ei.max_shear, rel=1e-9, abs=1e-9)
        assert len(ee.forces) == len(ei.forces)
        for fi, fe in zip(ei.forces, ee.forces):
            for attr in ("P", "Vy", "Vz", "T", "My", "Mz"):
                assert getattr(fe, attr) == pytest.approx(getattr(fi, attr), rel=1e-9, abs=1e-9)
    assert env_exp.moment_magnified == env_int.moment_magnified


def test_select_design_combinations_validation_and_staleness():
    # combination_ids must be required (no default)
    sig = inspect.signature(select_design_combinations)
    assert sig.parameters["combination_ids"].default is inspect.Parameter.empty

    proj = _build_3d_rsa_project()
    cres = generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True)
    assert cres.ok, cres.error
    dead_id = next(lc.id for lc in proj.model.load_cases if lc.load_type == "dead")

    ares = run_analysis(proj, analysis_case_id="Static_1")
    assert ares.ok, ares.error
    dres = run_design(proj, design_case_id="D1", analysis_case_id="Static_1")
    assert dres.ok, dres.error
    assert is_current(proj, proj.analysis_results["Static_1"])
    assert is_current(proj, proj.design_results["D1"])

    # Add an ASD combo and a service LRFD combo to test refusals
    proj.model.load_combinations.append(
        LoadCombination(
            id="ASD_TEST",
            factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.0)],
            kind="service",
            method="ASD",
        )
    )
    proj.model.load_combinations.append(
        LoadCombination(
            id="SVC_LRFD",
            factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.0)],
            kind="service",
            method="LRFD",
        )
    )

    # Refusals
    for bad in ([], ["COMB_1.4D", "COMB_1.4D"], ["MISSING"], ["ASD_TEST"], ["SVC_LRFD"]):
        r_bad = select_design_combinations(proj, combination_ids=bad)
        assert not r_bad.ok, f"Expected refusal for {bad!r}"
        assert r_bad.error.error_type == "invalid_input"

    # Remove the extra combos so Static_1's combination stamp stays unchanged for the reset check
    proj.model.load_combinations = [c for c in proj.model.load_combinations if c.id not in ("ASD_TEST", "SVC_LRFD")]

    # Valid selection invalidates design ONLY; analysis results remain current
    r_sel = select_design_combinations(proj, combination_ids=["COMB_1.4D", "COMB_1.2D+1.6L"])
    assert r_sel.ok, r_sel.error
    assert proj.design_combinations == ["COMB_1.4D", "COMB_1.2D+1.6L"]
    assert is_current(proj, proj.analysis_results["Static_1"])
    assert is_current(proj, proj.analysis_results["COMB_1.4D"])
    assert not is_current(proj, proj.design_results["D1"])

    # Reset with None restores the selected analysis case's combinations.
    r_rst = select_design_combinations(proj, combination_ids=None)
    assert r_rst.ok, r_rst.error
    assert proj.design_combinations is None
    assert is_current(proj, proj.design_results["D1"])


def test_run_design_subset_envelopes_zero_solves_and_preserves_footings_and_stamps(monkeypatch):
    proj = _build_3d_rsa_project()
    cres = generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True)
    assert cres.ok, cres.error
    # Run static and RSA analyses
    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok

    # Add an UNSOLVED custom LRFD RSA combination referencing dead, live, RSX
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

    # Guard: ZERO FEM solves permitted during run_design
    import fem3d
    orig_solve = fem3d.Structure.solve

    def _forbid_solve(self, *args, **kwargs):
        raise AssertionError("run_design must perform zero extra FEM solves when superposing selected combinations")

    monkeypatch.setattr(fem3d.Structure, "solve", _forbid_solve)
    try:
        dres = run_design(proj, design_case_id="D_SUB", analysis_case_id="RSX_design")
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", orig_solve)

    assert dres.ok, dres.error
    dr = proj.design_results["D_SUB"]
    assert dr.design_combination_ids == selected
    assert "COMB_1.32D+1.0L+1.0RSX+0.3RSY" in dr.source_analysis_stamps
    assert dr.foundations is not None
    assert dr.foundations.status == "checked"
    # Every service source key used by footings is stamped
    for sk in dr.foundations.service_source_keys:
        assert sk in dr.source_analysis_stamps
    assert is_current(proj, dr)
