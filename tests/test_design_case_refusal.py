"""design_case_refusal is run_design's own check of the analysis case (one source for the studio's design dialog), and
model_fingerprints lets is_current check many results with one fingerprint computation."""

from struct_agent.tools import model_state
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import run_design
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model, modify_project
from struct_agent.tools.model_state import is_current
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _portal():
    project = create_frame_model(fc=27580.0, num_bays=1, num_stories=1, bay_width=6.0, story_height=3.5, col_b=0.3,
                                 col_h=0.3, beam_b=0.25, beam_h=0.35).data["project"]
    assert apply_gravity_loads(project, superimposed_dead=5.1, custom_live_load=3.12, tributary_width=4.0,
                               occupancy="office").ok
    assert generate_load_combinations(project).ok
    return project


def _analysed():
    """A response spectrum R with its design envelope, then a static analysis S1 (load cases, combinations,
    envelope). The seismic criteria are part of the fingerprint, so they are set before both analyses."""
    project = _portal()
    assert set_seismic_criteria(project, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    assert run_response_spectrum(project, analysis_case_id="R", spectrum="design").ok
    assert run_analysis(project, analysis_case_id="S1").ok
    return project


def _without_criteria(project):
    """A fresh static S2 and an unstamped RSA envelope, with the last RSA record retained."""
    bare = project.model_copy(update={"seismic_criteria": None, "analysis_results": dict(project.analysis_results)})
    assert bare.seismic_analysis is not None and bare.seismic_analysis.procedure == "rsa"
    assert run_analysis(bare, analysis_case_id="S2").ok
    bare.analysis_results["R_design"] = project.analysis_results["R_design"].model_copy(
        update={"model_fingerprint": None})
    return bare


def _resized(project):
    stale = project.model_copy(update={"model": project.model.model_copy(deep=True)})
    assert modify_project(stale, sections=[{"id": "COL", "b": 0.5, "h": 0.5}]).ok
    return stale


def test_run_design_returns_the_refusal_of_the_case_unchanged():
    from struct_agent.tools.design import design_case_refusal

    project = _analysed()
    variants = {"current": project, "no seismic criteria": _without_criteria(project), "stale": _resized(project)}
    for name, p in variants.items():
        for case in [*p.analysis_results, "missing"]:
            refusal = design_case_refusal(p, case)
            result = run_design(p.model_copy(update={"design_results": {}, "detailing_results": {}}),
                                design_case_id="D", analysis_case_id=case)
            if refusal is None:
                assert result.ok, (name, case, result.error)
            else:
                assert not result.ok and result.error == refusal, (name, case)
    # Every kind of refusal was met: missing case, seismic-only RSA, stale, unfactored, and RSA design without criteria
    refusals = {design_case_refusal(variants[v], c).error_type for v, c in
                [("current", "missing"), ("current", "R"), ("stale", "S1"), ("current", "Dead"),
                 ("no seismic criteria", "R_design")]}
    assert refusals == {"invalid_input", "missing_input"}
    assert design_case_refusal(variants["no seismic criteria"], "S2") is None
    assert "seismic_criteria" in design_case_refusal(variants["no seismic criteria"], "R_design").message
    assert "seismic-only" in design_case_refusal(project, "R").message
    assert "unfactored" in design_case_refusal(project, "Dead").message
    assert "before the latest change" in design_case_refusal(variants["stale"], "S1").message
    assert design_case_refusal(project, "S1") is None and design_case_refusal(project, "R_design") is None


def test_is_current_with_precomputed_fingerprints_agrees_and_computes_none(monkeypatch):
    from struct_agent.tools.model_state import model_fingerprints

    project = _analysed()
    assert run_analysis(project, analysis_case_id="M", analysis_type="modal").ok
    assert run_design(project, design_case_id="D", analysis_case_id="S1").ok
    stale = _resized(project)
    results = [r for r in [*project.analysis_results.values(), *project.design_results.values()]
               if r.model_fingerprint is not None]  # the stamped results (an unstamped one always passes)
    expected = {name: [is_current(p, r) for r in results] for name, p in (("current", project), ("stale", stale))}
    assert all(expected["current"]) and not any(expected["stale"])
    for name, p in (("current", project), ("stale", stale)):
        fingerprints = model_fingerprints(p)
        assert (fingerprints.model, fingerprints.design) == (model_state.model_fingerprint(p),
                                                             model_state.design_fingerprint(p))
        for full_serialization in ("model_fingerprint", "design_fingerprint", "_static_parts"):
            monkeypatch.setattr(model_state, full_serialization, _no_fingerprint)
        assert [is_current(p, r, fingerprints) for r in results] == expected[name]
        monkeypatch.undo()


def _no_fingerprint(*args, **kwargs):
    raise AssertionError("is_current computed a fingerprint although it was given them")
