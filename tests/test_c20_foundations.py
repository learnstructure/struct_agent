"""C20. Check service sources independently of the last seismic record and storage names."""
import pytest

from struct_agent import run_analysis, run_design
from struct_agent.tools.dynamics import run_response_spectrum
from struct_core import Project
from struct_agent.tools.design_selection import describe_design_combinations
from test_rsa_summary_m3 import _elf_pair
from rsa_helpers import user_function

GRAVITY = {"Dead", "Superimposed Dead", "Live"}
ELF = {"EQ_X", "EQ_Y", "EQ_X_ECC_POSY", "EQ_X_ECC_NEGY", "EQ_Y_ECC_POSX", "EQ_Y_ECC_NEGX"}


@pytest.fixture(scope="module")
def both():
    p = _elf_pair()
    assert run_analysis(p).ok
    assert run_response_spectrum(p, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY").ok
    return p


def _check(p, selected, tmp_path):
    result = run_design(p, design_case_id="D", combination_ids=selected)
    assert result.ok, result.error
    data = result.data["foundations"]
    design = p.design_results["D"]
    if data["designed"]:
        assert data["n_footings"] == 6 and data["governing_footing"]
    elif p.model.supports:
        assert data["not_checked"] and data["reason"] in design.notes
    path = tmp_path / "design.json"
    p.save_json(path)
    for project in (p, Project.load_json(path)):
        design = project.design_results["D"]
        summary = design.foundations
        assert summary.model_dump() == {k: data[k] for k in summary.model_dump()}
        assert set(design.source_analysis_stamps) >= set(summary.service_source_keys)
        if summary.status == "skipped":
            assert summary.reason in design.notes and data["not_checked"] and not data["designed"]
            assert not any(r.member_type == "footing" for r in design.element_results.values())
        if summary.status == "checked":
            assert data["designed"] and summary.n_footings == 6 and summary.governing_footing
    return summary


def _ids(project, rsa_ids):
    return [o.combination_id for o in describe_design_combinations(project).options
            if o.eligible and set(o.rsa_case_ids) == rsa_ids]


@pytest.mark.parametrize("stale", [True, False])
@pytest.mark.parametrize("directions,key,tool", [(set(), "EQ_X", "run_analysis"),
                                                ({"RSX"}, "RSY", "run_response_spectrum")])
def test_incomplete_set(both, tmp_path, stale, directions, key, tool):
    p = both.model_copy(deep=True)
    if stale:
        p.analysis_results[key].model_fingerprint = "outdated"
    else:
        del p.analysis_results[key]
    if key == "EQ_X":
        # A missing or stale ELF case blocks the combinations that contain it; design one of dead loads. A gravity
        # case cannot be missing: the beam deflections of every design need it (C37)
        sel = [c.id for c in p.model.load_combinations
               if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"
               and all(f.case_id in ("Dead", "Superimposed Dead") for f in c.factors)]
    else:
        sel = _ids(p, directions)
    s = _check(p, sel, tmp_path)
    assert s.status == "skipped" and s.missing_source_keys == [key]
    assert key in s.reason and tool in s.reason and not s.service_source_keys


def test_static_after_pair(both, tmp_path):
    p = both.model_copy(deep=True)
    combo = next(c.id for c in p.model.load_combinations if c.combination_type == "linear_add")
    for case in (_ids(p, set()), [combo]):
        assert _check(p, case, tmp_path).service_source_keys == sorted(GRAVITY | ELF)


def test_pair_after_static_rerun(tmp_path):
    p = _elf_pair()
    assert run_response_spectrum(p, mass_source="MS_ASCE7", analysis_case_id="RSX", paired_case_id="RSY").ok
    assert run_analysis(p).ok
    for directions in ({"RSX"}, {"RSX", "RSY"}):
        s = _check(p, _ids(p, directions), tmp_path)
        assert s.service_source_keys == sorted(GRAVITY | {"RSX", "RSY"})


def test_independent_pairs(tmp_path):
    from struct_agent import define_response_spectrum_analysis
    from struct_core import LoadCombination, CombinationFactor
    from test_rsa_summary_m3 import _frame_3d

    p = _frame_3d()
    for x, y, scale in [("RS1", "RS2", 1.), ("RS3", "RS4", 2.)]:
        for cid, direction, partner in [(x, "x", None), (y, "y", x)]:
            res = define_response_spectrum_analysis(
                p, cid, direction, user_function(p, [[0., .4], [1., .4], [4., .1]]), modal_case_id="MODAL", paired_case_id=partner, spectrum_scale=scale)
            assert res.ok, res.error
        p.model.load_combinations.append(LoadCombination(
            id=x + "_strength", kind="strength", method="LRFD",
            factors=[CombinationFactor(case_id=cid, factor=factor)
                     for cid, factor in [("Dead", 1.2), ("Superimposed Dead", 1.2), (x, 1.), (y, .3)]]))
    assert run_analysis(p).ok
    for x, y in [("RS1", "RS2"), ("RS3", "RS4")]:
        res = run_response_spectrum(p, mass_source="MS_ASCE7", analysis_case_id=x, paired_case_id=y)
        assert res.ok, res.error
    s = _check(p, ["RS1_strength"], tmp_path)
    assert s.service_source_keys == sorted(GRAVITY | {"RS1", "RS2"})


def test_no_supports(both, tmp_path):
    p = both.model_copy(deep=True)
    p.model.supports = []
    for result in p.analysis_results.values():
        result.model_fingerprint = None
    assert _check(p, _ids(p, set()), tmp_path).status == "not_applicable"


def test_rsa_requires_static_weather_and_roof_patterns():
    from tests.test_run_inputs import frame, USER_SPECTRUM, spectrum
    from struct_agent.tools.loads import define_mass_source

    p = frame()
    live = next(c for c in p.model.load_patterns if c.load_type == "live")
    for cid, kind in [("Wind", "wind"), ("Snow", "snow"), ("Roof", "roof_live")]:
        p.model.load_patterns.append(live.model_copy(deep=True, update={
            "id": cid, "load_type": kind, "direction": "x" if kind == "wind" else None}))
    assert define_mass_source(p, factors={"Dead": 1.0}).ok
    from struct_agent import generate_load_combinations
    assert generate_load_combinations(p).ok
    assert run_analysis(p).ok
    spectrum(p, USER_SPECTRUM, mass_source="Default")
    del p.analysis_results["Wind"]
    result = run_design(p, design_case_id="D", combination_ids=["COMB_1.4D"])
    assert result.ok, result.error
    assert not result.data["foundations"]["designed"]
    summary = p.design_results["D"].foundations
    assert summary.missing_source_keys == ["Wind"]
    assert "run_analysis" in summary.reason
    assert run_analysis(p).ok
    assert run_design(p, design_case_id="D", combination_ids=["COMB_1.4D"]).ok
    assert {"Roof", "Snow", "Wind"} <= set(p.design_results["D"].foundations.service_source_keys)
