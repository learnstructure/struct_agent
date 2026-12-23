"""Permanent regression tests for C29 findings B5–B9 (updated for C32 case-only storage)."""

from __future__ import annotations

import copy
import pytest

from struct_core import CombinationFactor, LoadCombination
from struct_agent import (
    apply_aci_stiffness_modifiers,
    evaluate_combination,
    generate_load_combinations,
    run_analysis,
    run_design,
    select_design_combinations,
)
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.model_state import STALE_REASONS, is_current, stale_reasons

import test_c29_corrections as fixture

XY = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
X = "COMB_1.32D+1.0L+1.0RSX"
Y = "COMB_1.32D+1.0L+1.0RSY"
STATIC_D = "COMB_1.4D"


def _project(*, diaphragm: bool, second_order: bool):
    proj = fixture._build_3d_rsa_project(with_diaphragm=diaphragm)
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    if second_order:
        proj.design_preferences.second_order_method = "aci_moment_magnification"
    return proj


def _design(proj, name, ids):
    assert select_design_combinations(proj, combination_ids=ids).ok
    res = run_design(proj, design_case_id=name)
    assert res.ok, res.error
    return proj.design_results[name]


def _max_abs_mz(res) -> float:
    return max(abs(st.M3) for er in res.element_results.values() for st in er.forces)


def _eval(proj, cid):
    comb = next(c for c in proj.model.load_combinations if c.id == cid)
    res, needs = evaluate_combination(proj, comb)
    assert not needs, needs
    return res


# ---------------------------------------------------------------------------
# B5: Torsion branch identity, factors, collision safety, and visible IDs
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("second_order", [False, True])
def test_b5_select_all_and_direct_rsa_envelope_keep_branch_factors_and_visible_ids(second_order):
    proj = _project(diaphragm=True, second_order=second_order)
    visible_ids = [c.id for c in proj.model.load_combinations if c.combination_type == "linear_add"]
    assert len(visible_ids) == 26
    assert "ENV_STRENGTH" in [c.id for c in proj.model.load_combinations]
    env = _eval(proj, "ENV_STRENGTH")
    assert len(env.combination_factors) == 82
    assert set(env.source_combination_factors) == set(visible_ids)

    ref = _design(proj, "D_DEFAULT", None)
    assert set(ref.design_combination_ids) == set(visible_ids)
    assert ref.foundations is not None and ref.foundations.status == "checked"

    sel = _design(proj, "D_ALL", visible_ids)
    assert sel.design_combination_ids == visible_ids
    assert sel.foundations is not None and sel.foundations.status == "checked"
    assert sel.foundations.governing_footing_dcr == pytest.approx(ref.foundations.governing_footing_dcr, rel=1e-9)
    assert sel.governing_dcr == pytest.approx(ref.governing_dcr, rel=1e-9)

    rt = fixture._round_trip_json(proj)
    assert rt.design_results["D_ALL"].design_combination_ids == visible_ids
    env_rt = _eval(rt, "ENV_STRENGTH")
    assert len(env_rt.combination_factors) == 82
    assert set(env_rt.source_combination_factors) == set(visible_ids)


@pytest.mark.parametrize("other", [X, STATIC_D])
def test_b5_two_stored_combinations_with_torsion_check_footings_and_concurrent_pairs(other):
    proj = _project(diaphragm=True, second_order=True)
    dr = _design(proj, "D_PAIR", [XY, other])
    assert dr.design_combination_ids == [XY, other]
    assert dr.foundations is not None and dr.foundations.status == "checked"
    assert dr.element_results["C_1_1_1"].flexure is not None
    ev_xy = _eval(proj, XY)
    assert set(ev_xy.source_combination_factors) == {XY}
    assert len(ev_xy.combination_factors) == 4
    for nr in ev_xy.node_results.values():
        assert set(nr.combination_reactions) <= set(ev_xy.combination_factors)


def test_b5_branch_id_collision_with_existing_model_combination_is_avoided():
    proj = fixture._build_3d_rsa_project(with_diaphragm=True)
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    dead_id = next(lc.id for lc in proj.model.load_patterns if lc.load_type == "dead")
    collider_id = f"{XY}__t0"
    proj.model.load_combinations.append(
        LoadCombination(
            id=collider_id,
            factors=[CombinationFactor(case_id=dead_id, factor=1.35)],
            kind="strength",
            method="LRFD",
        )
    )
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    proj.design_preferences.second_order_method = "aci_moment_magnification"
    assert collider_id not in _eval(proj, XY).combination_factors
    dr = _design(proj, "D_COLLIDE", [XY, collider_id])
    assert dr.design_combination_ids == [XY, collider_id]
    assert dr.foundations is not None and dr.foundations.status == "checked"


# ---------------------------------------------------------------------------
# B6: Second-order evaluation with accidental torsion (zero FEM solves)
# ---------------------------------------------------------------------------
def test_b6_duplicate_and_mixed_torsion_second_order_reconstruction_zero_solves(monkeypatch):
    expected_mz = 48.185286608133225  # recomputed as in test_c29_corrections
    proj = _project(diaphragm=True, second_order=True)
    assert _max_abs_mz(_eval(proj, XY)) == pytest.approx(expected_mz, rel=1e-9)

    orig_xy = _design(proj, "D_ORIG_XY", [XY])
    orig_mix = _design(proj, "D_ORIG_MIX", [XY, STATIC_D])
    orig_y = _design(proj, "D_ORIG_Y", [Y])

    xy_comb = next(c for c in proj.model.load_combinations if c.id == XY)
    y_comb = next(c for c in proj.model.load_combinations if c.id == Y)
    proj.model.load_combinations.append(xy_comb.model_copy(deep=True, update={"id": "DUP_XY"}))
    proj.model.load_combinations.append(y_comb.model_copy(deep=True, update={"id": "DUP_Y"}))
    proj = fixture._round_trip_json(proj)

    import fem3d
    real_solve = fem3d.Structure.solve

    def _forbid_solve(self, *args, **kwargs):
        raise AssertionError("Zero extra FEM solves allowed for torsion second-order evaluation")

    monkeypatch.setattr(fem3d.Structure, "solve", _forbid_solve)
    try:
        dup_xy = _design(proj, "D_DUP_XY", ["DUP_XY"])
        dup_mix = _design(proj, "D_DUP_MIX", ["DUP_XY", STATIC_D])
        dup_y = _design(proj, "D_DUP_Y", ["DUP_Y"])
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", real_solve)

    for dup_dr, orig_dr in ((dup_xy, orig_xy), (dup_mix, orig_mix), (dup_y, orig_y)):
        assert dup_dr.governing_dcr == pytest.approx(orig_dr.governing_dcr, rel=1e-9)
        assert dup_dr.foundations.status == "checked"
        assert dup_dr.foundations.governing_footing_dcr == pytest.approx(
            orig_dr.foundations.governing_footing_dcr, rel=1e-9
        )
        assert dup_dr.element_results["C_1_1_1"].flexure.mu == pytest.approx(
            orig_dr.element_results["C_1_1_1"].flexure.mu, rel=1e-9
        )
        assert dup_dr.element_results["C_1_1_1"].flexure.dcr == pytest.approx(
            orig_dr.element_results["C_1_1_1"].flexure.dcr, rel=1e-9
        )


# ---------------------------------------------------------------------------
# B7: Complete paired C20 footing service set
# ---------------------------------------------------------------------------
def test_b7_selected_strength_subset_preserves_complete_paired_service_set():
    proj = _project(diaphragm=False, second_order=True)
    expected_svc = {"Dead", "Superimposed Dead", "Live", "RSX", "RSY"}

    for selected_ids in ([X], [Y], [XY], [X, STATIC_D]):
        assert run_design(proj, design_case_id="D_DIRECT", combination_ids=[X]).ok
        direct = proj.design_results["D_DIRECT"]
        selected = _design(proj, "D_SELECTED", selected_ids)
        assert set(selected.foundations.service_source_keys) == expected_svc, selected_ids
        assert selected.foundations.status == "checked", selected_ids
        for sk in expected_svc:
            assert sk in selected.source_analysis_stamps, (selected_ids, sk)
        if selected_ids == [X]:
            assert direct.design_combination_ids == selected.design_combination_ids == [X]
            assert selected.foundations.governing_footing_dcr == pytest.approx(
                direct.foundations.governing_footing_dcr, rel=1e-9
            )
        rt = fixture._round_trip_json(proj)
        assert set(rt.design_results["D_SELECTED"].foundations.service_source_keys) == expected_svc


def test_b7_missing_or_stale_paired_service_direction_withholds_footings():
    # First-order: [X] evaluates without RSY, but footings must skip because paired RSY is missing/stale
    proj1 = _project(diaphragm=False, second_order=False)
    p_miss1 = copy.deepcopy(proj1)
    del p_miss1.analysis_results["RSY"]
    dr_miss = _design(p_miss1, "D_MISS", [X])
    assert dr_miss.foundations.status == "skipped"
    assert "RSY" in dr_miss.foundations.missing_source_keys

    p_stale1 = copy.deepcopy(proj1)
    p_stale1.analysis_results["RSY"] = p_stale1.analysis_results["RSY"].model_copy(
        update={"case_fingerprint": p_stale1.analysis_results["RSY"].case_fingerprint + ";stale=1"}
    )
    dr_stale = _design(p_stale1, "D_STALE", [X])
    assert dr_stale.foundations.status == "skipped"
    assert "RSY" in dr_stale.foundations.missing_source_keys

    # Second-order: sway scope requires RSY too, so run_design refuses via RequiredAnalysis
    proj2 = _project(diaphragm=False, second_order=True)
    del proj2.analysis_results["RSY"]
    assert select_design_combinations(proj2, combination_ids=[X]).ok
    refused = run_design(proj2, design_case_id="D_MISS_2ND")
    assert not refused.ok and "RSY" in refused.error.message


# ---------------------------------------------------------------------------
# B8: Evaluated second-order engineering checks
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("single", [X, Y])
def test_single_direction_reconstruction_uses_paired_sway_basis(single):
    from struct_agent.tools.design_selection import resolve_selected_combinations

    proj = _project(diaphragm=True, second_order=True)
    governing = next(c for c in proj.model.load_combinations if c.id == XY)
    for f in governing.factors:
        if f.case_id in ("Dead", "Superimposed Dead"):
            f.factor = 1.6
    result, ids, _, _, error = resolve_selected_combinations(proj, [single])
    assert error is None and ids == [single]
    sway = [c.demand for c in result.code_checks if c.clause == "ACI 318-25 §6.6.4.6.2"]
    assert sway == pytest.approx([1.0047400903560044] * 2, rel=1e-9)


def test_b8_reconstructed_second_order_checks_match_hand_calc_and_fresh_run():
    expected_pu = 4.0 * (1.6 * (29.556988119320252 + 36.0) + 28.08)
    expected_q = expected_pu * 3.104441038492617e-5 / 3.5
    expected_delta_s = 1.0 / (1.0 - expected_q)
    expected_mz = 57.4997685665801  # recomputed as in test_c29_corrections

    proj = _project(diaphragm=False, second_order=True)
    comb = next(c for c in proj.model.load_combinations if c.id == XY)
    for f in comb.factors:
        if f.case_id in ("Dead", "Superimposed Dead"):
            f.factor = 1.6
        elif f.case_id == "RSX":
            f.factor = 2.0

    recon = _design(proj, "D_RECON", [XY])
    sway_checks = [c for c in recon.system_checks if c.clause == "ACI 318-25 §6.6.4.6.2"]
    assert len(sway_checks) == 2
    assert [c.demand for c in sway_checks] == pytest.approx([expected_delta_s, expected_delta_s], rel=1e-9)

    from struct_agent.tools.design_selection import resolve_selected_combinations
    recon_env, _, _, _, rerr = resolve_selected_combinations(proj, [XY])
    assert rerr is None
    assert _max_abs_mz(recon_env) == pytest.approx(expected_mz, rel=1e-9)

    fresh_proj = copy.deepcopy(proj)
    assert run_response_spectrum(fresh_proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert _max_abs_mz(_eval(fresh_proj, XY)) == pytest.approx(expected_mz, rel=1e-9)
    fresh = _design(fresh_proj, "D_FRESH", [XY])

    target_clauses = (
        "ACI 318-25 §6.6.4.6.2",
        "ACI 318-25 §6.6.4.5.2",
        "ACI 318-25 §6.2.5.3",
        "ASCE 7-22 §12.12.1",
        "ASCE 7-22 §12.8.7",
    )
    for clause in target_clauses:
        rc = [c for c in recon.system_checks if c.clause == clause]
        fc = [c for c in fresh.system_checks if c.clause == clause]
        assert len(rc) == len(fc) > 0, clause
        for a, b in zip(rc, fc):
            assert a.demand == pytest.approx(b.demand, rel=1e-9), (clause, a, b)
            assert a.capacity == pytest.approx(b.capacity, rel=1e-9), (clause, a, b)
            assert a.dcr == pytest.approx(b.dcr, rel=1e-9), (clause, a, b)
            assert a.passed == b.passed, (clause, a, b)


# ---------------------------------------------------------------------------
# B9: Currency across method switch, stiffness, deletion, JSON
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("second_order", [False, True])
def test_b9_reconstructed_design_and_detailing_stale_on_order_stiffness_or_removed_env(second_order):
    proj = _project(diaphragm=False, second_order=second_order)
    comb = next(c for c in proj.model.load_combinations if c.id == XY)
    next(f for f in comb.factors if f.case_id == "RSX").factor = 2.0

    # Raw case results stay current after factor edit
    assert is_current(proj, proj.analysis_results["RSX"])
    assert is_current(proj, proj.analysis_results["Dead"])

    _design(proj, "D_EDITED", [XY])
    assert set(proj.design_results["D_EDITED"].source_analysis_stamps) >= {"RSX", "RSY", "Dead"}

    proj = fixture._round_trip_json(proj)
    assert is_current(proj, proj.design_results["D_EDITED"])
    assert is_current(proj, proj.detailing_results["D_EDITED"])

    # 1. Unchanged rerun keeps design & detailing current
    p_same = copy.deepcopy(proj)
    assert run_response_spectrum(p_same, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert is_current(p_same, p_same.design_results["D_EDITED"])
    assert is_current(p_same, p_same.detailing_results["D_EDITED"])

    # 2. Switching second_order_method stales BOTH design and detailing while keeping analyses current
    p_flip = copy.deepcopy(proj)
    p_flip.design_preferences.second_order_method = None if second_order else "aci_moment_magnification"
    assert all(is_current(p_flip, r) for r in p_flip.analysis_results.values())
    assert not is_current(p_flip, p_flip.design_results["D_EDITED"])
    assert not is_current(p_flip, p_flip.detailing_results["D_EDITED"])

    # 3. Stiffness change stales both design and detailing
    p_stiff = copy.deepcopy(proj)
    assert apply_aci_stiffness_modifiers(p_stiff, mode="gross").ok
    assert not is_current(p_stiff, p_stiff.design_results["D_EDITED"])
    assert not is_current(p_stiff, p_stiff.detailing_results["D_EDITED"])

    # 4. Deleted source case stales both with source_analysis_removed
    p_del = copy.deepcopy(proj)
    del p_del.analysis_results["RSX"]
    assert "source_analysis_removed" in stale_reasons(p_del, p_del.design_results["D_EDITED"])
    assert "source_analysis_removed" in stale_reasons(p_del, p_del.detailing_results["D_EDITED"])
    assert "source_analysis_removed" in STALE_REASONS
