"""A change of Project.seismic_criteria stales no analysis result (D27 S3a, decision 2).

C14 made the criteria a named part of the case stamp of the runs that read them. Since D27 S3a no analysis reads
them: every ELF pattern and design-level response spectrum case holds its own seismic parameters, which its own case
stamp covers. The design still reads the criteria (Chapter 18 frame type, system limits, rho, E_v, allowable drift),
so the design stamp keeps them, and run_design refuses a case whose parameters differ from the criteria.
"""

from __future__ import annotations

import hashlib
import math

from struct_core import AnalysisResult

from struct_agent import define_modal_analysis, define_response_spectrum_analysis
from struct_agent.tools import model_state
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.analysis_cases import analysis_case_statuses
from struct_agent.tools.design import run_design
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.loads import apply_seismic_loads, generate_load_combinations
from struct_agent.tools.model_state import is_current, stale_reasons
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from tests.test_rsa_case import _frame_2d, _frame_3d
from rsa_helpers import asce7_function

USER_SPECTRUM = [(0.0, 0.4), (0.5, 0.4), (1.0, 0.2), (3.0, 0.07)]  # Sa in g, elastic
DT = 0.02
ACC = [0.05 * math.sin(2.0 * math.pi * i * DT) for i in range(50)]
CRITERIA_2D = dict(sds=1.0, sd1=0.6, s1=0.4, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0)


def _statuses(project):
    return {r["case_id"]: r for r in analysis_case_statuses(project).data["rows"]}


def _reasons(project, *keys):
    return {k: stale_reasons(project, project.analysis_results[k]) for k in keys}


def _elastic_rsa(project, case_id, **kw):
    res = run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id=case_id, spectrum_curve=USER_SPECTRUM,
                                direction="x", **kw)
    assert res.ok, res.error
    assert res.data["design"] is False and res.data["elf_scaling"]["applied"] is False  # elastic, unscaled
    return res


def _frame_3d_with_elf_modal_and_rsa():
    """The 3D frame with ELF patterns in X and Y, combinations, the stored modal case MODAL, the stored design-level
    RSA case RSX on MODAL, an elastic user-spectrum RSA RU on MODAL (with its design envelope), a static run S, and
    a design of S."""
    project = _frame_3d()
    assert apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="both").ok
    assert generate_load_combinations(project).ok
    assert define_modal_analysis(project, "MODAL", mass_source_id="MS_ASCE7", num_modes=6).ok
    assert define_response_spectrum_analysis(project, "RSX", "x", asce7_function(project), modal_case_id="MODAL").ok
    assert generate_load_combinations(project).ok
    assert run_analysis(project).ok
    assert run_analysis(project, mass_source="MS_ASCE7", analysis_case_id="MODAL", analysis_type="modal").ok
    rsx = run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RSX")
    assert rsx.ok and rsx.data["design"] is True and rsx.data["elf_scaling"]["applied"] is True
    _elastic_rsa(project, "RU", modal_case_id="MODAL")
    assert "RU_design" not in project.analysis_results
    assert run_design(project, design_case_id="D").ok
    assert {s["status"] for s in _statuses(project).values()} == {"current"}
    return project


def test_a_changed_r_leaves_every_analysis_result_current_and_stales_the_design():
    project = _frame_3d_with_elf_modal_and_rsa()
    assert set_seismic_criteria(project, r_factor_x=7.0).ok

    rows = _statuses(project)
    assert {k: rows[k]["status"] for k in ("MODAL", "RU", "RSX", "Dead", "EQ_X", "EQ_Y")} == dict.fromkeys(
        ("MODAL", "RU", "RSX", "Dead", "EQ_X", "EQ_Y"), "current")

    # The design keeps the criteria in its stamp (Chapter 18 reads them): stale. run_design refuses first the cases
    # whose parameters now differ from the criteria (the ELF patterns and RSX were filled with R = 8)
    assert stale_reasons(project, project.design_results["D"]) == ["model_changed"]
    refused = run_design(project, design_case_id="D2")
    assert not refused.ok and refused.error.error_type == "seismic_definition_differs"
    assert "R = 8 (criteria 7)" in refused.error.message

    # R back to 8: the definitions agree again and the design is current
    assert set_seismic_criteria(project, r_factor_x=8.0).ok
    assert {s["status"] for s in _statuses(project).values()} == {"current"}


def test_a_changed_rho_leaves_the_analysis_results_current():
    project = _frame_3d_with_elf_modal_and_rsa()
    assert set_seismic_criteria(project, redundancy_factor_x=1.3).ok
    assert _reasons(project, "MODAL", "RU", "RSX", "Dead") == dict.fromkeys(("MODAL", "RU", "RSX", "Dead"), [])


def test_a_2d_frame_without_elf_keeps_its_gravity_static_and_time_history_results_current():
    project = _frame_2d()
    assert set_seismic_criteria(project, **CRITERIA_2D).ok
    assert generate_load_combinations(project).ok
    assert run_analysis(project).ok
    assert run_time_history(project, mass_source="MS_ASCE7", analysis_case_id="TH", ground_motion=ACC, dt=DT, direction="x").ok
    keys = ("Dead", "Live", "TH")
    assert all(is_current(project, project.analysis_results[k]) for k in keys)

    assert set_seismic_criteria(project, r_factor=5.0, sds=0.8, redundancy_factor=1.3).ok
    assert _reasons(project, *keys) == dict.fromkeys(keys, [])
    assert {_statuses(project)[k]["status"] for k in keys} == {"current"}

    assert apply_seismic_loads(project, mass_source_id="MS_ASCE7", direction="x").ok
    # A new ELF pattern is a model change for every result; its mass source is a part of its own stamp only
    assert _reasons(project, "Dead", "TH") == {"Dead": ["model_changed"], "TH": ["model_changed"]}


def test_ad_hoc_elastic_rsa_does_not_read_criteria():
    project = _frame_2d()
    _elastic_rsa(project, "RU")
    _elastic_rsa(project, "RN")
    assert "RU_design" not in project.analysis_results
    assert set_seismic_criteria(project, **CRITERIA_2D).ok
    assert _reasons(project, "RU", "RN") == {"RU": [], "RN": []}
    _elastic_rsa(project, "RU")
    assert "RU_design" not in project.analysis_results and is_current(project, project.analysis_results["RU"])
