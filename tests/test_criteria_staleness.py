"""A change of Project.seismic_criteria stales exactly the results that read the criteria (studio plan C14).

Before C14 the criteria were part of the stamp every analysis result shares (``model_state.model_fingerprint``): a
change of R made every result stale as "the model changed", modal ones included, although a rerun gives the same
periods (found by the Phase 3 chain test, M6). The criteria are now a named part of the case stamp of the runs that
read them, with their own reason: a static run of a model with struct_load ELF patterns (``recompute_generated_loads``
recomputes their story forces), a design-level response spectrum run (D14, §12.9.1.4), and an elastic response
spectrum run with a design envelope (the combination values only: S_DS, SDC, E_v, rho). A modal or time history run,
and a static run without ELF patterns, read none of them. Design results keep the criteria in their stamp.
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

CRITERIA_REASON = "seismic_criteria_changed"
USER_SPECTRUM = [(0.0, 0.4), (0.5, 0.4), (1.0, 0.2), (3.0, 0.07)]  # Sa in g, elastic
DT = 0.02
ACC = [0.05 * math.sin(2.0 * math.pi * i * DT) for i in range(50)]
CRITERIA_2D = dict(sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0)


def _statuses(project):
    return {r["case_id"]: r for r in analysis_case_statuses(project).data["rows"]}


def _reasons(project, *keys):
    return {k: stale_reasons(project, project.analysis_results[k]) for k in keys}


def _elastic_rsa(project, case_id, **kw):
    res = run_response_spectrum(project, analysis_case_id=case_id, spectrum="user", spectrum_curve=USER_SPECTRUM,
                                direction="x", **kw)
    assert res.ok, res.error
    assert res.data["design_level"] is False and res.data["elf_scaling"]["applied"] is False  # elastic, unscaled
    return res


def _frame_3d_with_elf_modal_and_rsa():
    """The 3D frame with ELF patterns in X and Y, combinations, the stored modal case MODAL, the stored design-level
    RSA case RSX on MODAL, an elastic user-spectrum RSA RU on MODAL (with its design envelope), a static run S, and
    a design of S."""
    project = _frame_3d()
    assert apply_seismic_loads(project, direction="both").ok
    assert generate_load_combinations(project).ok
    assert define_modal_analysis(project, "MODAL", num_modes=6).ok
    assert define_response_spectrum_analysis(project, "RSX", "x", "design", modal_case_id="MODAL").ok
    assert run_analysis(project, analysis_case_id="S").ok
    assert run_analysis(project, analysis_case_id="MODAL", analysis_type="modal").ok
    rsx = run_response_spectrum(project, analysis_case_id="RSX")
    assert rsx.ok and rsx.data["design_level"] is True and rsx.data["elf_scaling"]["applied"] is True
    _elastic_rsa(project, "RU", modal_case_id="MODAL")
    assert "RU_design" in project.analysis_results
    assert run_design(project, design_case_id="D", analysis_case_id="S").ok
    assert {s["status"] for s in _statuses(project).values()} == {"current"}
    return project


def test_a_changed_r_stales_the_elf_static_and_design_level_rsa_results_and_leaves_modal_current():
    project = _frame_3d_with_elf_modal_and_rsa()
    static_keys = ("S", "Dead", "EQ_X", "EQ_Y")
    assert set_seismic_criteria(project, r_factor_x=7.0).ok

    rows = _statuses(project)
    # The elastic RU: its combinations read rho, S_DS, the SDC, and E_v, not R. RU_design shares its row with the
    # dynamic_envelope alias (ROADMAP.md §2), so its stamp is checked directly.
    assert (rows["MODAL"]["status"], rows["RU"]["status"]) == ("current", "current")
    assert _reasons(project, "MODAL", "RU", "RU_design") == {"MODAL": [], "RU": [], "RU_design": []}
    for key in (*static_keys, "RSX"):
        assert (rows[key]["status"], rows[key]["reason_codes"], rows[key]["reason"]) == (
            "stale", [CRITERIA_REASON], "the seismic criteria changed"), key
    assert stale_reasons(project, project.analysis_results["RSX_design"]) == [CRITERIA_REASON]

    # The design keeps the criteria in its stamp (Chapter 18 reads them): stale, and run_design refuses S
    assert stale_reasons(project, project.design_results["D"]) == ["model_changed"]
    refused = run_design(project, design_case_id="D2", analysis_case_id="S")
    assert not refused.ok and "before the latest change" in refused.error.message

    # R back to 8 (now stated by the user, not read from Table 12.2-1): every analysis result is current again, since
    # no analysis reads where a value came from (SeismicCriteria.sources)
    assert set_seismic_criteria(project, r_factor_x=8.0).ok
    assert project.seismic_criteria.sources["systems.x.r_factor"].kind == "user"
    assert {s["status"] for s in _statuses(project).values()} == {"current"}


def test_a_changed_rho_stales_an_elastic_rsa_with_a_design_envelope_and_leaves_modal_current():
    project = _frame_3d_with_elf_modal_and_rsa()
    assert set_seismic_criteria(project, redundancy_factor_x=1.3).ok
    assert _reasons(project, "MODAL", "RU", "RU_design", "RSX", "S") == {
        "MODAL": [], "RU": [CRITERIA_REASON], "RU_design": [CRITERIA_REASON], "RSX": [CRITERIA_REASON],
        "S": [CRITERIA_REASON]}


def test_a_2d_frame_without_elf_keeps_its_gravity_static_and_time_history_results_current():
    project = _frame_2d()
    assert set_seismic_criteria(project, **CRITERIA_2D).ok
    assert generate_load_combinations(project).ok
    assert run_analysis(project, analysis_case_id="S").ok
    assert run_time_history(project, analysis_case_id="TH", ground_motion=ACC, dt=DT, direction="x").ok
    keys = ("S", "Dead", "Live", "TH")
    assert all(is_current(project, project.analysis_results[k]) for k in keys)

    assert set_seismic_criteria(project, r_factor=5.0, sds=0.8, redundancy_factor=1.3).ok
    assert _reasons(project, *keys) == dict.fromkeys(keys, [])
    assert {_statuses(project)[k]["status"] for k in keys} == {"current"}

    # ELF patterns added later: the static run now reads the criteria, but the reason is the changed model, and for
    # the static run the mass source its new ELF pattern reads (the active one, D17); not the criteria
    assert apply_seismic_loads(project, direction="x").ok
    assert _reasons(project, "S", "TH") == {"S": ["model_changed", "mass_source_changed"], "TH": ["model_changed"]}


def test_an_elastic_rsa_reads_the_absence_of_criteria_only_when_it_builds_a_design_envelope():
    """Without criteria an elastic run builds no design envelope; setting them stales it, since a rerun builds one.
    A run without a design envelope reads none of the criteria."""
    project = _frame_2d()
    _elastic_rsa(project, "RU")
    _elastic_rsa(project, "RN", envelope_to_design=False)
    assert "RU_design" not in project.analysis_results
    assert set_seismic_criteria(project, **CRITERIA_2D).ok
    assert _reasons(project, "RU", "RN") == {"RU": [CRITERIA_REASON], "RN": []}
    _elastic_rsa(project, "RU")
    assert "RU_design" in project.analysis_results and is_current(project, project.analysis_results["RU"])


def _as_saved_before_c14(project, result):
    """``result`` as a file saved before C14 holds it: the criteria in its shared stamp (the recipe before C14), no
    criteria part in its case stamp."""
    criteria = project.seismic_criteria
    shared = hashlib.sha1("\x1f".join((
        project.model.model_dump_json(exclude=model_state._SHARED_EXCLUDE),
        "" if criteria is None else criteria.model_dump_json(),
        str(project.metadata.units),
    )).encode("utf-8")).hexdigest()
    parts = [p for p in result.case_fingerprint.split(";") if not p.startswith(("criteria=", "combination_criteria="))]
    return AnalysisResult.model_validate(
        result.model_dump() | {"model_fingerprint": shared, "case_fingerprint": ";".join(parts)})


def test_a_result_stamped_before_c14_is_stale_until_it_is_run_again():
    """Its stamp cannot be compared with the new recipe, whatever changed since: stale with its own reason (never
    current, and never 'the model changed'), refused by run_design, and current after a rerun."""
    project = _frame_2d()
    assert set_seismic_criteria(project, **CRITERIA_2D).ok
    assert generate_load_combinations(project).ok
    assert run_analysis(project, analysis_case_id="S").ok
    project.analysis_results["OLD"] = _as_saved_before_c14(project, project.analysis_results["S"])
    assert stale_reasons(project, project.analysis_results["OLD"]) == ["computed_before_criteria_staleness"]
    row = _statuses(project)["OLD"]
    assert (row["status"], row["reason"]) == ("stale", "computed before the seismic criteria had their own stamp; re-run")
    refused = run_design(project, design_case_id="D", analysis_case_id="OLD")
    assert not refused.ok and "before the latest change" in refused.error.message
    assert run_analysis(project, analysis_case_id="OLD").ok
    assert is_current(project, project.analysis_results["OLD"])
