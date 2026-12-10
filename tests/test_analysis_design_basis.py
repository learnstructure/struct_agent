"""P11 and P12 of MCP_PLAN.md §3.3 (M2a): run_analysis validates the model itself, and run_design states the stiffness
basis and moment magnification of the analysis it designs from, warning for gross sections (ACI 318-25 §6.6.3.1.1)."""

from __future__ import annotations

import pytest
from struct_core import DistributedLoad, ObjectGroup

from struct_agent.tools import ToolResult
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import run_design
from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model


def _frame(dimension: str = "3d", bays: int = 1, **options):
    args = {"bays_x": bays, "bays_y": bays} if dimension == "3d" else {"num_bays": bays}
    project = create_frame_model(bay_width=6.0, num_stories=2, story_height=3.5, fc=27580.0, dimension=dimension,
                                 **args, **options).data["project"]
    gravity = {"tributary_width": 6.0} if dimension == "2d" else {}
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5, **gravity).ok
    assert generate_load_combinations(project).ok
    return project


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


def test_issues_are_read_by_analysis_type_and_unknown_issues_refuse():
    from struct_agent.validation.model import analysis_issues

    def validation(kind: str, subject: str) -> ToolResult:
        return ToolResult.success("validate_model", {"issues": [{"kind": kind, "objects": [[subject, "x"]],
                                                                  "message": "m"}]})

    # a mass source naming a missing load case: read by the modal analysis only
    assert analysis_issues(validation("missing_reference", "mass_source"), "static") == (
        [], [{"kind": "missing_reference", "objects": [["mass_source", "x"]], "message": "m"}])
    assert len(analysis_issues(validation("missing_reference", "mass_source"), "modal")[0]) == 1
    # an issue outside the closed mapping refuses every analysis (rule 13)
    for analysis_type in ("static", "modal", "response_spectrum"):
        assert len(analysis_issues(validation("duplicate_id", "unclassified_kind"), analysis_type)[0]) == 1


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
    assert "cracked_sections=true" in warning


def test_design_from_cracked_sections_has_no_warning():
    project = _frame()
    assert run_analysis(project, analysis_case_id="S", cracked_sections=True).ok
    result = run_design(project, design_case_id="D", analysis_case_id="S")
    assert result.ok and "warnings" not in result.data
    assert result.data["analysis_basis"]["stiffness_basis"] == "cracked"


def test_design_states_moment_magnification_of_a_second_order_envelope():
    """The envelope of a second-order analysis carries the magnified forces of its combinations (ACI 318-25 §6.6.4).
    The center column of a symmetric 2 x 2 bay frame has almost no end moment under gravity, so its design moment is
    delta x M2,min (§6.6.4.5.4) and differs from the first-order one: the combinations are magnified."""
    project = _frame(bays=2)
    assert run_analysis(project, analysis_case_id="S", cracked_sections=True, second_order=True).ok
    combos = [c.id for c in project.model.load_combinations]
    assert any(project.analysis_results[c].moment_magnified for c in combos)
    result = run_design(project, design_case_id="D", analysis_case_id="S")
    assert result.ok and result.data["analysis_basis"]["moment_magnified"] is True
