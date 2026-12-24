"""C37b: the beam moments at the face of the support (ACI 318-25 §9.4.2.1), the column dimension along the beam proven
against the solver, and partitions left out of the deflection check."""

import json
from typing import get_args

import pytest

from aci318.adapters.beam_deflections import PARTITION_NOTE
from aci318.adapters.column_faces import ColumnFaces
from struct_agent import (
    apply_gravity_loads, create_frame_model, defaults, inspect_design_results, run_analysis, run_design,
    set_beam_support_moment, set_seismic_criteria,
)
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.mcp_server.output import encode_tool_result
from struct_agent.tools.model_state import design_fingerprint, is_current
from struct_core import (
    BeamElement, BeamSupportMoment, CombinationFactor, ConcreteMaterial, LoadCombination, LoadPattern, Node, PointLoad,
    Project, RectangularSection, StructuralModel, Support, convert_project_units,
)
from tests.test_c37 import E, _design, _metres, _ok, _project, _simple

KIP_IN = 0.1129848290276167   # kN-m
CB, CH = 0.30, 0.90           # column section b, h (m)


# --- Part A: the column dimension along the beam -----------------------------------------------------------------------

@pytest.mark.parametrize("dimension, roll, direction", [
    ("3D", 0.0, "x"), ("3D", 0.0, "y"), ("3D", 90.0, "x"), ("3D", 90.0, "y"), ("2D", 0.0, "x")])
def test_the_face_distance_is_half_the_dimension_that_the_solver_bends(dimension, roll, direction):
    """A cantilever column under a load along the beam: its deflection P L^3 / (3 E I) gives I = c d^3 / 12, where d is the
    dimension of the column along the load and c the other one."""
    height, load = 3.0, 100.0
    top = {"x": 0.0, "y": height} if dimension == "2D" else {"x": 0.0, "y": 0.0, "z": height}
    fixed = Support.fixed if dimension == "2D" else Support.fixed_3d
    model = StructuralModel(
        dimension=dimension, nodes=[Node(id=1, x=0.0, y=0.0), Node(id=2, **top)], supports=[fixed(1)],
        elements=[BeamElement(id="C", start_node=1, end_node=2, section_id="COL", roll_angle=roll,
                              include_shear_deformation=False)],
        materials=[ConcreteMaterial(id="C", E=E, fc=28000.0, unit_weight=0.0)],
        sections=[RectangularSection(id="COL", b=CB, h=CH, material_id="C")],
        load_patterns=[LoadPattern(id="P", load_type="other",
                                   point_loads=[PointLoad(node_id=2, **{f"f{direction}": load})])])
    project = Project(model=model, units="kN, m")
    _ok(run_analysis(project))
    moved = getattr(project.analysis_results["P"].node_results[2].displacement, f"u{direction}")
    inertia = load * height ** 3 / (3.0 * E * moved)
    unit = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0)}[direction]
    along = 2.0 * ColumnFaces(model, {"C": (CB, CH, None, False)}).support_moment_distance(2, unit)
    assert inertia == pytest.approx((CB * CH / along) * along ** 3 / 12.0, rel=1e-9)


def _set_column_section(project):
    section = project.model.section_of(next(e.id for e in project.model.elements if e.section_id == "COL"))
    section.b, section.h = CB, CH


def _frame(roll, dimension):
    """One bay with 0.3 x 0.9 m columns: beams of 6 m along X and, in 3D, of 5 m along Y."""
    if dimension == "2D":
        nodes = {"F0": (0, 0), "F1": (6, 0), "T0": (0, 3.5), "T1": (6, 3.5)}
        members, base = {"BX": ("T0", "T1")}, Support.fixed
    else:
        plan = ((0, 0), (6, 0), (0, 5), (6, 5))
        nodes = {f"{level}{i}": (*xy, z) for level, z in (("F", 0.0), ("T", 3.5)) for i, xy in enumerate(plan)}
        members, base = {"BX": ("T0", "T1"), "BX2": ("T2", "T3"), "BY": ("T0", "T2"), "BY2": ("T1", "T3")}, Support.fixed_3d
    beams, feet = list(members), [n for n in nodes if n.startswith("F")]
    members.update({f"C{n[1:]}": (n, f"T{n[1:]}", "COL", {"roll_angle": roll}) for n in feet})
    project = _project(nodes, members, [base(n) for n in feet],
                       {"dead": dict.fromkeys(beams, 20.0), "live": dict.fromkeys(beams, 12.0)}, dimension)
    _set_column_section(project)
    _ok(set_seismic_criteria(project, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf",
                              redundancy_factor=1.0))
    project.model.load_combinations = [LoadCombination(id="U", kind="strength", method="LRFD", factors=[
        CombinationFactor(case_id="DEAD", factor=1.2), CombinationFactor(case_id="LIVE", factor=1.6)])]
    _ok(run_analysis(project))
    return project


@pytest.mark.parametrize("dimension, roll, beam, length, face", [
    ("3D", 0.0, "BX", 6.0, CB / 2.0), ("3D", 0.0, "BY", 5.0, CH / 2.0), ("3D", 90.0, "BX", 6.0, CH / 2.0),
    ("3D", 90.0, "BY", 5.0, CB / 2.0), ("2D", 0.0, "BX", 6.0, CH / 2.0)])
def test_a_rectangular_column_sets_the_face_moment_and_the_clear_span(dimension, roll, beam, length, face):
    project = _frame(roll, dimension)
    _ok(set_beam_support_moment(project, "support_face"))
    _, design = _design(project)
    stations = [project.analysis_results[c].element_results[beam].forces for c in ("DEAD", "LIVE")]
    start, end = (1.2 * stations[0][i].M3 + 1.6 * stations[1][i].M3 for i in (0, -1))
    w, x = 1.2 * 20.0 + 1.6 * 12.0, face   # by hand: the end moments and the uniform load
    by_hand = start * (1.0 - x / length) + end * x / length + w * x * (length - x) / 2.0
    top = next(s for s in design.element_results[beam].beam_flexure if (s.location, s.face) == ("start", "top"))
    assert start < by_hand < 0.0
    assert _metres(top.joint_distance) == pytest.approx(face, rel=1e-9)
    assert top.mu * KIP_IN == pytest.approx(-by_hand, rel=1e-9)
    clear = next(c for c in design.element_results[beam].code_checks if c.clause == "ACI 318-25 §18.6.2.1(a)")
    assert _metres(clear.capacity) == pytest.approx(length - 2.0 * face, rel=1e-9)


def test_the_clear_projection_of_a_cantilever_uses_the_dimension_along_it():
    nodes = {1: (0.0, 0.0, 0.0), 2: (0.0, 0.0, 3.0), "X": (2.0, 0.0, 3.0), "Y": (0.0, 2.0, 3.0)}
    project = _project(nodes, {"C": (1, 2, "COL"), "OX": (2, "X"), "OY": (2, "Y")}, [Support.fixed_3d(1)],
                       {"dead": {"OX": 3.0, "OY": 3.0}, "live": {"OX": 5.0, "OY": 5.0}}, "3D")
    _set_column_section(project)
    _, design = _design(project, "not_attached")
    for beam, dimension in (("OX", CB), ("OY", CH)):
        assert _metres(design.element_results[beam].deflection.span) == pytest.approx(2.0 * (2.0 - dimension / 2.0))


# --- Part B: the option ------------------------------------------------------------------------------------------------

def test_the_default_is_reported_and_never_stored():
    project = _frame(0.0, "2D")
    result, design = _design(project)
    default = defaults.BEAM_SUPPORT_MOMENT
    assert default.value == "joint_center" and project.design_preferences.beam_support_moment is None
    reported = result.data["beam_support_moment"]
    assert reported["option"] == "joint_center" and [d["name"] for d in reported["defaults_applied"]] == [default.name]
    assert design.inputs.beam_support_moment == "joint_center"
    assert default.name in {d.name for d in design.inputs.defaults_applied}
    _ok(set_beam_support_moment(project, "joint_center"))
    result, design = _design(project)
    assert result.data["beam_support_moment"] == {"option": "joint_center", "defaults_applied": []}
    assert default.name not in {d.name for d in design.inputs.defaults_applied}


def test_a_change_makes_the_design_stale_and_not_the_analysis():
    project = _frame(0.0, "2D")
    _, design = _design(project)
    before = design_fingerprint(project)
    assert design.model_fingerprint == before
    changed = _ok(set_beam_support_moment(project, "support_face"))
    assert changed.data == {"beam_support_moment": "support_face", "previous": None}
    assert design_fingerprint(project) != before and all(is_current(project, r) for r in project.analysis_results.values())
    _ok(set_beam_support_moment(project, None))
    assert design_fingerprint(project) == before


def test_another_option_is_refused():
    project = _frame(0.0, "2D")
    refused = set_beam_support_moment(project, "face")
    assert not refused.ok and refused.error.error_type == "invalid_input" and "support_face" in refused.error.message
    assert project.design_preferences.beam_support_moment is None
    assert set_beam_support_moment(None, "support_face").error.error_type == "missing_input"


def test_the_design_and_its_inspection_report_the_section_of_every_support_moment():
    project = _frame(0.0, "2D")
    _ok(set_beam_support_moment(project, "support_face"))
    _, design = _design(project)
    assert any("between the faces of their supports (ACI 318-25 §9.4.2.1)" in n for n in design.notes)
    inspected = _ok(inspect_design_results(project, "D"))
    assert inspected.data["beam_support_moment"] == "support_face"
    columns, rows = inspected.data["flexure_columns"], inspected.data["elements"]["BX"]["flexure"]
    distances = [dict(zip(columns, row, strict=True))["joint_distance"] for row in rows]
    assert {round(_metres(d), 3) for d in distances if d is not None} == {0.45}
    encoded, _ = encode_tool_result(inspected, [])
    assert encoded["data"]["elements"]["BX"]["flexure"] == json.loads(json.dumps(rows))


def test_shear_and_columns_do_not_use_the_option():
    designs = {}
    for option in get_args(BeamSupportMoment):
        project = _frame(0.0, "3D")
        _ok(set_beam_support_moment(project, option))
        designs[option] = _design(project)[1].element_results
    center, face = designs["joint_center"], designs["support_face"]
    for beam in ("BX", "BY"):
        assert face[beam].shear.vu == center[beam].shear.vu
        near, far = (next(s for s in results[beam].beam_flexure if (s.location, s.face) == ("start", "top"))
                     for results in (face, center))
        assert near.mu < far.mu
        for one, two in zip(center[beam].deflection.checks[0].levels, face[beam].deflection.checks[0].levels, strict=True):
            assert one.ma == two.ma
    assert face["C0"].flexure.mu == center["C0"].flexure.mu


@pytest.mark.parametrize("option", get_args(BeamSupportMoment))
def test_the_ratios_do_not_depend_on_the_units(option):
    project = _ok(create_frame_model(fc=30000.0, num_bays=2, bay_width=8.0, num_stories=1, story_height=3.5, dimension="2d",
                                     beam_b=0.35, beam_h=0.6, col_b=0.4, col_h=0.7)).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=4.0, tributary_width=4.0))
    _ok(set_beam_support_moment(project, option))
    customary_project = convert_project_units(project, "kip, ft", in_place=False)
    (_, metric), (_, customary) = _design(project), _design(customary_project)
    compared = 0
    for element, result in metric.element_results.items():
        if result.member_type not in ("beam", "column"):
            continue   # footing plan sizes are rounded in the units of the model
        other = customary.element_results[element]
        assert other.governing_dcr == pytest.approx(result.governing_dcr, rel=1e-9)
        for one, two in zip(result.beam_flexure, other.beam_flexure, strict=True):
            assert (two.dcr, two.joint_distance) == pytest.approx((one.dcr, one.joint_distance), rel=1e-9)
            compared += 1
        if result.deflection is not None:
            assert other.deflection.checks[0].ratio == pytest.approx(result.deflection.checks[0].ratio, rel=1e-9)
    assert compared == 12


def test_the_schema_offers_the_closed_set():
    schema = next(s["function"] for s in ENGINEERING_TOOL_SCHEMAS if s["function"]["name"] == "set_beam_support_moment")
    assert schema["parameters"]["properties"]["beam_support_moment"]["enum"] == [*get_args(BeamSupportMoment), None]
    assert schema["parameters"]["required"] == ["beam_support_moment"]


# --- Part 0: partitions ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", ["current", "stale", "missing"])
def test_a_partition_pattern_is_not_a_load_of_the_deflection_check(state):
    loads = {"dead": 20.0, "live": 15.0}
    _, without = _design(_simple(loads))
    project = _simple({**loads, "partition": 3.0})
    _design(project)
    if state == "stale":
        project.analysis_results["PARTITION"].model_fingerprint = "outdated"
    elif state == "missing":
        del project.analysis_results["PARTITION"]
    _ok(run_design(project, design_case_id="D2"))
    one, two = (d.element_results["B0"].deflection for d in (without, project.design_results["D2"]))
    assert two.checks[0].ratio == one.checks[0].ratio
    assert all("partition" not in level.load_factors for level in two.checks[0].levels)
    assert PARTITION_NOTE in two.messages and PARTITION_NOTE not in one.messages
