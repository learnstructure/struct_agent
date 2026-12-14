"""Per-case staleness (studio plan C8, decision D2).

Before C8 the stamp of a dynamic result hashed the whole model except the load combinations: the active mass source,
every entry of ``model.mass_sources``, and none of the analysis case definitions. Editing a mass source that no case
used made every modal and static result stale, and editing a modal case's ``num_modes`` made nothing stale. A result
now carries the inputs all analyses share (``model_fingerprint``) and the inputs of its own case
(``case_fingerprint``), and ``analysis_case_statuses`` reports each case as not run, current, stale (with the reason),
or unknown.
"""

from __future__ import annotations

from struct_core import AnalysisResult

from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.analysis_cases import analysis_case_statuses, define_modal_analysis, delete_analysis_case
from struct_agent.tools.design import run_design
from struct_agent.tools.loads import (
    apply_gravity_loads,
    apply_seismic_loads,
    define_mass_source,
    generate_load_combinations,
)
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.model_state import is_current, stale_reasons
from struct_agent.tools.seismic_criteria import set_seismic_criteria

STATIC_KEYS = ("S", "envelope", "Dead")


def _portal():
    project = create_frame_model(fc=27580.0, num_bays=1, num_stories=2, bay_width=6.0, story_height=3.5, col_b=0.3,
                                 col_h=0.3, beam_b=0.25, beam_h=0.35).data["project"]
    assert apply_gravity_loads(project, superimposed_dead=5.1, custom_live_load=3.12, tributary_width=4.0,
                               occupancy="office").ok
    assert set_seismic_criteria(project, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    assert generate_load_combinations(project).ok
    return project


def _analysed():
    """Mass sources MS1, MS2 (each named by one modal case) and MS_UNUSED (named by none, and the active source as
    the last defined); stored modal cases M1 (MS1) and M2 (MS2), each run; a static analysis S."""
    project = _portal()
    assert define_mass_source(project, name="MS1", factors={"Dead": 1.0}).ok
    assert define_mass_source(project, name="MS2", factors={"Dead": 1.0}, include_added_mass=False).ok
    assert define_mass_source(project, name="MS_UNUSED", factors={"Dead": 0.5}).ok
    assert define_modal_analysis(project, "M1", num_modes=2, mass_source_id="MS1").ok
    assert define_modal_analysis(project, "M2", num_modes=2, mass_source_id="MS2").ok
    assert run_analysis(project, analysis_case_id="S").ok
    for case in ("M1", "M2"):
        assert run_analysis(project, analysis_case_id=case, analysis_type="modal").ok
    assert all(is_current(project, project.analysis_results[k]) for k in (*STATIC_KEYS, "M1", "M2"))
    return project


def _current(project, *keys):
    return {k: is_current(project, project.analysis_results[k]) for k in keys}


def test_editing_a_mass_source_that_no_case_uses_keeps_modal_and_static_results_current():
    project = _analysed()
    assert define_mass_source(project, name="MS_UNUSED", factors={"Dead": 0.25}).ok
    assert _current(project, *STATIC_KEYS, "M1", "M2") == dict.fromkeys((*STATIC_KEYS, "M1", "M2"), True)


def test_editing_the_mass_source_of_a_modal_case_stales_that_case_only():
    project = _analysed()
    assert define_mass_source(project, name="MS1", factors={"Dead": 0.8}).ok
    assert _current(project, "M1", "M2", *STATIC_KEYS) == {"M1": False, "M2": True, **dict.fromkeys(STATIC_KEYS, True)}
    assert stale_reasons(project, project.analysis_results["M1"]) == ["mass_source_changed"]


def test_changing_num_modes_of_one_stored_modal_case_stales_that_case_only():
    project = _analysed()
    assert define_modal_analysis(project, "M1", num_modes=3, mass_source_id="MS1").ok
    assert _current(project, "M1", "M2", *STATIC_KEYS) == {"M1": False, "M2": True, **dict.fromkeys(STATIC_KEYS, True)}
    assert stale_reasons(project, project.analysis_results["M1"]) == ["case_definition_changed"]
    assert run_analysis(project, analysis_case_id="M1", analysis_type="modal").ok
    assert is_current(project, project.analysis_results["M1"])


def test_editing_a_load_combination_stales_static_results_and_keeps_modal_results_current():
    """The staleness pattern held before C8 as well; the reason is new."""
    project = _analysed()
    project.model.load_combinations[0].factors[0].factor *= 1.1
    assert _current(project, *STATIC_KEYS, "M1", "M2") == {**dict.fromkeys(STATIC_KEYS, False), "M1": True, "M2": True}
    assert stale_reasons(project, project.analysis_results["S"]) == ["combinations_changed"]


def test_the_mass_source_and_period_modal_case_an_elf_pattern_names_stale_static_results():
    """The ELF story forces every static run recomputes read the mass source and the period modal case of the ELF
    pattern: editing either stales the static results (the mass source part held before C8; the case part is new)."""
    project = _analysed()
    assert define_mass_source(project, name="MSE", factors={"Dead": 1.0}).ok
    assert define_modal_analysis(project, "MT", num_modes=2, mass_source_id="MS2").ok
    assert apply_seismic_loads(project, direction="x", distribution="uniform", mass_source_id="MSE",
                               period_modal_case_id="MT").ok
    assert generate_load_combinations(project).ok
    assert run_analysis(project, analysis_case_id="S").ok
    assert all(_current(project, *STATIC_KEYS).values())

    assert define_mass_source(project, name="MSE", factors={"Dead": 0.9}).ok
    assert not any(_current(project, *STATIC_KEYS).values())
    assert stale_reasons(project, project.analysis_results["S"]) == ["mass_source_changed"]
    assert define_mass_source(project, name="MSE", factors={"Dead": 1.0}).ok  # back: current again
    assert all(_current(project, *STATIC_KEYS).values())

    assert define_modal_analysis(project, "MT", num_modes=3, mass_source_id="MS2").ok
    assert not any(_current(project, *STATIC_KEYS).values())
    assert stale_reasons(project, project.analysis_results["S"]) == ["case_definition_changed"]


def test_changing_the_active_mass_source_stales_an_ad_hoc_run_that_used_it():
    project = _analysed()
    assert run_analysis(project, analysis_case_id="AH", analysis_type="modal", num_modes=2).ok  # active MS_UNUSED
    assert run_analysis(project, analysis_case_id="AH1", analysis_type="modal", num_modes=2, mass_source="MS1").ok
    ah = project.analysis_results["AH"]
    assert (ah.stored_case_id, ah.modal_case_id, ah.requested_mass_source_id) == (None, None, None)
    assert project.analysis_results["AH1"].requested_mass_source_id == "MS1"
    assert project.analysis_results["M1"].stored_case_id == "M1"

    assert define_mass_source(project, name="MS3", factors={"Dead": 0.7}).ok  # the active source is now MS3
    assert _current(project, "AH", "AH1", "M1", "M2") == {"AH": False, "AH1": True, "M1": True, "M2": True}
    assert stale_reasons(project, project.analysis_results["AH"]) == ["mass_source_changed"]


def _as_saved_before_c8(result):
    """``result`` as a file saved before C8 holds it: the same model_fingerprint, none of the C8 fields."""
    data = result.model_dump(exclude={"case_fingerprint", "run_kind", "stored_case_id", "modal_case_id",
                                      "requested_mass_source_id"})
    return AnalysisResult.model_validate(data)


def test_a_result_stamped_before_c8_is_stale_and_run_design_refuses_it():
    project = _portal()
    assert run_analysis(project, analysis_case_id="S").ok
    old = _as_saved_before_c8(project.analysis_results["S"])
    assert old.model_fingerprint is not None and old.case_fingerprint is None
    project.analysis_results["OLD"] = old
    assert not is_current(project, old)
    assert stale_reasons(project, old) == ["computed_before_per_case_staleness"]
    refused = run_design(project, design_case_id="D", analysis_case_id="OLD")
    assert not refused.ok and "before the latest change" in refused.error.message
    statuses = {r["case_id"]: r for r in analysis_case_statuses(project).data["rows"]}
    assert statuses["OLD"]["status"] == "stale"
    assert statuses["OLD"]["reason"] == "computed before per-case staleness; re-run"


def test_an_unstamped_result_behaves_as_before():
    """Passes before and after C8: a result with no stamp at all is current for is_current and run_design."""
    project = _portal()
    assert run_analysis(project, analysis_case_id="S").ok
    bare = project.analysis_results["S"].model_copy(update={"model_fingerprint": None})
    project.analysis_results["BARE"] = bare
    assert is_current(project, bare)
    assert run_design(project, design_case_id="D", analysis_case_id="BARE").ok


def test_analysis_case_statuses_reports_not_run_current_stale_ad_hoc_and_unknown_rows():
    project = _analysed()
    assert define_modal_analysis(project, "M3", num_modes=2, mass_source_id="MS2").ok  # never run
    assert run_analysis(project, analysis_case_id="AH", analysis_type="modal", num_modes=2).ok  # ad hoc, active
    assert run_analysis(project, analysis_case_id="M2", analysis_type="modal").ok
    project.analysis_results["IMPORTED"] = AnalysisResult(analysis_case_id="IMPORTED")  # no stamp
    assert define_mass_source(project, name="MS1", factors={"Dead": 0.8}).ok  # stales M1 and AH (active changed)
    assert delete_analysis_case(project, "M2").ok  # M2's result is left without its stored case
    project.model.load_combinations[0].factors[0].factor *= 1.1  # stales the static results

    out = analysis_case_statuses(project)
    assert out.ok, out.error
    rows = {r["case_id"]: r for r in out.data["rows"]}
    assert [rows[c]["source"] for c in ("Dead", "Live")] == ["load_pattern", "load_pattern"]
    assert rows["Dead"]["type"] == "static" and rows["Dead"]["status"] == "stale"
    assert rows["Dead"]["reason_codes"] == ["combinations_changed"] and rows["Dead"]["result_keys"] == ["Dead"]
    assert (rows["M1"]["source"], rows["M1"]["type"], rows["M1"]["status"]) == ("analysis_case", "modal", "stale")
    assert rows["M1"]["reason"] == "the mass source changed"
    assert (rows["M3"]["status"], rows["M3"]["result_keys"]) == ("not_run", [])
    assert (rows["M2"]["source"], rows["M2"]["status"], rows["M2"]["reason_codes"]) == (
        "ad_hoc", "stale", ["stored_case_deleted"])
    assert (rows["AH"]["source"], rows["AH"]["status"], rows["AH"]["reason_codes"]) == (
        "ad_hoc", "stale", ["mass_source_changed"])
    assert (rows["IMPORTED"]["source"], rows["IMPORTED"]["status"]) == ("ad_hoc", "unknown")
    assert sorted(rows["S"]["result_keys"]) == ["S", "envelope"] and "envelope" not in rows  # one row per result
    assert not set(rows) & {c.id for c in project.model.load_combinations}  # combinations: the static group
    assert out.data["counts"] == {s: sum(r["status"] == s for r in out.data["rows"]) for s in out.data["counts"]}

    # Rerunning M1 makes its row current; the model's state is not changed by the tool
    assert run_analysis(project, analysis_case_id="M1", analysis_type="modal").ok
    rows = {r["case_id"]: r for r in analysis_case_statuses(project).data["rows"]}
    assert rows["M1"]["status"] == "current" and "reason" not in rows["M1"]


def test_a_result_under_a_stored_case_id_from_an_ad_hoc_run_is_unknown_for_that_case():
    project = _portal()
    assert run_analysis(project, analysis_case_id="MODAL", analysis_type="modal", num_modes=2).ok  # ad hoc
    assert define_modal_analysis(project, "MODAL", num_modes=2).ok
    rows = {r["case_id"]: r for r in analysis_case_statuses(project).data["rows"]}
    assert rows["MODAL"]["source"] == "analysis_case" and rows["MODAL"]["status"] == "unknown"
    assert list(rows).count("MODAL") == 1


def test_statuses_use_the_fingerprints_a_caller_computed(monkeypatch):
    """A caller that already has ``model_fingerprints(project)`` (the studio, once per document change) passes them:
    the rows are the same, and the fingerprints are not computed again."""
    import struct_agent.tools.model_state as model_state

    project = _analysed()
    fingerprints = model_state.model_fingerprints(project)
    expected = analysis_case_statuses(project).data["rows"]
    calls = []
    monkeypatch.setattr(model_state, "model_fingerprints", lambda p: calls.append(p) or fingerprints)
    assert analysis_case_statuses(project, fingerprints=fingerprints).data["rows"] == expected
    assert calls == []
