"""Regression tests for M8 public structured helpers in ``struct_agent.tools.design_selection``."""

from __future__ import annotations

import copy
import pytest

from struct_core import LoadCaseFactor, LoadCombination
from struct_agent import (
    apply_aci_stiffness_modifiers,
    generate_load_combinations,
    run_analysis,
    select_design_combinations,
)
from struct_agent.tools.dynamics import run_response_spectrum

import test_c29_corrections as fixture

XY = "COMB_1.32D+1.0L+1.0RSX+0.3RSY"
X = "COMB_1.32D+1.0L+1.0RSX"
STATIC_D = "COMB_1.4D"


def _paired_project(*, diaphragm: bool = False, second_order: bool = True):
    proj = fixture._build_3d_rsa_project(with_diaphragm=diaphragm)
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    assert run_analysis(proj, analysis_case_id="Static_1", second_order=second_order).ok
    assert run_response_spectrum(
        proj, analysis_case_id="RSX", paired_case_id="RSY",
        envelope_to_design=True, second_order=second_order,
    ).ok
    return proj


def test_describe_design_combinations_categories_eligibility_and_default_mode():
    from struct_agent.tools.design_selection import describe_design_combinations

    proj = _paired_project(diaphragm=True, second_order=True)
    proj.model.load_combinations.extend([
        LoadCombination(
            id="RSA_ONLY_X",
            factors=[LoadCaseFactor(load_case_id="RSX", factor=1.0)],
            kind="strength",
            method="LRFD",
        ),
        LoadCombination(
            id="ASD_CHECK",
            factors=[LoadCaseFactor(load_case_id="Dead", factor=1.0)],
            kind="strength",
            method="ASD",
        ),
        LoadCombination(
            id="SVC_CHECK",
            factors=[LoadCaseFactor(load_case_id="Dead", factor=1.0)],
            kind="service",
            method="LRFD",
        ),
    ])

    catalog = describe_design_combinations(proj)
    assert catalog.mode == "analysis_case_default"
    assert catalog.selected_ids is None
    assert catalog.unresolved == ()
    by_id = {opt.combination_id: opt for opt in catalog.options}

    assert by_id[STATIC_D].eligible and by_id[STATIC_D].category == "static"
    assert by_id["RSA_ONLY_X"].eligible and by_id["RSA_ONLY_X"].category == "rsa"
    assert by_id[XY].eligible and by_id[XY].category == "mixed"
    assert not by_id["ASD_CHECK"].eligible and "ASD" in (by_id["ASD_CHECK"].ineligible_reason or "")
    assert not by_id["SVC_CHECK"].eligible and "service" in (by_id["SVC_CHECK"].ineligible_reason or "")
    assert "ASD_CHECK" not in catalog.eligible_ids
    assert "SVC_CHECK" not in catalog.eligible_ids
    assert not any("__t" in cid for cid in catalog.eligible_ids)


def test_describe_design_combinations_reports_unresolved_without_mutating_project():
    from struct_agent.tools.design_selection import describe_design_combinations

    proj = _paired_project()
    proj.model.load_combinations.append(
        LoadCombination(
            id="ASD_1",
            factors=[LoadCaseFactor(load_case_id="Dead", factor=1.0)],
            kind="service",
            method="ASD",
        )
    )
    proj.design_combinations = ["DELETED_COMBO", "ASD_1", STATIC_D]
    before = copy.deepcopy(proj.design_combinations)

    catalog = describe_design_combinations(proj)
    assert proj.design_combinations == before
    assert catalog.mode == "selected"
    assert [(u.combination_id, u.status) for u in catalog.unresolved] == [
        ("DELETED_COMBO", "missing"),
        ("ASD_1", "ineligible"),
    ]


def test_check_selected_design_refuses_none_missing_and_incompatible_sources(monkeypatch):
    from struct_agent.tools.design_selection import check_selected_design

    proj = _paired_project(diaphragm=True, second_order=True)
    with pytest.raises(ValueError, match="None"):
        check_selected_design(proj)

    assert select_design_combinations(proj, combination_ids=[XY, STATIC_D]).ok
    import fem3d

    real_solve = fem3d.Structure.solve
    monkeypatch.setattr(fem3d.Structure, "solve", lambda *a, **k: (_ for _ in ()).throw(AssertionError("FEM solve")))
    try:
        ok_check = check_selected_design(proj)
    finally:
        monkeypatch.setattr(fem3d.Structure, "solve", real_solve)
    assert ok_check.error is None
    assert ok_check.stiffness_basis == "cracked"
    assert ok_check.combination_ids == (XY, STATIC_D)

    # Incompatible stiffness basis between stored static combo and RSA run
    p_bad_stiff = copy.deepcopy(proj)
    p_bad_stiff.analysis_results[STATIC_D] = p_bad_stiff.analysis_results[STATIC_D].model_copy(
        update={"stiffness_basis": "gross"}
    )
    bad_check = check_selected_design(p_bad_stiff)
    assert bad_check.error is not None
    assert "incompatible" in bad_check.error.message.lower()

    # Incompatible first-order vs second-order basis
    p_bad_order = copy.deepcopy(proj)
    p_bad_order.analysis_results[STATIC_D] = p_bad_order.analysis_results[STATIC_D].model_copy(
        update={"story_flexibility": None, "moment_magnified": False}
    )
    bad_order = check_selected_design(p_bad_order)
    assert bad_order.error is not None
    assert "first-order" in bad_order.error.message.lower()

    # Missing RSA source (also remove pre-solved stored combo so reconstruction must run)
    p_miss = copy.deepcopy(proj)
    del p_miss.analysis_results["RSX_EX"]
    del p_miss.analysis_results["RSX"]
    del p_miss.analysis_results[XY]
    miss_check = check_selected_design(p_miss)
    assert miss_check.error is not None
    assert "missing" in miss_check.error.message.lower()
