"""Core step C12 (ROADMAP P1, 14 December 2026): a response spectrum run never replaces the static results of the
gravity patterns.

Before C12, the design envelope of ``run_response_spectrum`` solved the dead and live patterns again and stored them
under the pattern IDs (``Dead``, ``Live``), with the RSA's stiffness (cracked when its case is cracked) and the RSA's
stamp: after a static run and a cracked RSA run, ``Dead`` held the cracked result, and an edit of the RSA case made
it stale. The run now stores them under its own keys, ``<id>_<pattern>`` (``dynamics.rsa_gravity_case_id``), with
its stamp; the footing check of the design of ``<id>_design`` reads them (``design.service_result_keys``).
"""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import pytest

from struct_agent import define_modal_analysis, define_response_spectrum_analysis
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import run_design, service_result_keys
from struct_agent.tools.dynamics import rsa_gravity_case_id, run_response_spectrum
from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.model_state import is_current, stale_reasons
from struct_agent.tools.seismic_criteria import set_seismic_criteria

STAMP = ("model_fingerprint", "case_fingerprint", "run_kind", "stored_case_id", "paired_case_id", "modal_case_id",
         "requested_mass_source_id")

# The <id>_design envelope of the frame below before C12 (computed with the code before the change, static run first):
# ElementResult max_moment, max_shear, max_axial of a first-story column and a first-floor beam (kN, m), gross and
# cracked sections. Every force of the envelope was compared before and after the change, also for a 3D pair.
ENVELOPE_BEFORE = {
    False: {"C_1_1": (51.200508058347616, 27.730822605138695, -257.59251232063286),
            "B_1_1": (-123.95708803269274, 118.29698782150038, 26.028401590801565)},
    True: {"C_1_1": (57.05439200822323, 27.983646902784592, -262.28652437152704),
           "B_1_1": (-118.35499726379985, 116.61093419431775, 31.710370142786836)},
}


def _frame(cracked: bool):
    """A 2D two-bay two-story frame with gravity loads, combinations, seismic criteria, a modal case, and a stored
    design-spectrum RSA case RSX."""
    project = create_frame_model(fc=30000.0, num_bays=2, bay_width=6.0, num_stories=2, story_height=3.5,
                                 dimension="2d").data["project"]
    assert apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert generate_load_combinations(project).ok
    assert set_seismic_criteria(project, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    assert define_modal_analysis(project, "MODAL").ok
    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked" if cracked else "gross").ok
    assert define_response_spectrum_analysis(project, "RSX", "X", "design", modal_case_id="MODAL").ok
    assert generate_load_combinations(project).ok
    return project


def _forces(result):
    return {eid: [s.model_dump() for s in er.forces] for eid, er in result.element_results.items()}


def _stamp(result):
    return tuple(getattr(result, name) for name in STAMP)


def test_a_cracked_rsa_run_leaves_the_static_gravity_results_unchanged():
    project = _frame(cracked=True)
    assert run_analysis(project, analysis_case_id="envelope").ok
    static = {cid: project.analysis_results[cid] for cid in ("Dead", "Live")}
    before = {cid: (_forces(res), _stamp(res), res.stiffness_basis) for cid, res in static.items()}

    res = run_response_spectrum(project, analysis_case_id="RSX")
    assert res.ok, res.error
    for cid, (forces, stamp, basis) in before.items():
        after = project.analysis_results[cid]
        assert after is static[cid]
        assert (_forces(after), _stamp(after), after.stiffness_basis) == (forces, stamp, basis)
        assert basis == "cracked" and after.run_kind == "static"
        own = project.analysis_results[rsa_gravity_case_id("RSX", cid)]  # the run's own, cracked
        assert own.analysis_case_id == f"RSX_{cid}" and own.stiffness_basis == "cracked"
        assert _forces(own) == forces

    # An edit of the RSA case stales the run's results, never the static ones
    assert define_response_spectrum_analysis(project, "RSX", "X", "design", modal_case_id="MODAL", damping_ratio=0.03).ok
    for cid in ("Dead", "Live", "envelope"):
        assert is_current(project, project.analysis_results[cid]), cid
    for key in ("RSX", "RSX_design", "RSX_Dead", "RSX_Live"):
        assert stale_reasons(project, project.analysis_results[key]) == ["case_definition_changed"], key


def test_the_run_gravity_results_carry_the_rsa_stamp():
    project = _frame(cracked=True)
    assert run_response_spectrum(project, analysis_case_id="RSX").ok
    results = project.analysis_results
    assert "Dead" not in results and "Live" not in results  # no static run: the pattern IDs stay free
    design = results["RSX"]
    for key in ("RSX_Dead", "RSX_Live"):
        assert _stamp(results[key]) == _stamp(design)
        assert results[key].run_kind == "dynamic" and results[key].stored_case_id == "RSX"


def test_the_footing_check_reads_the_gravity_of_the_design_basis():
    project = _frame(cracked=True)
    assert run_analysis(project, analysis_case_id="envelope").ok
    assert run_response_spectrum(project, analysis_case_id="RSX").ok
    results = project.analysis_results
    assert service_result_keys(project, results["RSX_design"])["Dead"] == "RSX_Dead"
    assert service_result_keys(project, results["envelope"])["Dead"] == "Dead"
    rsa = run_design(project, design_case_id="rsa")
    assert rsa.ok, rsa.error
    assert rsa.data["foundation_governing_dcr"] is not None


@pytest.mark.parametrize("cracked", [False, True])
def test_the_design_envelope_is_unchanged(cracked: bool):
    project = _frame(cracked=cracked)
    assert run_analysis(project, analysis_case_id="envelope").ok
    assert run_response_spectrum(project, analysis_case_id="RSX").ok
    design = project.analysis_results["RSX_design"]
    alone = _frame(cracked=cracked)  # without a static run first
    assert run_response_spectrum(alone, analysis_case_id="RSX").ok
    assert _forces(alone.analysis_results["RSX_design"]) == _forces(design)
    assert project.analysis_results["RSX_Dead"].stiffness_basis == design.stiffness_basis  # the envelope's gravity
    for eid, values in ENVELOPE_BEFORE[cracked].items():
        er = design.element_results[eid]
        assert (er.max_moment, er.max_shear, er.max_axial) == pytest.approx(values, rel=1e-9), eid
