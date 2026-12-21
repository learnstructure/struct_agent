"""C20. Check service sources independently of the last seismic record and storage names."""
import pytest

from struct_agent import run_analysis, run_design
from struct_agent.tools.dynamics import run_response_spectrum
from struct_core import Project
from struct_agent.tools.design_selection import describe_design_combinations
from test_rsa_summary_m3 import _elf_pair

GRAVITY = {"Dead", "Superimposed Dead", "Live"}
ELF = {"EQ_X", "EQ_Y", "EQ_X_ECC_POSY", "EQ_X_ECC_NEGY", "EQ_Y_ECC_POSX", "EQ_Y_ECC_NEGX"}


@pytest.fixture(scope="module")
def both():
    p = _elf_pair()
    assert run_analysis(p, analysis_case_id="envelope").ok
    assert run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY").ok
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
        assert set(design.source_analysis_stamps) == {*design.design_combination_ids, *summary.service_source_keys}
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
@pytest.mark.parametrize("directions,key,tool", [(set(), "Live", "run_analysis"),
                                                ({"RSX"}, "RSX_Live", "run_response_spectrum"),
                                                ({"RSX"}, "RSX_EY", "run_response_spectrum")])
def test_incomplete_set(both, tmp_path, stale, directions, key, tool):
    p = both.model_copy(deep=True)
    if stale:
        p.analysis_results[key].model_fingerprint = "outdated"
    else:
        del p.analysis_results[key]
    s = _check(p, _ids(p, directions), tmp_path)
    assert s.status == "skipped" and s.missing_source_keys == [key]
    assert key in s.reason and tool in s.reason and not s.service_source_keys


def test_static_after_pair(both, tmp_path):
    p = both.model_copy(deep=True)
    combo = p.model.load_combinations[0].id
    for case in (_ids(p, set()), [combo]):
        assert _check(p, case, tmp_path).service_source_keys == sorted(GRAVITY | ELF)


def test_pair_after_static_rerun(tmp_path):
    p = _elf_pair()
    assert run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert run_analysis(p, analysis_case_id="envelope").ok
    for directions in ({"RSX"}, {"RSX", "RSY"}):
        s = _check(p, _ids(p, directions), tmp_path)
        assert s.service_source_keys == sorted("RSX_" + key for key in GRAVITY | {"EX", "EY"})


def test_independent_pairs(tmp_path):
    from struct_agent import define_response_spectrum_analysis
    from struct_core import LoadCombination, LoadCaseFactor
    from test_rsa_summary_m3 import _frame_3d

    p = _frame_3d()
    for x, y, scale in [("RS1", "RS2", 1.), ("RS3", "RS4", 2.)]:
        for cid, direction, partner in [(x, "X", None), (y, "Y", x)]:
            res = define_response_spectrum_analysis(
                p, cid, direction, "user", modal_case_id="MODAL", paired_case_id=partner,
                spectrum_points=[[0., .4], [1., .4], [4., .1]], spectrum_scale=scale)
            assert res.ok, res.error
        p.model.load_combinations.append(LoadCombination(
            id=x + "_strength", kind="strength", method="LRFD",
            factors=[LoadCaseFactor(load_case_id=cid, factor=factor)
                     for cid, factor in [("Dead", 1.2), ("Superimposed Dead", 1.2), (x, 1.), (y, .3)]]))
    for x, y in [("RS1", "RS2"), ("RS3", "RS4")]:
        res = run_response_spectrum(p, analysis_case_id=x, paired_case_id=y)
        assert res.ok, res.error
    s = _check(p, ["RS1_strength"], tmp_path)
    assert s.service_source_keys == sorted("RS1_" + key for key in GRAVITY | {"EX", "EY"})


def test_opaque_envelope_and_source_ids(both):
    p = both.model_copy(deep=True)
    results = p.analysis_results
    env = results.pop("RSX_design")
    results.pop("dynamic_envelope")
    results.pop("RSX")
    env.analysis_case_id = "combined"
    results["combined"] = env
    changes = {"RSX_EX": "east", "RSX_EY": "north", "RSX_Live": "people"}
    for before, after in changes.items():
        results[after] = results.pop(before)
        results[after].analysis_case_id = after
    assert env.rsa_parent_case_id == "RSX"
    env.rsa_spectral_keys = {"x": "east", "y": "north"}
    env.rsa_gravity_keys = {**env.rsa_gravity_keys, "Live": "people"}
    p.seismic_analysis = None
    result = run_design(p, design_case_id="D")
    assert result.ok, result.error
    design = p.design_results["D"]
    assert set(design.source_analysis_stamps) == {
        *design.design_combination_ids, "east", "north", "people", "RSX_Dead", "RSX_Superimposed Dead"}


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
    live = next(c for c in p.model.load_cases if c.load_type == "live")
    for cid, kind in [("Wind", "wind"), ("Snow", "snow"), ("Roof", "roof_live")]:
        p.model.load_cases.append(live.model_copy(deep=True, update={
            "id": cid, "load_type": kind, "direction": "X" if kind == "wind" else None}))
    assert define_mass_source(p, factors={"Dead": 1.0}).ok
    from struct_agent import generate_load_combinations
    assert generate_load_combinations(p).ok
    spectrum(p, USER_SPECTRUM)
    assert run_analysis(p, analysis_case_id="static").ok
    for key in ("Roof", "Snow", "Wind"):
        del p.analysis_results[key]
    result = run_design(p, design_case_id="D")
    assert result.ok, result.error
    assert not result.data["foundations"]["designed"]
    summary = p.design_results["D"].foundations
    assert summary.missing_source_keys == ["Roof", "Snow", "Wind"]
    assert "run_analysis" in summary.reason
    assert run_analysis(p, analysis_case_id="static").ok
    assert run_design(p, design_case_id="D").ok
    assert {"Roof", "Snow", "Wind"} <= set(p.design_results["D"].foundations.service_source_keys)
