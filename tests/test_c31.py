"""C32/C31 tests: case-only evaluation, ENV_STRENGTH, and single second_order_method switch."""

from unittest.mock import patch

import pytest

from struct_core import CombinationFactor, LoadCombination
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
    run = run_analysis(project)
    assert run.ok, run.error
    if dimension == 3:
        from struct_agent.tools.dynamics import run_response_spectrum
        assert run_response_spectrum(project, analysis_case_id="RSX", paired_case_id="RSY").ok
    if second:
        project.design_preferences.second_order_method = "aci_moment_magnification"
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
                           factors=[CombinationFactor(case_id=k) for k in keys])


@pytest.mark.parametrize("dimension", [2, 3])
@pytest.mark.parametrize("second", [False, True])
def test_case_only_evaluation(dimension, second):
    p = _frame(dimension, second)
    assert all(r.result_type in ("case", "rsa") for r in p.analysis_results.values())
    assert "envelope" not in p.analysis_results
    combos = [c for c in p.model.load_combinations if c.combination_type == "linear_add"]
    env_combo = next(c for c in p.model.load_combinations if c.id == "ENV_STRENGTH")
    assert len(combos) >= 2
    before = p.model_dump()
    with patch("fem2d.structure.Structure.solve") as two, patch("fem3d.structure.Structure.solve") as three:
        evaluated = []
        for c in combos:
            result, needs = evaluate_combination(p, c)
            assert not needs
            evaluated.append(result)
        if second:
            assert any(r.moment_magnified for r in evaluated)
        else:
            assert not any(r.moment_magnified for r in evaluated)
        env, needs = evaluate_combination(p, env_combo)
        assert not needs
        explicit_env, needs2 = evaluate_combination(p, _envelope(*(c.id for c in combos)))
        assert not needs2
        _compare(env, explicit_env)
        two.assert_not_called()
        three.assert_not_called()
    assert before == p.model_dump()


def test_missing_stale_and_circular():
    p = _frame(3, True)
    del p.analysis_results["Live"]
    p.analysis_results["Dead"].model_fingerprint = "stale"
    result, needs = evaluate_combination(p, _envelope("Live", "Dead"))
    assert result is None
    assert {(r.case_id, r.status) for r in needs} == {
        ("Live", "missing"), ("Dead", "stale"),
    }
    with pytest.raises(ValueError, match="Circular"):
        evaluate_combination(p, _envelope("E"))
    del p.analysis_results["RSX"]
    assert evaluate_combination(p, _envelope("RSX"))[1][0].case_id == "RSX"


def test_scaled_single_case_and_nested_envelope():
    p = _frame(2, False)
    inner = _envelope("Live")
    inner.factors[0].factor = -2
    p.model.load_combinations.append(inner)
    assert run_analysis(p, pattern_id="Live").ok
    outer = _envelope("E")
    outer.id = "Outer"
    result, needs = evaluate_combination(p, outer)
    assert not needs and result.result_type == "envelope"
    for key, er in p.analysis_results["Live"].element_results.items():
        for a, b in zip(result.element_results[key].forces, er.forces, strict=True):
            assert a.M3 == pytest.approx(-2 * b.M3, rel=1e-12, abs=0)


def test_scaled_combination_paths_preserve_concurrent_profiles():
    p = _frame(2, True)
    c = next(x for x in p.model.load_combinations if x.combination_type == "linear_add")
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
    assert run_analysis(p).ok
    assert all(r.result_type in ("case", "rsa") for r in p.analysis_results.values())
    p.design_preferences.second_order_method = "aci_moment_magnification"
    with patch("fem2d.structure.Structure.solve") as two:
        for c in p.model.load_combinations:
            p.design_preferences.combination_ids = [c.id]
            result, needs = evaluate_combination(p, c)
            assert not needs
            assert result is not None
        two.assert_not_called()


@pytest.mark.parametrize("rigid", [False, True])
@pytest.mark.parametrize("second", [False, True])
def test_spectrum_pair(rigid, second):
    from test_c29_b5_b9 import _project

    p = _project(diaphragm=rigid, second_order=second)
    case_ids = {c.id for c in p.model.load_patterns} | {"RSX", "RSY"}
    assert set(p.analysis_results) == case_ids
    linear_combos = [c for c in p.model.load_combinations if c.combination_type == "linear_add"]
    assert len(linear_combos) == 26
    env_combo = next(c for c in p.model.load_combinations if c.id == "ENV_STRENGTH")
    with patch("fem2d.structure.Structure.solve") as two, patch("fem3d.structure.Structure.solve") as three:
        for c in linear_combos:
            result, needs = evaluate_combination(p, c)
            assert not needs
            assert result.moment_magnified == (second and any(f.case_id in ("RSX", "RSY") for f in c.factors))
        env, needs = evaluate_combination(p, env_combo)
        assert not needs
        explicit_env, needs2 = evaluate_combination(p, _envelope(*(c.id for c in linear_combos)))
        assert not needs2
        _compare(env, explicit_env)
        assert env.combination_factors == explicit_env.combination_factors
        assert env.source_combination_factors == explicit_env.source_combination_factors
        two.assert_not_called()
        three.assert_not_called()
    if not second:
        p.design_preferences.second_order_method = "aci_moment_magnification"
        with patch("fem3d.structure.Structure.solve") as three:
            result, needs = evaluate_combination(p, linear_combos[-1])
            assert not needs and result is not None and result.moment_magnified
            three.assert_not_called()
        p.design_preferences.second_order_method = None
    p.analysis_results["RSY"].model_fingerprint = "stale"
    result, needs = evaluate_combination(p, _envelope("RSY"))
    assert result is None and needs[0].status == "stale"
    assert (needs[0].case_id, needs[0].paired_case_id) == ("RSX", "RSY")
    del p.analysis_results["RSX"]
    result, needs = evaluate_combination(p, _envelope("RSX"))
    assert result is None and needs[0].status == "missing"


def test_method_currency_and_cracked_refusal():
    from struct_agent.tools.model_state import design_fingerprint, is_current

    p = _frame(2, False)
    before = design_fingerprint(p)
    p.design_preferences.second_order_method = "aci_moment_magnification"
    assert design_fingerprint(p) != before
    assert all(is_current(p, r) for r in p.analysis_results.values())
    assert apply_aci_stiffness_modifiers(p, mode="gross").ok
    with pytest.raises(ValueError, match="6.6.3.1.1"):
        evaluate_combination(p, next(c for c in p.model.load_combinations if c.combination_type == "linear_add"))
