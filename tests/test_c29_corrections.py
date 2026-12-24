"""Regression tests for C29 corrections (B1–B4, updated for C32 case-only storage).

The moments with response spectrum terms were recomputed in C36b with the solver of before it, for the unrounded base
shear that scales the spectrum: V = C_s W = 0.075 x 118.2279525 = 8.8670964 kN (it was 8.867 kN).
"""

from __future__ import annotations

import copy
import pytest

from struct_core import CombinationFactor, LoadCombination, Project
from struct_agent import (
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    apply_seismic_loads,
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
from rsa_helpers import asce7_function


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
        proj,
        sds=0.6,
        sd1=0.4, s1=0.4,
        risk_category="II",
        system_type="rc_smf",
        redundancy_factor=1.0,
    ).ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(
        proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=1.0
    ).ok
    assert define_response_spectrum_analysis(
        proj, "RSY", "y", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=1.0, paired_case_id="RSX"
    ).ok
    return proj


def _max_abs_mz(res) -> float:
    return max(
        abs(st.M3)
        for er in res.element_results.values()
        for st in er.forces
    )


def _eval(proj: Project, cid: str):
    comb = next(c for c in proj.model.load_combinations if c.id == cid)
    res, needs = evaluate_combination(proj, comb)
    assert not needs, needs
    return res


def _round_trip_json(proj: Project) -> Project:
    return Project.model_validate_json(proj.model_dump_json())


def _station_tuple_map(res):
    return {
        str(eid): [
            (round(s.station, 9), s.P, s.V2, s.V3, s.T, s.M2, s.M3)
            for s in er.forces
        ]
        for eid, er in sorted(res.element_results.items(), key=lambda item: str(item[0]))
    }


def _assert_same_station_forces(a, b, tol=1e-9):
    ma, mb = _station_tuple_map(a), _station_tuple_map(b)
    assert set(ma) == set(mb)
    for eid in ma:
        assert len(ma[eid]) == len(mb[eid])
        for row_a, row_b in zip(ma[eid], mb[eid]):
            for va, vb in zip(row_a, row_b):
                assert va == pytest.approx(vb, rel=tol, abs=tol), (eid, row_a, row_b)


def _assert_same_reactions(a, b, tol=1e-9):
    ra = {str(k): v.reaction for k, v in a.node_results.items() if v.reaction is not None}
    rb = {str(k): v.reaction for k, v in b.node_results.items() if v.reaction is not None}
    assert set(ra) == set(rb)
    for nid in ra:
        for comp in ("fx", "fy", "fz", "mx", "my", "mz"):
            assert getattr(ra[nid], comp) == pytest.approx(getattr(rb[nid], comp), rel=tol, abs=tol)


# ---------------------------------------------------------------------------
# B1: Explicit RSA combination currency (case-only storage)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "second_order, expected_before, expected_after",
    [
        (False, 48.03336482467646, 50.41893253547914),
        (True, 48.04310527567567, 50.43841343747663),
    ],
)
def test_b1_factor_edit_stales_combo_and_rsa_envelope_keeps_raw_rsa_current(
    second_order, expected_before, expected_after
):
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    if second_order:
        proj.design_preferences.second_order_method = "aci_moment_magnification"
    assert _max_abs_mz(_eval(proj, target_id)) == pytest.approx(expected_before, rel=1e-9)

    assert run_design(proj, design_case_id="D_PRE").ok
    assert is_current(proj, proj.design_results["D_PRE"])

    # Edit RSX factor from 1.0 to 2.0 in place without changing the combination ID
    comb = next(c for c in proj.model.load_combinations if c.id == target_id)
    for f in comb.factors:
        if f.case_id == "RSX":
            f.factor = 2.0

    # Raw case results stay current; design becomes stale; evaluated target updates with zero solves
    for raw_key in ("RSX", "RSY", "Dead", "Live"):
        assert is_current(proj, proj.analysis_results[raw_key]), raw_key
    assert not is_current(proj, proj.design_results["D_PRE"])
    assert _max_abs_mz(_eval(proj, target_id)) == pytest.approx(expected_after, rel=1e-9)

    rt = _round_trip_json(proj)
    assert is_current(rt, rt.analysis_results["RSX"])
    assert not is_current(rt, rt.design_results["D_PRE"])

    assert run_design(proj, design_case_id="D_POST").ok
    assert is_current(proj, proj.design_results["D_POST"])


def test_b1_add_remove_replace_and_eligibility_change_stale_rsa_envelope():
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert run_design(proj, design_case_id="D1").ok

    # 1. Add a new eligible RSA combination -> design stale, raw cases current
    p_add = copy.deepcopy(proj)
    dead_id = next(lc.id for lc in p_add.model.load_patterns if lc.load_type == "dead")
    p_add.model.load_combinations.append(
        LoadCombination(
            id="EXTRA_RSA",
            factors=[CombinationFactor(case_id=dead_id, factor=1.2), CombinationFactor(case_id="RSX", factor=0.8)],
            kind="strength",
            method="LRFD",
        )
    )
    assert not is_current(p_add, p_add.design_results["D1"])
    assert is_current(p_add, p_add.analysis_results["RSX"])

    # 2. Remove an existing RSA combination -> design stale, raw cases current
    p_rem = copy.deepcopy(proj)
    p_rem.model.load_combinations = [c for c in p_rem.model.load_combinations if c.id != target_id]
    assert not is_current(p_rem, p_rem.design_results["D1"])
    assert is_current(p_rem, p_rem.analysis_results["RSX"])

    # 3. Same-ID replacement with different factors -> design stale, raw cases current
    p_rep = copy.deepcopy(proj)
    idx = next(i for i, c in enumerate(p_rep.model.load_combinations) if c.id == target_id)
    p_rep.model.load_combinations[idx] = LoadCombination(
        id=target_id,
        factors=[CombinationFactor(case_id=dead_id, factor=1.5), CombinationFactor(case_id="RSX", factor=1.0)],
        kind="strength",
        method="LRFD",
    )
    assert not is_current(p_rep, p_rep.design_results["D1"])
    assert is_current(p_rep, p_rep.analysis_results["RSX"])

    # 4. Eligibility change (LRFD strength -> ASD service) -> design stale, raw cases current
    p_elig = copy.deepcopy(proj)
    comb_e = next(c for c in p_elig.model.load_combinations if c.id == target_id)
    comb_e.kind = "service"
    comb_e.method = "ASD"
    assert not is_current(p_elig, p_elig.design_results["D1"])
    assert is_current(p_elig, p_elig.analysis_results["RSX"])

    # 5. Changing design_combinations alone invalidates ONLY designs/detailing, never analyses
    assert select_design_combinations(proj, combination_ids=[target_id]).ok
    assert not is_current(proj, proj.design_results["D1"])
    assert not is_current(proj, proj.detailing_results["D1"])
    for key in ("RSX", "RSY", "Dead", "Live"):
        assert is_current(proj, proj.analysis_results[key]), key


def test_b1_stored_result_identity_and_provenance_validated():
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok

    orig = _eval(proj, target_id)
    bogus = orig.model_copy(update={"combination_factors": {target_id: {"Dead": 9.9, "RSX": 9.9}}})
    proj.analysis_results[target_id] = bogus

    dres = run_design(proj, design_case_id="D_CHK", combination_ids=[target_id])
    assert dres.ok, dres.error
    # Design evaluates from case results and never trusts a stored combination key
    assert target_id not in proj.design_results["D_CHK"].source_analysis_stamps


# ---------------------------------------------------------------------------
# B2: Preserve second-order effects on unsolved / mixed selections
# ---------------------------------------------------------------------------
def test_b2_unsolved_duplicate_rsa_combo_preserves_second_order_zero_solves(monkeypatch):
    orig_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    dup_id = "DUP_RSA_SECOND_ORDER"
    expected_mz = 48.04310527567567

    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    proj.design_preferences.second_order_method = "aci_moment_magnification"
    ev_orig = _eval(proj, orig_id)
    assert ev_orig.moment_magnified is True
    assert _max_abs_mz(ev_orig) == pytest.approx(expected_mz, rel=1e-9)

    orig_comb = next(c for c in proj.model.load_combinations if c.id == orig_id)
    proj.model.load_combinations.append(
        LoadCombination(
            id=dup_id,
            factors=list(orig_comb.factors),
            kind="strength",
            method="LRFD",
        )
    )

    import fem3d
    real_solve = fem3d.Structure.solve

    def _forbid_solve(self, *args, **kwargs):
        raise AssertionError("Zero extra FEM solves allowed when evaluating second-order RSA combos")

    monkeypatch.setattr(fem3d.Structure, "solve", _forbid_solve)
    try:
        r_dup = run_design(proj, design_case_id="D_DUP", combination_ids=[dup_id])
        r_mix = run_design(proj, design_case_id="D_MIX", combination_ids=[orig_id, dup_id])
        r_orig = run_design(proj, design_case_id="D_ORIG", combination_ids=[orig_id])
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", real_solve)

    assert r_dup.ok, r_dup.error
    assert r_mix.ok, r_mix.error
    assert r_orig.ok, r_orig.error
    assert is_current(proj, proj.design_results["D_DUP"])
    assert r_dup.data["analysis_basis"]["moment_magnified"] is True
    assert r_mix.data["analysis_basis"]["moment_magnified"] is True
    assert r_dup.data["governing_dcr"] == pytest.approx(r_orig.data["governing_dcr"], rel=1e-9)
    assert r_mix.data["governing_dcr"] == pytest.approx(r_orig.data["governing_dcr"], rel=1e-9)
    c_orig = proj.design_results["D_ORIG"].element_results["C_1_1_1"].flexure
    c_dup = proj.design_results["D_DUP"].element_results["C_1_1_1"].flexure
    assert c_dup is not None and c_orig is not None
    assert c_dup.dcr == pytest.approx(c_orig.dcr, rel=1e-9)
    assert c_dup.mu == pytest.approx(c_orig.mu, rel=1e-9)


def test_b2_unsolved_static_combo_preserves_second_order_zero_solves(monkeypatch):
    proj = _build_3d_rsa_project()
    assert apply_seismic_loads(proj, direction="both", mass_source_id="MS1").ok
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    proj.design_preferences.second_order_method = "aci_moment_magnification"

    static_seis_ids = {
        str(lc.id) for lc in proj.model.load_patterns
        if lc.load_type == "seismic" and str(lc.direction or "").upper() == "X"
    }
    orig_id = next(
        c.id for c in proj.model.load_combinations
        if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"
        and any(str(f.case_id) in static_seis_ids for f in c.factors)
        and not any(str(f.case_id) in ("RSX", "RSY") for f in c.factors)
    )
    orig_comb = next(c for c in proj.model.load_combinations if c.id == orig_id)
    assert _eval(proj, orig_id).moment_magnified is True

    r_orig = run_design(proj, design_case_id="D_ORIG", combination_ids=[orig_id])
    assert r_orig.ok, r_orig.error
    proj.model.load_combinations.append(
        LoadCombination(id="DUP_STATIC_SECOND_ORDER", factors=list(orig_comb.factors), kind="strength", method="LRFD")
    )

    import fem3d
    real_solve = fem3d.Structure.solve

    def _forbid_solve(self, *args, **kwargs):
        raise AssertionError("Zero extra FEM solves allowed for static second-order evaluation")

    monkeypatch.setattr(fem3d.Structure, "solve", _forbid_solve)
    try:
        r_rec = run_design(proj, design_case_id="D_REC", combination_ids=["DUP_STATIC_SECOND_ORDER"])
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", real_solve)

    assert r_rec.ok, r_rec.error
    assert r_rec.data["analysis_basis"]["moment_magnified"] is True
    assert r_rec.data["governing_dcr"] == pytest.approx(r_orig.data["governing_dcr"], rel=1e-9)
    assert is_current(proj, proj.design_results["D_REC"])


def test_b2_refuses_incompatible_second_order_or_missing_flexibility():
    orig_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj2 = _build_3d_rsa_project()
    assert generate_load_combinations(proj2, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj2).ok
    assert run_response_spectrum(proj2, analysis_case_id="RSX", paired_case_id="RSY").ok
    proj2.design_preferences.second_order_method = "aci_moment_magnification"
    # Simulate RSA result lacking rsa_pattern_flexibility / story_flexibility
    proj2.analysis_results["RSX"] = proj2.analysis_results["RSX"].model_copy(
        update={"story_flexibility": None, "rsa_pattern_flexibility": None}
    )
    refused = run_design(proj2, design_case_id="D_LEGACY", combination_ids=[orig_id])
    assert not refused.ok
    assert refused.error.error_type == "invalid_input"
    assert "run_response_spectrum" in refused.error.message


# ---------------------------------------------------------------------------
# B3: Directional RSA sources, active-case independence, torsion, unavailable
# ---------------------------------------------------------------------------
def test_b3_selected_rsa_combo_independent_of_active_case_and_preserves_footings():
    orig_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    dup_id = "DUP_RSA_ACTIVE_INDEP"
    expected_my_col = -27.96859941375772

    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    orig_comb = next(c for c in proj.model.load_combinations if c.id == orig_id)
    proj.model.load_combinations.append(
        LoadCombination(id=dup_id, factors=list(orig_comb.factors), kind="strength", method="LRFD")
    )

    ref_my = _eval(proj, orig_id).element_results["C_1_1_1"].forces[0].M2
    assert ref_my == pytest.approx(expected_my_col, rel=1e-9)

    designs = {}
    for ref_case in ("Static_1", "RSX", "RSY", None):
        label = f"D_{ref_case or 'NONE'}"
        dres = run_design(proj, design_case_id=label, combination_ids=[dup_id])
        assert dres.ok, (ref_case, dres.error)
        designs[ref_case] = proj.design_results[label]

    ref_dr = designs["RSX"]
    assert ref_dr.foundations is not None and ref_dr.foundations.status == "checked"
    assert "RSX" in ref_dr.foundations.service_source_keys
    assert "RSY" in ref_dr.foundations.service_source_keys
    assert ref_dr.element_results["C_1_1_1"].flexure is not None
    assert run_design(proj, design_case_id="D_ORIG", combination_ids=[orig_id]).ok
    orig_dr = proj.design_results["D_ORIG"]
    assert ref_dr.governing_dcr == pytest.approx(orig_dr.governing_dcr, rel=1e-9)
    assert ref_dr.element_results["C_1_1_1"].flexure.mu == pytest.approx(
        orig_dr.element_results["C_1_1_1"].flexure.mu, rel=1e-9
    )

    for ref_case, dr in designs.items():
        assert dr.governing_dcr == pytest.approx(ref_dr.governing_dcr, rel=1e-9), ref_case
        assert dr.foundations.service_source_keys == ref_dr.foundations.service_source_keys, ref_case
        assert dr.foundations.governing_footing_dcr == pytest.approx(
            ref_dr.foundations.governing_footing_dcr, rel=1e-9
        ), ref_case
        assert dr.source_analysis_stamps == ref_dr.source_analysis_stamps, ref_case
        assert dr.design_combination_ids == [dup_id], ref_case


def test_b3_mixed_static_rsa_and_error_guards():
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    r_mix = run_design(
        proj,
        design_case_id="D_MIX",
        combination_ids=["COMB_1.4D", "COMB_1.32D+1.0L+1.0RSX+0.3RSY"],
    )
    assert r_mix.ok, r_mix.error

    # Missing directional case result refused
    p_stale = copy.deepcopy(proj)
    del p_stale.analysis_results["RSY"]
    dead_id = next(lc.id for lc in p_stale.model.load_patterns if lc.load_type == "dead")
    p_stale.model.load_combinations.append(
        LoadCombination(
            id="NEED_RSY",
            factors=[CombinationFactor(case_id=dead_id, factor=1.2), CombinationFactor(case_id="RSY", factor=1.0)],
            kind="strength",
            method="LRFD",
        )
    )
    r_miss = run_design(p_stale, design_case_id="D_MISS", combination_ids=["NEED_RSY"])
    assert not r_miss.ok and r_miss.error.error_type == "invalid_input"


def test_b3_accidental_torsion_explicit_rsa_combos_preserve_centered_plus_torsion():
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"

    proj_exp = _build_3d_rsa_project(with_diaphragm=True)
    assert generate_load_combinations(proj_exp, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj_exp).ok
    assert run_response_spectrum(proj_exp, analysis_case_id="RSX", paired_case_id="RSY").ok

    tors_x = abs(proj_exp.analysis_results["RSX"].rsa_static_torsion_result.element_results["C_1_1_1"].forces[0].T)
    tors_y = abs(proj_exp.analysis_results["RSY"].rsa_static_torsion_result.element_results["C_1_1_1"].forces[0].T)
    assert tors_x > 1e-3 and tors_y > 1e-3
    comb_t = _eval(proj_exp, target_id).element_results["C_1_1_1"].forces[0].T
    assert abs(comb_t) == pytest.approx(max(1.0 * tors_x, 0.3 * tors_y), rel=1e-6)
    assert len(_eval(proj_exp, "ENV_STRENGTH").combination_factors) == 82

    orig_comb = next(c for c in proj_exp.model.load_combinations if c.id == target_id)
    proj_exp.model.load_combinations.append(
        LoadCombination(id="DUP_TORS", factors=list(orig_comb.factors), kind="strength", method="LRFD")
    )
    assert run_design(proj_exp, design_case_id="D_ORIG", combination_ids=[target_id]).ok
    assert run_design(proj_exp, design_case_id="D_DUP", combination_ids=["DUP_TORS"]).ok
    assert proj_exp.design_results["D_DUP"].governing_dcr == pytest.approx(
        proj_exp.design_results["D_ORIG"].governing_dcr, rel=1e-9
    )


def test_b3_unavailable_direction_refused_never_falls_back_to_internal():
    res = create_frame_model(
        fc=30000.0, bays_x=1, bays_y=1, bay_width_x=6.0, bay_width_y=6.0,
        num_stories=1, story_height=3.5, dimension="3d", slab_type="none",
    )
    proj = res.data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=4.0).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert set_seismic_criteria(
        proj, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0
    ).ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=1.0).ok
    assert define_response_spectrum_analysis(proj, "RSY", "y", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=1.0).ok
    dead_id = next(lc.id for lc in proj.model.load_patterns if lc.load_type == "dead")
    proj.model.load_combinations = [
        LoadCombination(
            id="ORTH_ONLY",
            factors=[
                CombinationFactor(case_id=dead_id, factor=1.32),
                CombinationFactor(case_id="RSX", factor=1.0),
                CombinationFactor(case_id="RSY", factor=0.3),
            ],
            kind="strength",
            method="LRFD",
        )
    ]
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX").ok
    # Evaluating ORTH_ONLY must refuse because RSY has not been run
    ev_res, needs = evaluate_combination(proj, proj.model.load_combinations[0])
    assert ev_res is None and any(r.case_id == "RSY" for r in needs)


# ---------------------------------------------------------------------------
# B4: Reset semantics clarity
# ---------------------------------------------------------------------------
def test_b4_reset_semantics_mode_and_scope_distinction():
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert len(proj.model.load_combinations) == 27  # 26 linear_add + ENV_STRENGTH
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok

    r_rst = select_design_combinations(proj, combination_ids=None)
    assert r_rst.ok
    assert r_rst.data["mode"] == "all_eligible"

    d_stat = run_design(proj, design_case_id="D_STAT", combination_ids=["COMB_1.4D", "COMB_1.2D+1.6L"])
    d_rsa = run_design(proj, design_case_id="D_RSA")
    assert d_stat.ok and d_rsa.ok
    assert len(proj.design_results["D_STAT"].design_combination_ids) == 2
    assert len(proj.design_results["D_RSA"].design_combination_ids) == 26

    assert select_design_combinations(proj, combination_ids=["COMB_1.4D"]).ok
    d_ov = run_design(proj, design_case_id="D_OV", combination_ids=["COMB_1.2D+1.6L"])
    assert d_ov.ok and proj.design_results["D_OV"].design_combination_ids == ["COMB_1.2D+1.6L"]
