"""C30/C32 full strength design and selection tests."""

from unittest.mock import patch

import fem3d
import pytest
import test_c29_corrections as frame
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.design_selection import check_selected_design


def _frame(diaphragm, second, visible):
    p = frame._build_3d_rsa_project(with_diaphragm=diaphragm)
    assert frame.generate_load_combinations(p, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    if not visible:
        p.model.load_combinations = [c for c in p.model.load_combinations
                                     if all(f.case_id not in {"RSX", "RSY"} for f in c.factors)
                                     and c.combination_type == "linear_add"]
    assert frame.run_analysis(p).ok
    if second:
        p.design_preferences.second_order_method = "aci_moment_magnification"
    return p


@pytest.mark.parametrize("diaphragm", [True, False])
@pytest.mark.parametrize("second", [True, False])
def test_full_strength_design(diaphragm, second):
    p = _frame(diaphragm, second, True)
    assert frame.run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY").ok
    ids = [c.id for c in p.model.load_combinations
           if c.combination_type == "linear_add" and c.method == "LRFD" and c.kind == "strength"]
    assert len(ids) == 26
    with patch.object(fem3d.Structure, "solve", side_effect=AssertionError("extra solve")) as solve:
        result = frame.run_design(p, design_case_id="default")
        assert result.ok and result.data["selection_source"] == "all_eligible"
        # C39: 8 #6 column bars. The 4 #8 of before need a lap splice of 61.7 in, more than half the clear height
        # C40c: hoops of #4 at 4.1 in instead of 4.0 in, so the confinement ratio is 0.983 instead of 0.959
        assert result.data["governing_dcr"] == pytest.approx(0.9828983992833065, rel=1e-12)
        assert result.data["design_combination_ids"] == ids
        assert frame.run_design(p, design_case_id="explicit", combination_ids=ids).ok
        solve.assert_not_called()
    assert p.design_results["explicit"].selection_source == "selected"
    assert p.design_results["default"].model_copy(update={"selection_source": "selected"}) == p.design_results["explicit"]
    assert "Dead" in p.analysis_results


@pytest.mark.parametrize("second", [True, False])
def test_missing_then_stale(second):
    p = _frame(True, second, True)
    refusal = frame.run_design(p, design_case_id="D")
    assert not refusal.ok and "RSY" in refusal.error.message
    check = check_selected_design(p)
    assert refusal.error == check.error
    run, = check.analyses_to_run
    assert (run.kind, run.case_id, run.paired_case_id, run.status) == ("response_spectrum", "RSX", "RSY", "missing")
    assert frame.run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY").ok
    p.model.nodes[0].x += 0.01
    static_runs = [r for r in check_selected_design(p).analyses_to_run if r.kind == "static"]
    pair_runs = [r for r in check_selected_design(p).analyses_to_run if r.kind == "response_spectrum"]
    assert static_runs and all(r.status == "stale" for r in static_runs)
    assert len(pair_runs) == 1 and pair_runs[0].status == "stale"
    assert not frame.run_design(p, design_case_id="D").ok and not p.design_results


def test_no_visible_spectrum():
    p = _frame(False, False, False)
    result = frame.run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY")
    assert result.ok and "RSX_design" not in p.analysis_results
    design = frame.run_design(p, design_case_id="D")
    assert design.ok and design.data["unreferenced_rsa_case_ids"] == ["RSX", "RSY"]
    assert p.design_results["D"].unreferenced_rsa_case_ids == ["RSX", "RSY"]


def test_static_default_and_refusals():
    p = _frame(False, False, False)
    result = frame.run_design(p, design_case_id="D")
    assert result.ok and result.data["selection_source"] == "all_eligible"
    assert result.data["governing_dcr"] == pytest.approx(0.9828983992833065)
    assert len(p.design_results["D"].design_combination_ids) == 2
    assert not frame.run_design(p, design_case_id="bad", combination_ids=["unknown"]).ok
    p.model.load_combinations = []
    assert "generate_load_combinations" in frame.run_design(p, design_case_id="bad").error.message


def test_schema():
    tools = {t["function"]["name"]: t["function"] for t in get_tool_schemas()}
    assert "analysis_case_id" not in tools["run_design"]["parameters"]["properties"]
    assert "second_order" not in tools["run_analysis"]["parameters"]["properties"]
    assert "second_order" not in tools["run_response_spectrum"]["parameters"]["properties"]
    assert "set_second_order_method" in tools
