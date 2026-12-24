"""D27 S3a on the reviewer frame: the tools fill the seismic parameters of each definition from
Project.seismic_criteria and report it, run_design refuses a combination with a differing case, drift uses the
case's own C_d, and staleness follows the definitions, not the criteria (decisions 2 and 3).

The names are imported inside each test, so that every test runs (and fails) on its own against an archive
without them."""

import pytest


def _ok(result):
    assert result.ok, result.error
    return result


def _frame(elf: bool, run: bool = True):
    from struct_agent import (
        apply_aci_stiffness_modifiers, apply_gravity_loads, apply_seismic_loads, create_frame_model,
        define_mass_source, define_modal_analysis, define_response_spectrum_analysis,
        define_response_spectrum_function, generate_load_combinations, run_analysis, set_seismic_criteria,
    )
    from struct_agent.tools.dynamics import run_response_spectrum

    p = _ok(create_frame_model(fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5, num_stories=2,
                               story_height=3.5, dimension="3d", slab_type="concrete_slab")).data["project"]
    _ok(apply_gravity_loads(p, occupancy="office", superimposed_dead=4.0))
    _ok(apply_aci_stiffness_modifiers(p, mode="aci_cracked"))
    _ok(set_seismic_criteria(p, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0))
    _ok(define_mass_source(p, name="MS1", include_element_mass=True,
                           factors={"Dead": 1.0, "Superimposed Dead": 1.0}))
    _ok(define_modal_analysis(p, "MODAL", num_modes=12, mass_source_id="MS1"))
    if elf:
        for direction in ("x", "y"):
            _ok(apply_seismic_loads(p, direction=direction, mass_source_id="MS1"))
    else:
        _ok(define_response_spectrum_function(p, "ASCE7", "asce7_22_two_period"))
        _ok(define_response_spectrum_analysis(p, "RSX", "x", "ASCE7", modal_case_id="MODAL"))
        _ok(define_response_spectrum_analysis(p, "RSY", "y", "ASCE7", modal_case_id="MODAL", paired_case_id="RSX"))
    _ok(generate_load_combinations(p, standard="ACI318_LRFD", orthogonal_seismic=True))
    if run:
        _ok(run_analysis(p))
        if not elf:
            _ok(run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY"))
    return p


def test_tools_fill_the_definitions_from_the_criteria_and_report_it():
    from struct_agent import define_response_spectrum_analysis, define_response_spectrum_function
    from struct_core import seismic_definition_differences

    p = _frame(elf=False, run=False)
    fn = _ok(define_response_spectrum_function(p, "ASCE7", "asce7_22_two_period")).data
    assert (fn["sds"], fn["sd1"], fn["tl"]) == (0.6, 0.4, None)
    assert fn["parameters"]["filled_from_criteria"] == {"sds": 0.6, "sd1": 0.4, "tl": None}
    assert any("filled from Project.seismic_criteria" in m for m in fn["messages"])
    case = _ok(define_response_spectrum_analysis(p, "RSX", "x", "ASCE7", modal_case_id="MODAL")).data
    assert case["design"]["r_factor"] == 8.0 and case["design"]["cd"] == 5.5
    assert set(case["design_parameters"]["filled_from_criteria"]) == set(case["design"])
    assert seismic_definition_differences(p) == []

    # An explicit value is kept and then appears in the differences list
    kept = _ok(define_response_spectrum_analysis(p, "RSX", "x", "ASCE7", modal_case_id="MODAL", design={"cd": 6.0}))
    assert kept.data["design"]["cd"] == 6.0 and kept.data["design_parameters"]["explicit"] == {"cd": 6.0}
    rows = seismic_definition_differences(p)
    assert [(r.definition_id, r.field, r.definition_value, r.criteria_value) for r in rows] == [
        ("RSX", "cd", 6.0, 5.5)]

    # Without criteria the mapping refuses, naming the field; a user function needs points and its damping
    p.seismic_criteria = None
    refused = define_response_spectrum_function(p, "ASCE7B", "asce7_22_two_period")
    assert not refused.ok and "Project.seismic_criteria is not set" in refused.error.message
    user = _ok(define_response_spectrum_function(p, "U", "user", points=[[0.0, 1.0], [2.0, 0.5]], damping_ratio=0.05))
    assert user.data["n_points"] == 2
    elastic = _ok(define_response_spectrum_analysis(p, "RSU", "x", "U", modal_case_id="MODAL"))
    assert elastic.data["design"] is None


def test_elf_tool_keeps_an_explicit_parameter_and_the_model_check_lists_it():
    from struct_agent import apply_seismic_loads
    from struct_agent.model_check.seismic_definitions import check_mc11

    p = _frame(elf=True, run=False)
    res = _ok(apply_seismic_loads(p, direction="x", mass_source_id="MS1", parameters={"cd": 6.0}))
    params = res.data["seismic_parameters"]["EQ_X"]
    assert params["cd"] == 6.0 and params["explicit"] == {"cd": 6.0} and "cd" not in params["filled_from_criteria"]
    assert any("filled from Project.seismic_criteria" in m for m in res.data["messages"])
    findings, _ = check_mc11(p, None)
    assert [(f.objects, f.severity) for f in findings] == [([("load_pattern", "EQ_X")], "warning")]
    assert "cd = 6.0 (criteria systems.x.cd = 5.5)" in findings[0].message


def test_run_design_refuses_a_combination_with_a_differing_case_and_passes_when_it_matches():
    from struct_agent import define_response_spectrum_analysis, run_design
    from struct_agent.tools.dynamics import run_response_spectrum

    p = _frame(elf=False)
    _ok(define_response_spectrum_analysis(p, "RSY", "y", "ASCE7", modal_case_id="MODAL", design={"cd": 6.0}))
    refused = run_design(p, design_case_id="D")
    assert not refused.ok and refused.error.error_type == "seismic_definition_differs"
    assert "RSY: C_d = 6 (criteria 5.5)" in refused.error.message and "RSX" not in refused.error.message
    _ok(define_response_spectrum_analysis(p, "RSY", "y", "ASCE7", modal_case_id="MODAL"))
    _ok(run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY"))
    _ok(run_design(p, design_case_id="D"))


def test_drift_of_an_elf_case_uses_its_own_c_d():
    """Change C_d on the ELF pattern only (the criteria keep 5.5): its design drift changes in proportion."""
    from struct_agent import run_analysis

    p = _frame(elf=True)
    before = {(r.story, r.direction): r.design_drift for r in p.analysis_results["EQ_X"].drift_stability.rows}
    lp = next(lp for lp in p.model.load_patterns if lp.id == "EQ_X")
    inputs = lp.elf_record.inputs
    lp.elf_record = lp.elf_record.model_copy(update={"inputs": inputs.model_copy(
        update={"parameters": inputs.parameters.model_copy(update={"cd": 6.6})})})
    assert p.seismic_criteria.systems["x"].cd == 5.5
    _ok(run_analysis(p))
    after = {(r.story, r.direction): r.design_drift for r in p.analysis_results["EQ_X"].drift_stability.rows}
    assert after.keys() == before.keys() and before
    for key in before:
        assert after[key] == pytest.approx(before[key] * 6.6 / 5.5, rel=1e-12)
    y_rows = p.analysis_results["EQ_Y"].drift_stability.rows
    assert all("Cd=5.5" in c.messages[0] for c in p.analysis_results["EQ_Y"].code_checks if c.limit_state == "story_drift")
    assert y_rows


def test_criteria_changes_leave_results_current_and_a_definition_change_stales_only_its_case():
    from struct_agent import set_seismic_criteria
    from struct_agent.tools.model_state import is_current, stale_reasons

    p = _frame(elf=True)
    keys = list(p.analysis_results)
    _ok(set_seismic_criteria(p, sds=0.9, sd1=0.5, s1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0))
    assert all(is_current(p, p.analysis_results[k]) for k in keys)

    lp = next(lp for lp in p.model.load_patterns if lp.id == "EQ_X")
    inputs = lp.elf_record.inputs
    lp.elf_record = lp.elf_record.model_copy(update={"inputs": inputs.model_copy(
        update={"parameters": inputs.parameters.model_copy(update={"r_factor": 7.0})})})
    stale = sorted(k for k in keys if not is_current(p, p.analysis_results[k]))
    assert stale == ["EQ_X", "EQ_X_ECC_NEGY", "EQ_X_ECC_POSY"]
    assert stale_reasons(p, p.analysis_results["EQ_X"]) == ["case_definition_changed"]
