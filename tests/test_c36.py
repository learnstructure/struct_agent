"""C36: beam reinforcement per location and face in the agent tools, and both signs of a spectral beam moment."""

import pytest

from struct_agent import (
    apply_gravity_loads, create_frame_model, evaluate_combination, generate_load_combinations,
    inspect_design_results, inspect_detailing_results, run_analysis, run_design,
)
from struct_agent.mcp_server.output import encode_tool_result
from struct_core import classify_frame_members
from test_c31 import _frame


@pytest.fixture(scope="module")
def designed():
    project = create_frame_model(fc=30000.0, num_bays=2, bay_width=7.0, num_stories=1, story_height=3.5,
                                 dimension="2d").data["project"]
    assert apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert generate_load_combinations(project, standard="ACI318_LRFD").ok
    assert run_analysis(project).ok
    result = run_design(project, design_case_id="D")
    assert result.ok, result.error
    return project


def _beams(project):
    return [e for e, r in project.design_results["D"].element_results.items() if r.member_type == "beam"]


def test_inspect_design_results_lists_top_and_bottom_steel_by_location(designed):
    data = inspect_design_results(designed, "D").data
    columns = data["flexure_columns"]
    for eid in _beams(designed):
        rows = [dict(zip(columns, row, strict=True)) for row in data["elements"][str(eid)]["flexure"]]
        assert {(r["location"], r["face"]) for r in rows} == {
            (location, face) for location in ("start", "span", "end") for face in ("top", "bottom")}
        assert all(r["provided_steel_area"] >= r["required_steel_area"] > 0.0 for r in rows)
        stored = {(e.location, e.face): e for e in designed.design_results["D"].element_results[eid].beam_flexure}
        for r in rows:
            assert r["mu"] == pytest.approx(stored[r["location"], r["face"]].mu, abs=0.05)
        # Gravity on a continuous beam: tension at the top of the interior joint, at the bottom of the span
        by = {(r["location"], r["face"]): r["mu"] for r in rows}
        assert max(by["start", "top"], by["end", "top"]) > by["span", "bottom"] > 0.0
    assert all("flexure" not in e for e in data["elements"].values() if e["member_type"] != "beam")


def test_provisions_that_were_not_checked_reach_the_agent(designed):
    result = inspect_design_results(designed, "D")
    items = " ".join(n["item"] + n["reason"] for n in result.data["not_checked"])
    assert "evelopment" in items and "plice" in items
    encoded, _ = encode_tool_result(result, [])
    assert encoded["data"]["not_checked"] == result.data["not_checked"]


def test_inspect_detailing_results_lists_the_beam_bars_with_their_positions(designed):
    data = inspect_detailing_results(designed, "D").data
    for eid in _beams(designed):
        bars = data["elements"][str(eid)]["beam_bars"]
        for face in ("top", "bottom"):
            assert sum(b["quantity"] for b in bars
                       if b["face"] == face and b["start"] <= 0.0 and b["end"] >= 6.99) >= 2
        scheduled = {item["mark"] for item in data["elements"][str(eid)]["items"]}
        assert scheduled & {b["mark"] for b in bars}


@pytest.mark.parametrize("second", [False, True])
def test_a_spectral_combination_gives_both_signs_of_the_beam_moment(second):
    """Over the +- torsion branches of a combination, the mean of the two spectral branches is the static sum."""
    project = _frame(3, second)
    roles = classify_frame_members(project.model)
    spectra = {str(c.id) for c in project.model.analysis_cases if c.type == "response_spectrum"}
    combo = next(c for c in project.model.load_combinations if c.combination_type == "linear_add"
                 and any(f.case_id in spectra for f in c.factors) and any(f.case_id not in spectra for f in c.factors))
    result, needs = evaluate_combination(project, combo)
    assert not needs
    static = [(project.analysis_results[f.case_id], f.factor) for f in combo.factors if f.case_id not in spectra]
    spectral = 0.0
    for eid, role in roles.items():
        er = result.element_results[eid]
        if role != "beam":
            assert not second or not er.reversed_spectral_forces  # member magnification applies to one branch only
            continue
        assert er.reversed_spectral_forces.keys() == er.combination_forces.keys()
        for i, station in enumerate(er.forces):
            pairs = [(er.combination_forces[k][i].M3, er.reversed_spectral_forces[k][i].M3)
                     for k in er.combination_forces]
            gravity = sum(factor * r.element_results[eid].forces[i].M3 for r, factor in static)
            assert sum(a + b for a, b in pairs) / (2 * len(pairs)) == pytest.approx(gravity, rel=1e-9, abs=1e-9)
            spectral = max(spectral, *(abs(a - b) / 2.0 for a, b in pairs))
    assert spectral > 1.0  # kN m
