"""C7a follow-up: every dynamic tool resolves its mass source and passes it to the solver; none assigns
``model.mass_source``.

Before, run_response_spectrum and run_time_history attached the automatic ASCE 7-22 §12.7.2 source to
``model.mass_source`` (ensure_seismic_mass_source) without adding it to ``model.mass_sources``. A later
define_modal_analysis then failed ("Active mass source 'MS_ASCE7' is not in model.mass_sources"), and the changed model
marked earlier dynamic results stale. A response spectrum case now uses the mass source of its modal case (CSI
Analysis Reference Manual §17.21.3).
"""

from __future__ import annotations

import math

import pytest
from struct_load import calculate_mass_source, create_asce7_mass_source

from struct_agent import define_mass_source, define_modal_analysis, run_analysis
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.generated_loads import AUTOMATIC_MASS_SOURCE
from struct_agent.tools.model_state import model_fingerprint
from tests.test_modal_case import _build_2d_frame_project, _build_3d_agent_project

DT = 0.02
ACC = [0.05 * math.sin(2.0 * math.pi * i * DT) for i in range(50)]


def _old_saved_project(builder):
    """A project as saved after an RSA or time history run before this fix: the automatic source is the active
    mass source, and model.mass_sources is empty."""
    proj = builder()
    proj.model.mass_source = create_asce7_mass_source(proj.model, units=proj.metadata.units)
    assert proj.model.mass_source.id == "MS_ASCE7" and not proj.model.mass_sources
    return proj


def test_rsa_then_define_modal_analysis_without_a_mass_source():
    proj = _build_2d_frame_project(stories=2)
    rsa = run_response_spectrum(proj, analysis_case_id="RSA", ground_motion="elcentro", direction="x",
                                envelope_to_design=False)
    assert rsa.ok, rsa.error
    assert proj.model.mass_source is None
    assert rsa.data["mass_source"] == AUTOMATIC_MASS_SOURCE

    res = define_modal_analysis(proj, "MODAL")
    assert res.ok, res.error
    assert res.data["mass_source_id"] is None
    assert res.data["mass_source"] == AUTOMATIC_MASS_SOURCE
    assert next(ac for ac in proj.model.analysis_cases if ac.id == "MODAL").mass_source_id is None


def test_time_history_leaves_model_mass_source_unchanged_and_results_current():
    proj = _build_2d_frame_project(stories=2)
    assert run_analysis(proj, analysis_case_id="M", analysis_type="modal").ok
    fp_modal = proj.analysis_results["M"].model_fingerprint
    th = run_time_history(proj, analysis_case_id="TH", ground_motion=ACC, dt=DT, direction="x")
    assert th.ok, th.error
    assert proj.model.mass_source is None
    assert th.data["mass_source"] == AUTOMATIC_MASS_SOURCE
    assert model_fingerprint(proj, with_combinations=False) == fp_modal  # the modal result is still current

    assert define_mass_source(proj, name="MS1", factors={"DEAD": 1.0}).ok
    active = proj.model.mass_source
    th1 = run_time_history(proj, analysis_case_id="TH1", ground_motion=ACC, dt=DT, direction="x")
    assert th1.ok, th1.error
    assert proj.model.mass_source is active
    assert th1.data["mass_source"] == "MS1"


def _project_with_ms2_modal_case(*, with_active_ms1: bool):
    """3D building whose modal case MODAL names MS2 (dead load only); with ``with_active_ms1`` the active source
    is MS1 (automatic §12.7.2 factors, which add the partition weight)."""
    proj = _build_3d_agent_project(stories=2)
    ms2 = define_mass_source(proj, name="MS2", factors={"Dead": 1.0})
    assert ms2.ok, ms2.error
    if with_active_ms1:
        assert define_mass_source(proj, name="MS1", asce7_auto=True).ok
        assert proj.model.mass_source.id == "MS1"
    assert define_modal_analysis(proj, "MODAL", mass_source_id="MS2").ok
    return proj, ms2.data["seismic_weight"]["X"]


def test_rsa_with_modal_case_uses_the_mass_source_of_that_case():
    """CSI Analysis Reference Manual §17.21.3: a response spectrum case uses the mass source of its modal case."""
    proj, w_ms2 = _project_with_ms2_modal_case(with_active_ms1=True)
    assert calculate_mass_source(proj, mass_source="MS1").total_seismic_weight["X"] > w_ms2 * 1.01
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x")
    assert res.ok, res.error
    assert proj.model.mass_source.id == "MS1"

    ref_proj, _ = _project_with_ms2_modal_case(with_active_ms1=False)
    ref = run_response_spectrum(ref_proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x")
    assert ref.ok, ref.error
    assert res.data["fundamental_period"] == pytest.approx(ref.data["fundamental_period"], rel=1e-9)
    assert res.data["combined_base_shear"] == pytest.approx(ref.data["combined_base_shear"], rel=1e-9)
    # W of the §12.9.1.4.1 scaling comes from the same source as the modal mass
    assert res.data["elf_scaling"]["seismic_weight"]["X"] == pytest.approx(w_ms2, rel=1e-9)
    assert res.data["mass_source"] == "MS2"
    assert any("modal case MODAL" in m and "§17.21.3" in m for m in res.data["messages"])


def test_rsa_refuses_a_mass_source_that_differs_from_its_modal_case():
    proj, _ = _project_with_ms2_modal_case(with_active_ms1=True)
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x", mass_source="MS1")
    assert not res.ok
    assert "Conflicting mass sources" in res.error.message


def _project_with_automatic_modal_case():
    """3D building whose modal case MODAL uses the automatic source (mass_source_id=None); MS1 is defined after it
    and is the active source."""
    proj = _build_3d_agent_project(stories=2)
    assert define_modal_analysis(proj, "MODAL").ok
    assert next(ac for ac in proj.model.analysis_cases if ac.id == "MODAL").mass_source_id is None
    assert define_mass_source(proj, name="MS1", factors={"Dead": 1.0}).ok
    return proj


def _assert_automatic_case_refusal(res):
    assert not res.ok
    msg = res.error.message
    assert "Conflicting mass sources" in msg and AUTOMATIC_MASS_SOURCE in msg and "'MS1'" in msg
    assert "define_modal_analysis(case_id='MODAL', mass_source_id='MS1')" in msg and "§17.21.3" in msg


def test_rsa_refuses_a_mass_source_when_its_modal_case_uses_the_automatic_source():
    """CSI Analysis Reference Manual §17.21.3: the modal case decides the mass source, the automatic one included."""
    proj = _project_with_automatic_modal_case()
    res = run_response_spectrum(proj, analysis_case_id="RSA", spectrum="design", modal_case_id="MODAL",
                                direction="x", mass_source="MS1")
    _assert_automatic_case_refusal(res)
    assert "RSA" not in proj.analysis_results


def test_run_analysis_refuses_a_mass_source_on_a_stored_case_with_the_automatic_source():
    proj = _project_with_automatic_modal_case()
    res = run_analysis(proj, analysis_case_id="MODAL", analysis_type="modal", mass_source="MS1")
    _assert_automatic_case_refusal(res)
    assert "MODAL" not in proj.analysis_results


def test_old_saved_project_define_modal_analysis_names_the_remedy():
    proj = _old_saved_project(lambda: _build_3d_agent_project(stories=2))
    res = define_modal_analysis(proj, "MODAL")
    assert not res.ok
    assert "'MS_ASCE7'" in res.error.message
    assert "mass_source_id" in res.error.message and "define_mass_source" in res.error.message
    assert not proj.model.mass_sources  # not adopted
    assert all(ac.id != "MODAL" for ac in proj.model.analysis_cases or [])

    assert define_mass_source(proj, name="MS_ASCE7", asce7_auto=True).ok  # the remedy the message names
    ok = define_modal_analysis(proj, "MODAL")
    assert ok.ok, ok.error
    assert ok.data["mass_source_id"] == "MS_ASCE7"


def test_old_saved_project_dynamic_run_reports_the_unregistered_active_source():
    proj = _old_saved_project(lambda: _build_2d_frame_project(stories=2))
    th = run_time_history(proj, analysis_case_id="TH", ground_motion=ACC, dt=DT, direction="x")
    assert th.ok, th.error
    assert th.data["mass_source"] == "MS_ASCE7"
    assert any("not in model.mass_sources" in m and "define_mass_source" in m for m in th.data["messages"])
    assert not proj.model.mass_sources


def test_run_analysis_num_modes_schema_has_no_default_key():
    """A stored modal case with another count refuses an explicit num_modes, so a JSON default of 12 invites a
    refusal. define_modal_analysis keeps its default: an omitted count applies 12 there too."""
    schemas = {s["function"]["name"]: s["function"]["parameters"]["properties"] for s in get_tool_schemas()}
    spec = schemas["run_analysis"]["num_modes"]
    assert "default" not in spec
    assert "default 12" in spec["description"] and "omit when running a stored" in spec["description"]
    assert schemas["define_modal_analysis"]["num_modes"]["default"] == 12
