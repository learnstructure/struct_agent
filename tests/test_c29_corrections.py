"""Regression tests for C29 corrections (B1–B4, Decision D23 part 1).

All tests import only public symbols that existed in the pre-correction C29 overlay so every test
fails individually on its behavioral assertion against ``scratch/pre_correction`` and passes after
the corrections.
"""

from __future__ import annotations

import copy
import pytest

from struct_core import LoadCaseFactor, LoadCombination, Project
from struct_agent import (
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    apply_seismic_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    generate_load_combinations,
    run_analysis,
    run_design,
    select_design_combinations,
    set_seismic_criteria,
)
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.model_state import is_current, stale_reasons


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
        sd1=0.4,
        risk_category="II",
        system_type="rc_smf",
        redundancy_factor=1.0,
    ).ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(
        proj, "RSX", "x", "design", modal_case_id="MODAL", spectrum_scale=1.0
    ).ok
    assert define_response_spectrum_analysis(
        proj, "RSY", "y", "design", modal_case_id="MODAL", spectrum_scale=1.0, paired_case_id="RSX"
    ).ok
    return proj


def _max_abs_mz(res) -> float:
    return max(
        abs(st.Mz)
        for er in res.element_results.values()
        for st in er.forces
    )


def _round_trip_json(proj: Project) -> Project:
    return Project.model_validate_json(proj.model_dump_json())


def _station_tuple_map(res):
    return {
        str(eid): [
            (round(s.station, 9), s.P, s.Vy, s.Vz, s.T, s.My, s.Mz)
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
# B1: Explicit RSA combination currency
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "second_order, expected_before, expected_after",
    [
        (False, 48.03333887998047, 50.41888064608717),
        (True, 48.043079225045545, 50.4383613362164),
    ],
)
def test_b1_factor_edit_stales_combo_and_rsa_envelope_keeps_raw_rsa_current(
    second_order, expected_before, expected_after
):
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1", second_order=second_order).ok
    assert run_response_spectrum(
        proj, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=second_order,
    ).ok
    assert _max_abs_mz(proj.analysis_results[target_id]) == pytest.approx(expected_before, rel=1e-9)

    assert run_design(proj, design_case_id="D_PRE", analysis_case_id="RSX_design").ok
    assert is_current(proj, proj.design_results["D_PRE"])

    # Edit RSX factor from 1.0 to 2.0 in place without changing the combination ID
    comb = next(c for c in proj.model.load_combinations if c.id == target_id)
    for f in comb.factors:
        if f.load_case_id == "RSX":
            f.factor = 2.0

    # Stored combo and RSX_design are stale; raw directional RSA and gravity stay current
    assert "combinations_changed" in stale_reasons(proj, proj.analysis_results[target_id])
    assert "combinations_changed" in stale_reasons(proj, proj.analysis_results["RSX_design"])
    for raw_key in ("RSX", "RSY", "RSX_EX", "RSX_EY", "RSX_Dead"):
        assert is_current(proj, proj.analysis_results[raw_key]), raw_key

    # Stale status survives JSON round-trip
    rt = _round_trip_json(proj)
    assert not is_current(rt, rt.analysis_results[target_id])
    assert not is_current(rt, rt.analysis_results["RSX_design"])
    assert is_current(rt, rt.analysis_results["RSX_EX"])

    # run_design refuses obsolete RSX_design forces
    refused = run_design(proj, design_case_id="D_BAD", analysis_case_id="RSX_design")
    assert not refused.ok

    # Reanalysis updates forces to expected_after; earlier design remains stale
    assert run_response_spectrum(
        proj, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=second_order,
    ).ok
    assert _max_abs_mz(proj.analysis_results[target_id]) == pytest.approx(expected_after, rel=1e-9)
    assert is_current(proj, proj.analysis_results[target_id])
    assert is_current(proj, proj.analysis_results["RSX_design"])
    assert not is_current(proj, proj.design_results["D_PRE"])

    assert run_design(proj, design_case_id="D_POST", analysis_case_id="RSX_design").ok
    assert is_current(proj, proj.design_results["D_POST"])


def test_b1_add_remove_replace_and_eligibility_change_stale_rsa_envelope():
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok
    assert run_design(proj, design_case_id="D1", analysis_case_id="RSX_design").ok

    # 1. Add a new eligible RSA combination -> RSX_design stale, raw RSA current
    p_add = copy.deepcopy(proj)
    dead_id = next(lc.id for lc in p_add.model.load_cases if lc.load_type == "dead")
    p_add.model.load_combinations.append(
        LoadCombination(
            id="EXTRA_RSA",
            factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.2), LoadCaseFactor(load_case_id="RSX", factor=0.8)],
            kind="strength",
            method="LRFD",
        )
    )
    assert "combinations_changed" in stale_reasons(p_add, p_add.analysis_results["RSX_design"])
    assert is_current(p_add, p_add.analysis_results["RSX_EX"])

    # 2. Remove an existing RSA combination -> RSX_design and removed stored combo stale
    p_rem = copy.deepcopy(proj)
    p_rem.model.load_combinations = [c for c in p_rem.model.load_combinations if c.id != target_id]
    assert "combinations_changed" in stale_reasons(p_rem, p_rem.analysis_results["RSX_design"])
    assert "combinations_changed" in stale_reasons(p_rem, p_rem.analysis_results[target_id])
    assert is_current(p_rem, p_rem.analysis_results["RSX_EX"])

    # 3. Same-ID replacement with different factors -> both stale
    p_rep = copy.deepcopy(proj)
    idx = next(i for i, c in enumerate(p_rep.model.load_combinations) if c.id == target_id)
    p_rep.model.load_combinations[idx] = LoadCombination(
        id=target_id,
        factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.5), LoadCaseFactor(load_case_id="RSX", factor=1.0)],
        kind="strength",
        method="LRFD",
    )
    assert "combinations_changed" in stale_reasons(p_rep, p_rep.analysis_results[target_id])
    assert "combinations_changed" in stale_reasons(p_rep, p_rep.analysis_results["RSX_design"])

    # 4. Eligibility change (LRFD strength -> ASD service) -> both stale
    p_elig = copy.deepcopy(proj)
    comb_e = next(c for c in p_elig.model.load_combinations if c.id == target_id)
    comb_e.kind = "service"
    comb_e.method = "ASD"
    assert "combinations_changed" in stale_reasons(p_elig, p_elig.analysis_results[target_id])
    assert "combinations_changed" in stale_reasons(p_elig, p_elig.analysis_results["RSX_design"])

    # 5. Changing design_combinations alone invalidates ONLY designs/detailing, never analyses
    assert select_design_combinations(proj, combination_ids=[target_id]).ok
    assert not is_current(proj, proj.design_results["D1"])
    assert not is_current(proj, proj.detailing_results["D1"])
    for key in (target_id, "RSX_design", "RSX", "RSY", "RSX_EX", "RSX_EY", "RSX_Dead"):
        assert is_current(proj, proj.analysis_results[key]), key


def test_b1_stored_result_identity_and_provenance_validated():
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok

    orig = proj.analysis_results[target_id]
    # Corrupt stored combination_factors so key matches ID but provenance factors do not
    bogus = orig.model_copy(update={"combination_factors": {target_id: {"Dead": 9.9, "RSX": 9.9}}})
    proj.analysis_results[target_id] = bogus

    dres = run_design(proj, design_case_id="D_CHK", combination_ids=[target_id])
    assert dres.ok, dres.error
    # Must NOT have blindly trusted the bogus stored key
    assert target_id not in proj.design_results["D_CHK"].source_analysis_stamps


# ---------------------------------------------------------------------------
# B2: Preserve second-order effects on unsolved / mixed selections
# ---------------------------------------------------------------------------
def test_b2_unsolved_duplicate_rsa_combo_preserves_second_order_zero_solves(monkeypatch):
    orig_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    dup_id = "DUP_RSA_SECOND_ORDER"
    expected_mz = 48.043079225045545

    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1", second_order=True).ok
    assert run_response_spectrum(
        proj, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=True,
    ).ok
    assert proj.analysis_results[orig_id].moment_magnified is True
    assert _max_abs_mz(proj.analysis_results[orig_id]) == pytest.approx(expected_mz, rel=1e-9)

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
        raise AssertionError("Zero extra FEM solves allowed when reconstructing second-order RSA combos")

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
    assert run_analysis(proj, analysis_case_id="Static_1", second_order=True).ok

    # Pick a lateral static combination that actually has second-order magnification
    static_seis_ids = {
        str(lc.id) for lc in proj.model.load_cases
        if lc.load_type == "seismic" and str(lc.direction or "").upper() == "X"
    }
    orig_id = next(
        c.id for c in proj.model.load_combinations
        if c.kind == "strength" and c.method == "LRFD"
        and any(str(f.load_case_id) in static_seis_ids for f in c.factors)
        and not any(str(f.load_case_id) in ("RSX", "RSY") for f in c.factors)
    )
    orig_comb = next(c for c in proj.model.load_combinations if c.id == orig_id)
    assert proj.analysis_results[orig_id].moment_magnified is True

    # (a) Appending a new combo stales static primary cases (combinations_changed); must refuse, not reuse stale
    p_stale = copy.deepcopy(proj)
    p_stale.model.load_combinations.append(
        LoadCombination(id="DUP_STATIC_SECOND_ORDER", factors=list(orig_comb.factors), kind="strength", method="LRFD")
    )
    r_stale = run_design(p_stale, design_case_id="D_STALE", combination_ids=["DUP_STATIC_SECOND_ORDER"])
    assert not r_stale.ok and r_stale.error.error_type == "invalid_input"

    # (b) With current static primary cases and Static_1 (story_flexibility stored), deleting the stored combo
    #     reconstructs exact second-order forces with zero extra FEM solves
    assert run_design(proj, design_case_id="D_ORIG", combination_ids=[orig_id]).ok
    del proj.analysis_results[orig_id]

    import fem3d
    real_solve = fem3d.Structure.solve

    def _forbid_solve(self, *args, **kwargs):
        raise AssertionError("Zero extra FEM solves allowed for static second-order reconstruction")

    monkeypatch.setattr(fem3d.Structure, "solve", _forbid_solve)
    try:
        r_rec = run_design(proj, design_case_id="D_REC", combination_ids=[orig_id])
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", real_solve)

    assert r_rec.ok, r_rec.error
    assert r_rec.data["analysis_basis"]["moment_magnified"] is True
    assert r_rec.data["governing_dcr"] == pytest.approx(proj.design_results["D_ORIG"].governing_dcr, rel=1e-9)
    assert is_current(proj, proj.design_results["D_REC"])


def test_b2_refuses_incompatible_second_order_or_missing_flexibility():
    # Case 1: first-order static mixed with second-order RSA
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1", second_order=False).ok
    assert run_response_spectrum(
        proj, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=True,
    ).ok
    mixed = run_design(
        proj,
        design_case_id="D_BAD_MIX",
        combination_ids=["COMB_1.4D", "COMB_1.32D+1.0L+1.0RSX+0.3RSY"],
    )
    assert not mixed.ok
    assert mixed.error.error_type == "invalid_input"
    assert "second_order" in mixed.error.message

    # Case 2: legacy moment_magnified=True RSA result lacking story_flexibility + unsolved RSA combo
    orig_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    dup_id = "DUP_LEGACY_2ND"
    proj2 = _build_3d_rsa_project()
    assert generate_load_combinations(proj2, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_response_spectrum(
        proj2, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=True,
    ).ok
    # Simulate pre-correction result with no story_flexibility stored
    for k in ("RSX_design", orig_id):
        proj2.analysis_results[k] = proj2.analysis_results[k].model_copy(update={"story_flexibility": None})
    orig_comb = next(c for c in proj2.model.load_combinations if c.id == orig_id)
    proj2.model.load_combinations.append(
        LoadCombination(id=dup_id, factors=list(orig_comb.factors), kind="strength", method="LRFD")
    )
    refused = run_design(proj2, design_case_id="D_LEGACY", combination_ids=[dup_id])
    assert not refused.ok
    assert refused.error.error_type == "invalid_input"
    assert "story_flexibility" in refused.error.message


# ---------------------------------------------------------------------------
# B3: Directional RSA sources, active-case independence, torsion, unavailable
# ---------------------------------------------------------------------------
def test_b3_selected_rsa_combo_independent_of_active_case_and_preserves_footings():
    orig_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    dup_id = "DUP_RSA_ACTIVE_INDEP"
    expected_my_col = -27.96854097713214

    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok
    orig_comb = next(c for c in proj.model.load_combinations if c.id == orig_id)
    proj.model.load_combinations.append(
        LoadCombination(id=dup_id, factors=list(orig_comb.factors), kind="strength", method="LRFD")
    )
    assert run_analysis(proj, analysis_case_id="Static_1").ok

    # First check direct reference force of original RSA combination
    ref_my = proj.analysis_results[orig_id].element_results["C_1_1_1"].forces[0].My
    assert ref_my == pytest.approx(expected_my_col, rel=1e-9)

    designs = {}
    for ref_case in ("Static_1", "RSX_design", "RSX", None):
        label = f"D_{ref_case or 'NONE'}"
        dres = run_design(
            proj,
            design_case_id=label,
            analysis_case_id=ref_case,
            combination_ids=[dup_id],
        )
        assert dres.ok, (ref_case, dres.error)
        designs[ref_case] = proj.design_results[label]

    ref_dr = designs["RSX_design"]
    assert ref_dr.foundations is not None and ref_dr.foundations.status == "checked"
    assert "RSX_EX" in ref_dr.foundations.service_source_keys
    assert "RSX_EY" in ref_dr.foundations.service_source_keys
    assert ref_dr.element_results["C_1_1_1"].flexure is not None
    # Verify design matches original stored combination DCR and element demands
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
        assert "RSX" not in dr.source_analysis_stamps, ref_case  # paired summary must never be used as X source
        for eid, er_ref in ref_dr.element_results.items():
            er = dr.element_results[eid]
            assert (er.flexure.dcr if er.flexure else None) == pytest.approx(
                er_ref.flexure.dcr if er_ref.flexure else None, rel=1e-9
            ), (ref_case, eid, "flexure")
            assert (er.shear.dcr if er.shear else None) == pytest.approx(
                er_ref.shear.dcr if er_ref.shear else None, rel=1e-9
            ), (ref_case, eid, "shear")


def test_b3_mixed_static_rsa_and_error_guards():
    # 1. Mixed static + RSA succeeds with matching stiffness basis
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok
    r_mix = run_design(
        proj,
        design_case_id="D_MIX",
        combination_ids=["COMB_1.4D", "COMB_1.32D+1.0L+1.0RSX+0.3RSY"],
    )
    assert r_mix.ok, r_mix.error

    # 2. Missing/stale directional result refused
    p_stale = copy.deepcopy(proj)
    del p_stale.analysis_results["RSX_EY"]
    del p_stale.analysis_results["RSY"]
    dead_id = next(lc.id for lc in p_stale.model.load_cases if lc.load_type == "dead")
    p_stale.model.load_combinations.append(
        LoadCombination(
            id="NEED_RSY",
            factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.2), LoadCaseFactor(load_case_id="RSY", factor=1.0)],
            kind="strength",
            method="LRFD",
        )
    )
    r_miss = run_design(p_stale, design_case_id="D_MISS", combination_ids=["NEED_RSY"])
    assert not r_miss.ok and r_miss.error.error_type == "invalid_input"

    # 3. Ambiguous conflicting directional RSA sources refused
    p_amb2 = copy.deepcopy(proj)
    bad_alias = p_amb2.analysis_results["RSX_EX"].model_copy(update={"stiffness_basis": "gross"})
    p_amb2.analysis_results["RSX_EX_GROSS"] = bad_alias
    p_amb2.model.load_combinations.append(
        LoadCombination(
            id="NEW_X",
            factors=[LoadCaseFactor(load_case_id=dead_id, factor=1.2), LoadCaseFactor(load_case_id="RSX", factor=1.0)],
            kind="strength",
            method="LRFD",
        )
    )
    r_amb = run_design(p_amb2, design_case_id="D_AMB", combination_ids=["NEW_X"])
    assert not r_amb.ok and r_amb.error.error_type == "invalid_input"
    assert "Ambiguous" in r_amb.error.message


def test_b3_accidental_torsion_explicit_rsa_combos_preserve_centered_plus_torsion():
    target_id = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
    proj_int = _build_3d_rsa_project(with_diaphragm=True)
    assert run_response_spectrum(proj_int, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok

    proj_exp = _build_3d_rsa_project(with_diaphragm=True)
    assert generate_load_combinations(proj_exp, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_response_spectrum(proj_exp, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok

    # Independent D16 Item 6 check: each branch adds ONE eccentric direction (±1.0*|TORS_X| or ±0.3*|TORS_Y|),
    # never both simultaneously; centered X and Y have negligible torsion on the symmetric rigid diaphragm.
    tors_x = abs(proj_exp.analysis_results["RSX_EX_TORS"].element_results["C_1_1_1"].forces[0].T)
    tors_y = abs(proj_exp.analysis_results["RSX_EY_TORS"].element_results["C_1_1_1"].forces[0].T)
    assert tors_x > 1e-3 and tors_y > 1e-3
    comb_t = proj_exp.analysis_results[target_id].element_results["C_1_1_1"].forces[0].T
    assert abs(comb_t) == pytest.approx(max(1.0 * tors_x, 0.3 * tors_y), rel=1e-6)
    assert target_id in proj_exp.analysis_results
    # Explicit RSA envelope with torsion expands to 82 branches (vs 26 without torsion)
    assert len(proj_exp.analysis_results["RSX_design"].combination_factors) == 82

    _assert_same_station_forces(
        proj_exp.analysis_results["RSX_design"],
        proj_int.analysis_results["RSX_design"],
        tol=1e-9,
    )
    _assert_same_reactions(
        proj_exp.analysis_results["RSX_design"],
        proj_int.analysis_results["RSX_design"],
        tol=1e-9,
    )

    # Zero-solve duplicate preserves centered+torsion branch envelope identically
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
        proj, sds=0.6, sd1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0
    ).ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(proj, "RSX", "x", "design", modal_case_id="MODAL", spectrum_scale=1.0).ok
    assert define_response_spectrum_analysis(proj, "RSY", "y", "design", modal_case_id="MODAL", spectrum_scale=1.0).ok
    # Only an orthogonal RSX+0.3RSY combo exists (no RSX-only combo)
    dead_id = next(lc.id for lc in proj.model.load_cases if lc.load_type == "dead")
    proj.model.load_combinations = [
        LoadCombination(
            id="ORTH_ONLY",
            factors=[
                LoadCaseFactor(load_case_id=dead_id, factor=1.32),
                LoadCaseFactor(load_case_id="RSX", factor=1.0),
                LoadCaseFactor(load_case_id="RSY", factor=0.3),
            ],
            kind="strength",
            method="LRFD",
        )
    ]
    r_bad = run_response_spectrum(proj, analysis_case_id="RSX", envelope_to_design=True)
    assert not r_bad.ok
    assert "RSY" in r_bad.error.message


# ---------------------------------------------------------------------------
# B4: Reset semantics clarity
# ---------------------------------------------------------------------------
def test_b4_reset_semantics_mode_and_scope_distinction():
    proj = _build_3d_rsa_project()
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert len(proj.model.load_combinations) == 26
    assert run_analysis(proj, analysis_case_id="Static_1").ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY", envelope_to_design=True).ok

    r_rst = select_design_combinations(proj, combination_ids=None)
    assert r_rst.ok
    assert r_rst.data["mode"] == "analysis_case_default"

    d_stat = run_design(proj, design_case_id="D_STAT", analysis_case_id="Static_1")
    d_rsa = run_design(proj, design_case_id="D_RSA", analysis_case_id="RSX_design")
    assert d_stat.ok and d_rsa.ok
    assert len(proj.design_results["D_STAT"].design_combination_ids) == 2
    assert len(proj.design_results["D_RSA"].design_combination_ids) == 26

    # Explicit per-call override supersedes Project.design_combinations
    assert select_design_combinations(proj, combination_ids=["COMB_1.4D"]).ok
    d_ov = run_design(
        proj,
        design_case_id="D_OV",
        analysis_case_id="RSX_design",
        combination_ids=["COMB_1.2D+1.6L"],
    )
    assert d_ov.ok and proj.design_results["D_OV"].design_combination_ids == ["COMB_1.2D+1.6L"]
