"""P11 and P12 of MCP_PLAN.md §3.3 (M2a): every analysis path (run_analysis, run_response_spectrum, run_time_history,
and the rerun of verify_with_csi) validates the model itself, once, and run_design states the stiffness basis and moment magnification of the analysis
it designs from, warning for gross sections (ACI 318-25 §6.6.3.1.1)."""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import pytest
from struct_core import DistributedLoad, ObjectGroup

from struct_agent.tools import ToolResult
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import run_design
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _frame(dimension: str = "3d", bays: int = 1, **options):
    args = {"bays_x": bays, "bays_y": bays} if dimension == "3d" else {"num_bays": bays}
    project = create_frame_model(bay_width=6.0, num_stories=2, story_height=3.5, fc=27580.0, dimension=dimension,
                                 **args, **options).data["project"]
    gravity = {"tributary_width": 6.0} if dimension == "2d" else {}
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5, **gravity).ok
    assert generate_load_combinations(project).ok
    return project


def _seismic(project):
    assert set_seismic_criteria(project, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    return project


def _dynamic(tool: str, project):
    """The response spectrum (design spectrum, with the gravity cases of its design envelope) or the time history
    (El Centro, x) of ``project``, called directly."""
    if tool == "run_response_spectrum":
        return run_response_spectrum(_seismic(project), analysis_case_id="DYN", spectrum="design")
    return run_time_history(project, analysis_case_id="DYN", ground_motion="elcentro")


def _count_validations(monkeypatch) -> list:
    """The calls of struct_core's model validation through validate_model (one per model check)."""
    from struct_agent.validation import model as validation

    calls = []
    original = validation.validate_project_issues
    monkeypatch.setattr(validation, "validate_project_issues", lambda project: calls.append(1) or original(project))
    return calls


# ---------------------------------------------------------------------------------------------------------------- P11
def test_an_error_in_what_the_analysis_reads_refuses_it_with_the_validation_messages():
    project = _frame()
    project.model.load_cases[0].element_loads.append(DistributedLoad(element_id="NOPE", wz=-1.0))
    result = run_analysis(project, analysis_case_id="S")
    assert not result.ok and result.error.error_type == "invalid_model"
    expected = f"Distributed load in Load Case '{project.model.load_cases[0].id}' references missing element_id 'NOPE'"
    assert expected in result.error.possible_causes
    assert [(i["kind"], i["objects"][0][0]) for i in result.data["validation_errors"]] == [
        ("missing_reference", "load_pattern")]
    assert "S" not in project.analysis_results


@pytest.mark.parametrize("dimension", ["3d", "2d"])
def test_an_error_the_analysis_does_not_read_is_a_warning(dimension):
    """A group naming a missing joint does not change an analysis: it is reported and the model is analysed (fem2d
    refused it before, through its own validation; fem3d ignored it silently)."""
    project = _frame(dimension)
    valid = run_analysis(project, analysis_case_id="VALID")
    assert valid.ok and "warnings" not in valid.data
    project.model.groups.append(ObjectGroup(id="G1", node_ids=["NOPE"]))
    result = run_analysis(project, analysis_case_id="S")
    assert result.ok, result.error
    assert result.data["warnings"] == [
        "validate_model: Group 'G1' references missing node(s) 'NOPE' (not read by a static analysis)"]


def test_a_missing_reinforcement_material_warns_and_a_missing_material_refuses():
    """Both issues name the section and a material: the section's own material (its E) is read, its reinforcement
    is a design input."""
    project = _frame()
    section = project.model.sections[0]
    section.rebar_material_id = "NO_BARS"
    result = run_analysis(project, analysis_case_id="S")
    assert result.ok and result.data["warnings"] == [
        f"validate_model: Section '{section.id}' references missing rebar_material_id 'NO_BARS' (not read by a "
        "static analysis)"]
    section.material_id = "NO_CONCRETE"
    refused = run_analysis(project, analysis_case_id="S2")
    assert not refused.ok and refused.error.error_type == "invalid_model"
    assert f"Section '{section.id}' references missing material_id 'NO_CONCRETE'" in refused.error.possible_causes


def test_mass_on_a_dof_without_stiffness_warns_also_in_a_modal_analysis():
    """An unconnected joint of a rigid diaphragm has no stiffness on UZ, RX, RY: fem3d drops their added mass, so the
    modes are those of the model without it (tests/test_equal_mass_baseline.py; user's decision, 9 December 2026)."""
    from struct_core import Node

    project = _frame(slab_type="concrete_slab")
    diaphragm = project.model.diaphragms[0]
    level = next(n for n in project.model.nodes if n.id == diaphragm.node_ids[0]).z
    project.model.nodes.append(Node(id="CM", x=3.0, y=3.0, z=level))
    project.model.nodes[-1].added_mass.ux = project.model.nodes[-1].added_mass.uz = 1.0
    diaphragm.node_ids.append("CM")
    result = run_analysis(project, analysis_case_id="M", analysis_type="modal", num_modes=2)
    assert result.ok, result.error
    (warning,) = result.data["warnings"]
    assert warning.startswith("validate_model: Node 'CM' is an unconnected joint of rigid diaphragm")


@pytest.mark.parametrize("tool", ["run_response_spectrum", "run_time_history"])
def test_an_invalid_3d_model_is_refused_by_the_dynamic_tools(tool):
    """fem3d does not validate: before, both tools analysed a load on a missing frame without a word."""
    project = _frame()
    project.model.load_cases[0].element_loads.append(DistributedLoad(element_id="NOPE", wz=-1.0))
    result = _dynamic(tool, project)
    assert not result.ok and result.error.error_type == "invalid_model" and result.tool == tool
    expected = f"Distributed load in Load Case '{project.model.load_cases[0].id}' references missing element_id 'NOPE'"
    assert expected in result.error.possible_causes and "DYN" not in project.analysis_results


@pytest.mark.parametrize("tool, analysis", [("run_response_spectrum", "response spectrum"),
                                            ("run_time_history", "time history")])
def test_a_2d_model_whose_only_issue_the_dynamic_analysis_does_not_read_is_analysed_and_warned(tool, analysis):
    """fem2d refused it before, through its own validation. The warning is reported once: the gravity cases of the
    response spectrum design envelope run under the tool's check, not under a check of their own."""
    project = _frame("2d")
    project.model.groups.append(ObjectGroup(id="G1", node_ids=["NOPE"]))
    result = _dynamic(tool, project)
    assert result.ok, result.error
    assert result.data["warnings"] == [
        f"validate_model: Group 'G1' references missing node(s) 'NOPE' (not read by a {analysis} analysis)"]


def test_an_unknown_analysis_type_is_refused_before_the_model_check(monkeypatch):
    project = _frame()
    project.model.groups.append(ObjectGroup(id="G1", node_ids=["NOPE"]))
    calls = _count_validations(monkeypatch)
    result = run_analysis(project, analysis_case_id="S", analysis_type="buckling")
    assert not result.ok and result.error.error_type == "unsupported_analysis_type"
    assert calls == [] and "warnings" not in (result.data or {})


@pytest.mark.parametrize("analysis_type", ["response_spectrum", "rsa"])
def test_run_analysis_refuses_a_response_spectrum_and_names_its_tool(analysis_type):
    """run_analysis takes 'static' and 'modal' (its schema); a response spectrum has one input path,
    run_response_spectrum, whose options (second_order, ...) a handover dropped."""
    project = _seismic(_frame())
    result = run_analysis(project, analysis_case_id="R", analysis_type=analysis_type)
    assert not result.ok and result.error.error_type == "unsupported_analysis_type"
    assert "Use 'static' or 'modal'" in result.error.message and "run_response_spectrum" in result.error.message
    assert "R" not in project.analysis_results
    other = run_analysis(project, analysis_case_id="B", analysis_type="buckling")
    assert other.error.message == "Analysis type 'buckling' is not supported. Use 'static' or 'modal'."


def test_a_response_spectrum_checks_the_model_once(monkeypatch):
    """The gravity cases of the response spectrum design envelope (dead and live) run under the tool's check, not
    under one of their own."""
    project = _seismic(_frame())
    calls = _count_validations(monkeypatch)
    result = run_response_spectrum(project, analysis_case_id="R", spectrum="design")
    assert result.ok, result.error
    assert result.data["design_case_id"] == "R_design" and len(calls) == 1


def test_verify_with_csi_checks_the_model_before_it_reruns_the_analysis(monkeypatch):
    """With no stored results verify_with_csi reruns the ecosystem analysis (struct_link, fem3d, no validation): the
    model check refuses an invalid model before the rerun and before SAP2000 starts. A program start is recorded
    and refused here, so no SAP2000 is needed."""
    from struct_link.backends.csi import live_session

    from struct_agent.tools.link import verify_with_csi

    started = []

    def no_program(*args, **kwargs):
        started.append(args)
        raise RuntimeError("a CSI program would start")

    for name in ("start", "attach", "_helper"):
        monkeypatch.setattr(live_session.CsiLiveSession, name, no_program)
    project = _frame()
    project.model.load_cases[0].element_loads.append(DistributedLoad(element_id="NOPE", wz=-1.0))
    assert not project.analysis_results
    result = verify_with_csi(project, program="sap2000")
    assert not result.ok and result.error.error_type == "invalid_model" and result.tool == "verify_with_csi"
    expected = f"Distributed load in Load Case '{project.model.load_cases[0].id}' references missing element_id 'NOPE'"
    assert expected in result.error.possible_causes and started == []


def test_the_validated_analysis_has_no_parameter_defaults():
    """run_analysis owns the defaults of its parameters; analyse_validated_model takes every value from its caller, so
    a default lives in one place (rule 2)."""
    import inspect

    from struct_agent.tools.analysis import analyse_validated_model

    params = list(inspect.signature(analyse_validated_model).parameters.values())[1:]  # after project
    assert {p.name for p in params} == set(inspect.signature(run_analysis).parameters) - {"project"} | {"warnings"}
    assert [p.name for p in params if p.kind is not p.KEYWORD_ONLY or p.default is not p.empty] == []


def test_issues_are_read_by_analysis_type_and_unknown_issues_refuse():
    from struct_agent.validation.model import analysis_issues

    def validation(kind: str, subject: str) -> ToolResult:
        return ToolResult.success("validate_model", {"issues": [{"kind": kind, "objects": [[subject, "x"]],
                                                                  "message": "m"}]})

    # a mass source naming a missing load case: read by the modal analysis only
    assert analysis_issues(validation("missing_reference", "mass_source"), "static") == (
        [], [{"kind": "missing_reference", "objects": [["mass_source", "x"]], "message": "m"}])
    assert len(analysis_issues(validation("missing_reference", "mass_source"), "modal")[0]) == 1
    # a time history reads the mass source and no load combination
    assert len(analysis_issues(validation("missing_reference", "mass_source"), "time_history")[0]) == 1
    assert len(analysis_issues(validation("missing_reference", "combination"), "time_history")[1]) == 1
    # an issue outside the closed mapping refuses every analysis (rule 13)
    for analysis_type in ("static", "modal", "response_spectrum", "time_history"):
        assert len(analysis_issues(validation("duplicate_id", "unclassified_kind"), analysis_type)[0]) == 1
    with pytest.raises(ValueError, match="analysis_type"):
        analysis_issues(validation("duplicate_id", "joint"), "buckling")


# ---------------------------------------------------------------------------------------------------------------- P12
def test_design_from_gross_sections_warns_with_the_clause():
    project = _frame()
    assert run_analysis(project, analysis_case_id="S").ok
    result = run_design(project, design_case_id="D", analysis_case_id="S")
    assert result.ok
    assert result.data["analysis_basis"] == {"analysis_case_id": "S", "stiffness_basis": "gross",
                                             "moment_magnified": False}
    (warning,) = result.data["warnings"]
    assert "ACI 318-25 §6.6.3.1.1" in warning and "unless a more rigorous analysis is used" in warning
    assert "apply_aci_stiffness_modifiers" in warning


def test_design_from_cracked_model_has_no_warning():
    project = _frame()
    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    assert run_analysis(project, analysis_case_id="S").ok
    result = run_design(project, design_case_id="D", analysis_case_id="S")
    assert result.ok and "warnings" not in result.data
    assert result.data["analysis_basis"]["stiffness_basis"] == "cracked"


def test_design_states_moment_magnification_of_a_second_order_envelope():
    """The envelope of a second-order analysis carries the magnified forces of its combinations (ACI 318-25 §6.6.4).
    The center column of a symmetric 2 x 2 bay frame has almost no end moment under gravity, so its design moment is
    delta x M2,min (§6.6.4.5.4) and differs from the first-order one: the combinations are magnified."""
    project = _frame(bays=2)
    assert apply_aci_stiffness_modifiers(project, mode="aci_cracked").ok
    assert run_analysis(project, analysis_case_id="S", second_order=True).ok
    combos = [c.id for c in project.model.load_combinations]
    assert any(project.analysis_results[c].moment_magnified for c in combos)
    result = run_design(project, design_case_id="D", analysis_case_id="S")
    assert result.ok and result.data["analysis_basis"]["moment_magnified"] is True
