"""Compare the independent stored analysis path with case-only evaluation."""

from unittest.mock import patch

import pytest

from struct_core import LoadCaseFactor, LoadCombination
from struct_agent import (
    apply_aci_stiffness_modifiers, apply_gravity_loads, create_frame_model,
    evaluate_combination, generate_load_combinations, run_analysis,
)
from test_c29_corrections import _build_3d_rsa_project


def _frame(dimension, second):
    if dimension == 3:
        project = _build_3d_rsa_project(with_diaphragm=True)
    else:
        project = create_frame_model(fc=30000., num_bays=2, bay_width=5., num_stories=2,
                                     story_height=3.5, dimension="2d").data["project"]
        assert apply_gravity_loads(project, occupancy="office", tributary_width=5., superimposed_dead=1.5).ok
        assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    assert generate_load_combinations(project, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    run = run_analysis(project, analysis_case_id="Static", second_order=second)
    assert run.ok, run.error
    if second:
        project.second_order_method = "aci_moment_magnification"
    return project


def _compare(actual, expected):
    assert actual.element_results.keys() == expected.element_results.keys()
    assert actual.node_results.keys() == expected.node_results.keys()
    for key, er in expected.element_results.items():
        for a, b in zip(actual.element_results[key].forces, er.forces, strict=True):
            assert a.model_dump() == pytest.approx(b.model_dump(), rel=1e-12, abs=0)
    for key, nr in expected.node_results.items():
        for field in ("reaction", "displacement"):
            a, b = getattr(actual.node_results[key], field), getattr(nr, field)
            if b is None:
                assert a is None
            else:
                assert a.model_dump() == pytest.approx(b.model_dump(), rel=1e-12, abs=0)


def _envelope(*keys):
    return LoadCombination(id="E", combination_type="envelope",
                           factors=[LoadCaseFactor(load_case_id=k) for k in keys])


@pytest.mark.parametrize("dimension", [2, 3])
@pytest.mark.parametrize("second", [False, True])
def test_case_only_evaluation(dimension, second):
    p = _frame(dimension, second)
    stored = p.analysis_results
    combos = [c for c in p.model.load_combinations if c.id in stored]
    assert len(combos) >= 2
    p.analysis_results = {k: r for k, r in stored.items() if r.result_type == "case"}
    before = p.model_dump()
    with patch("fem2d.structure.Structure.solve") as two, patch("fem3d.structure.Structure.solve") as three:
        for c in combos:
            result, needs = evaluate_combination(p, c)
            assert not needs
            _compare(result, stored[c.id])
            assert result.story_flexibility == stored[c.id].story_flexibility
            assert result.moment_magnified == stored[c.id].moment_magnified
        env, needs = evaluate_combination(p, _envelope(*(c.id for c in combos)))
        assert not needs
        _compare(env, stored["envelope"])
        two.assert_not_called()
        three.assert_not_called()
    assert before == p.model_dump()


def test_missing_stale_and_circular():
    p = _frame(3, True)
    del p.analysis_results["Live"]
    p.analysis_results["Dead"].model_fingerprint = "stale"
    result, needs = evaluate_combination(p, _envelope("Live", "Dead"))
    assert result is None
    assert {(r.case_id, r.status, r.second_order) for r in needs} == {
        ("Live", "missing", True), ("Dead", "stale", True),
    }
    with pytest.raises(ValueError, match="Circular"):
        evaluate_combination(p, _envelope("E"))
    assert evaluate_combination(p, _envelope("RSX"))[1][0].case_id == "RSX"


def test_scaled_single_case_and_nested_envelope():
    p = _frame(2, False)
    inner = _envelope("Live")
    inner.factors[0].factor = -2
    p.model.load_combinations.append(inner)
    assert run_analysis(p, analysis_case_id="S", load_case_id="Live").ok
    outer = _envelope("E")
    outer.id = "Outer"
    result, needs = evaluate_combination(p, outer)
    assert not needs and result.result_type == "envelope"
    for key, er in p.analysis_results["Live"].element_results.items():
        for a, b in zip(result.element_results[key].forces, er.forces, strict=True):
            assert a.M3 == pytest.approx(-2 * b.M3, rel=1e-12, abs=0)


def test_scaled_combination_paths_preserve_concurrent_profiles():
    p = _frame(2, True)
    c = p.model.load_combinations[0]
    env = _envelope(c.id, c.id)
    env.factors[1].factor = -2
    result, needs = evaluate_combination(p, env)
    assert not needs
    for er in result.element_results.values():
        original, scaled = er.combination_forces.values()
        for a, b in zip(original, scaled, strict=True):
            assert b.M3 == pytest.approx(-2 * a.M3, rel=1e-12, abs=0)


def test_sway_uses_all_strength_combinations():
    from test_frame_stability import _elf_frame

    p = _elf_frame()
    assert apply_aci_stiffness_modifiers(p, mode="aci_cracked").ok
    assert run_analysis(p, analysis_case_id="All", second_order=True).ok
    p.second_order_method = "aci_moment_magnification"
    for c in p.model.load_combinations:
        p.design_combinations = [c.id]
        result, needs = evaluate_combination(p, c)
        assert not needs
        _compare(result, p.analysis_results[c.id])


@pytest.mark.parametrize("rigid", [False, True])
@pytest.mark.parametrize("second", [False, True])
def test_spectrum_pair(rigid, second):
    from test_c29_b5_b9 import _project

    p = _project(diaphragm=rigid, second_order=second)
    if second:
        p.second_order_method = "aci_moment_magnification"
    stored = p.analysis_results
    combos = p.model.load_combinations
    assert len(combos) == 26
    p.analysis_results = {k: r for k, r in stored.items() if k in {c.id for c in p.model.load_cases}
                          or (r.run_kind == "dynamic" and r.paired_case_id is None and k != "RSY")}
    with patch("fem2d.structure.Structure.solve") as two, patch("fem3d.structure.Structure.solve") as three:
        for c in combos:
            result, needs = evaluate_combination(p, c)
            assert not needs
            _compare(result, stored[c.id])
            assert result.combination_factors == stored[c.id].combination_factors
        env, needs = evaluate_combination(p, _envelope(*(c.id for c in combos)))
        assert not needs
        _compare(env, stored["RSX_design"])
        assert env.combination_factors == stored["RSX_design"].combination_factors
        assert env.source_combination_factors == stored["RSX_design"].source_combination_factors
        for key, er in env.element_results.items():
            assert er.combination_forces == stored["RSX_design"].element_results[key].combination_forces
        for key, nr in env.node_results.items():
            assert nr.combination_reactions == stored["RSX_design"].node_results[key].combination_reactions
        two.assert_not_called()
        three.assert_not_called()
    if not second:
        p.second_order_method = "aci_moment_magnification"
        result, needs = evaluate_combination(p, combos[-1])
        assert result is None and needs[0].second_order and needs[0].status == "missing"
        p.second_order_method = None
    p.analysis_results["RSX_EY"].model_fingerprint = "stale"
    result, needs = evaluate_combination(p, _envelope("RSY"))
    assert result is None and needs[0].status == "stale"
    assert (needs[0].case_id, needs[0].paired_case_id) == ("RSX", "RSY")
    del p.analysis_results["RSX_EX_TORS" if rigid else "RSX_EX"]
    result, needs = evaluate_combination(p, _envelope("RSX"))
    assert result is None and needs[0].status == "missing"


def test_method_currency_and_cracked_refusal():
    from struct_agent.tools.model_state import design_fingerprint, is_current

    p = _frame(2, False)
    before = design_fingerprint(p)
    p.second_order_method = "aci_moment_magnification"
    assert design_fingerprint(p) != before
    assert all(is_current(p, r) for r in p.analysis_results.values())
    assert apply_aci_stiffness_modifiers(p, mode="gross").ok
    with pytest.raises(ValueError, match="6.6.3.1.1"):
        evaluate_combination(p, p.model.load_combinations[0])
