"""Dynamic runs pass their selected source to the solver without modifying source definitions."""

from __future__ import annotations

import math

import pytest
from struct_load import calculate_mass_source, create_asce7_mass_source

from struct_agent import define_mass_source, define_modal_analysis, run_analysis
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.model_state import is_current
from tests.test_modal_case import _build_2d_frame_project, _build_3d_agent_project

DT = 0.02
ACC = [0.05 * math.sin(2.0 * math.pi * i * DT) for i in range(50)]


def test_rsa_then_define_modal_analysis_on_the_generated_source():
    proj = _build_2d_frame_project(stories=2)
    active = proj.model.mass_sources[0]
    rsa = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA", ground_motion="elcentro", direction="x")
    assert rsa.ok, rsa.error
    assert proj.model.mass_sources[0] is active
    assert rsa.data["mass_source"] == "MS_ASCE7"

    res = define_modal_analysis(proj, "MODAL", mass_source_id="MS_ASCE7")
    assert res.ok, res.error
    assert res.data["mass_source_id"] == res.data["mass_source"] == "MS_ASCE7"
    assert next(ac for ac in proj.model.analysis_cases if ac.id == "MODAL").mass_source_id == "MS_ASCE7"


def test_time_history_leaves_model_mass_source_unchanged_and_results_current():
    proj = _build_2d_frame_project(stories=2)
    assert run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="M", analysis_type="modal").ok
    generated = proj.model.mass_sources[0]
    th = run_time_history(proj, mass_source="MS_ASCE7", analysis_case_id="TH", ground_motion=ACC, dt=DT, direction="x")
    assert th.ok, th.error
    assert proj.model.mass_sources[0] is generated
    assert th.data["mass_source"] == "MS_ASCE7"
    assert is_current(proj, proj.analysis_results["M"])  # the modal result is still current

    assert define_mass_source(proj, name="MS1", factors={"DEAD": 1.0}).ok
    active = proj.model.mass_sources[0]
    th1 = run_time_history(proj, mass_source="MS1", analysis_case_id="TH1", ground_motion=ACC, dt=DT, direction="x")
    assert th1.ok, th1.error
    assert proj.model.mass_sources[0] is active
    assert th1.data["mass_source"] == "MS1"


def _project_with_ms2_modal_case(*, with_ms1: bool):
    """The case uses MS2 even with an additional source MS1."""
    proj = _build_3d_agent_project(stories=2)
    ms2 = define_mass_source(proj, name="MS2", factors={"Dead": 1.0})
    assert ms2.ok, ms2.error
    if with_ms1:
        assert define_mass_source(proj, name="MS1", asce7_auto=True).ok
        assert "MS1" in {ms.id for ms in proj.model.mass_sources}
    assert define_modal_analysis(proj, "MODAL", mass_source_id="MS2").ok
    return proj, ms2.data["seismic_weight"]["x"]


def test_rsa_with_modal_case_uses_the_mass_source_of_that_case():
    """CSI Analysis Reference Manual §17.21.3: a response spectrum case uses the mass source of its modal case."""
    proj, w_ms2 = _project_with_ms2_modal_case(with_ms1=True)
    assert calculate_mass_source(proj, mass_source="MS1").total_seismic_weight["x"] > w_ms2 * 1.01
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x")
    assert res.ok, res.error
    assert "MS1" in {ms.id for ms in proj.model.mass_sources}

    ref_proj, _ = _project_with_ms2_modal_case(with_ms1=False)
    ref = run_response_spectrum(ref_proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x")
    assert ref.ok, ref.error
    assert res.data["fundamental_period"] == pytest.approx(ref.data["fundamental_period"], rel=1e-9)
    assert res.data["combined_base_shear"] == pytest.approx(ref.data["combined_base_shear"], rel=1e-9)
    # W of the §12.9.1.4.1 scaling comes from the same source as the modal mass, through the ELF code, which
    # rounds each of the two story weights to 0.01
    assert abs(res.data["elf_scaling"]["seismic_weight"]["x"] - w_ms2) <= 0.01 + 1e-9
    assert res.data["mass_source"] == "MS2"
    assert any("modal case MODAL" in m and "§17.21.3" in m for m in res.data["messages"])


def test_rsa_refuses_a_mass_source_that_differs_from_its_modal_case():
    proj, _ = _project_with_ms2_modal_case(with_ms1=True)
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x", mass_source="MS1")
    assert not res.ok
    assert "Conflicting mass sources" in res.error.message


def _project_with_ms1_modal_case():
    """MODAL explicitly names MS1."""
    from struct_core import ModalAnalysis

    proj = _build_3d_agent_project(stories=2)
    proj.model.analysis_cases.append(ModalAnalysis(mass_source_id="MS1", id="MODAL", num_modes=12))
    assert define_mass_source(proj, name="MS1", factors={"Superimposed Dead": 1.0}).ok
    return proj


def _assert_conflict_refusal(res):
    assert not res.ok
    msg = res.error.message
    assert "Conflicting mass sources" in msg and "MS1" in msg and "MS_ASCE7" in msg
    assert "define_modal_analysis(case_id='MODAL', mass_source_id='MS_ASCE7')" in msg and "§17.21.3" in msg


def test_a_modal_case_uses_its_own_source_and_refuses_another():
    """The referenced modal source governs the analysis."""
    proj = _project_with_ms1_modal_case()
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x", mass_source="MS_ASCE7")
    _assert_conflict_refusal(res)
    assert "RSA" not in proj.analysis_results
    same = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                 direction="x", mass_source="MS1")
    assert same.ok, same.error
    assert same.data["mass_source"] == "MS1"


def test_run_analysis_refuses_another_mass_source_on_a_stored_case():
    proj = _project_with_ms1_modal_case()
    res = run_analysis(proj, analysis_case_id="MODAL", analysis_type="modal", mass_source="MS_ASCE7")
    _assert_conflict_refusal(res)
    assert "MODAL" not in proj.analysis_results
    ok = run_analysis(proj, analysis_case_id="MODAL", analysis_type="modal")
    assert ok.ok and ok.data["mass_source"] == "MS1"


def test_run_analysis_num_modes_schema_has_no_default_key():
    """A stored modal case with another count refuses an explicit num_modes, so a JSON default of 12 invites a
    refusal. define_modal_analysis keeps its default: an omitted count applies 12 there too."""
    schemas = {s["function"]["name"]: s["function"]["parameters"]["properties"] for s in get_tool_schemas()}
    spec = schemas["run_analysis"]["num_modes"]
    assert "default" not in spec
    assert "default 12" in spec["description"] and "omit when running a stored" in spec["description"]
    assert schemas["define_modal_analysis"]["num_modes"]["default"] == 12
