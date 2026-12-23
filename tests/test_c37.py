"""C37: beam deflections in the design (ACI 318-25 §24.2), from the model to the design result and the tools."""

import json
from typing import get_args

import pytest

from struct_agent import (
    apply_gravity_loads, create_frame_model, defaults, generate_load_combinations, inspect_design_results, run_analysis,
    run_design, set_deflection_preferences,
)
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.mcp_server.output import encode_tool_result
from struct_agent.tools.model_state import design_fingerprint, is_current
from struct_core import (
    BeamElement, CombinationFactor, ConcreteMaterial, DeflectionCategory, DistributedLoad, LoadCombination, LoadPattern, Node, PointLoad, Project,
    RebarMaterial, RectangularSection, StructuralModel, Support, convert_project_units,
)

E, W = 25.0e6, 24.0           # kN/m^2, kN/m^3
B, H = 0.30, 0.60             # beam section, m
IG = B * H ** 3 / 12.0
TOL = 1e-6


def _ok(result):
    assert result.ok, result.error
    return result


def _project(nodes, members, supports, loads, dimension="2D"):
    """members: id -> (start, end[, section[, extra]]); loads: type -> {element: w (kN/m, down)} or {(node,): P}."""
    patterns = []
    vertical = "wy" if dimension == "2D" else "wz"
    for load_type, values in loads.items():
        patterns.append(LoadPattern(
            id=load_type.upper(), load_type=load_type,
            element_loads=[DistributedLoad(element_id=k, **{vertical: -w}) for k, w in values.items()
                           if not isinstance(k, tuple)],
            point_loads=[PointLoad(node_id=k[0], **{"fy" if dimension == "2D" else "fz": -p})
                         for k, p in values.items() if isinstance(k, tuple)]))
    steel = dict(E=2.0e8, fy=420000.0, fu=620000.0, unit_weight=77.0)
    rebar = dict(rebar_material_id="S", transverse_rebar_material_id="S", material_id="C", cover=0.04)
    elements = []
    for name, (start, end, *rest) in members.items():
        elements.append(BeamElement(id=name, start_node=start, end_node=end, section_id=rest[0] if rest else "B",
                                    include_shear_deformation=False, **(rest[1] if len(rest) > 1 else {})))
    model = StructuralModel(
        dimension=dimension, nodes=[Node(id=n, x=c[0], y=c[1], z=c[2] if len(c) > 2 else 0.0) for n, c in nodes.items()],
        elements=elements, supports=supports, load_patterns=patterns,
        materials=[ConcreteMaterial(id="C", E=E, fc=28000.0, unit_weight=W), RebarMaterial(id="S", **steel)],
        sections=[RectangularSection(id="B", b=B, h=H, **rebar), RectangularSection(id="B2", b=B, h=0.5, **rebar),
                  RectangularSection(id="COL", b=0.5, h=0.5, **rebar)])
    return Project(model=model, units="kN, m")


def _design(project, category=None, fraction=None, months=None, **kwargs):
    _ok(set_deflection_preferences(project, deflection_category=category, sustained_live_fraction=fraction,
                                   attachment_months=months))
    if not project.model.load_combinations:
        _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
        _ok(run_analysis(project))
    result = _ok(run_design(project, design_case_id="D", **kwargs))
    return result, project.design_results["D"]


def _metres(value):
    return value * 0.0254


def _reasons(design):
    return {tuple(i for _, i in n.objects): n.reason for n in design.not_checked if n.item.startswith("Beam deflection")}


def _simple(loads, spans=1, length=6.0):
    """A simply supported beam, in one or more elements."""
    nodes = {i: (length * i / spans, 0.0) for i in range(spans + 1)}
    members = {f"B{i}": (i, i + 1) for i in range(spans)}
    uniform = {kind: {name: w for name in members} for kind, w in loads.items()}
    return _project(nodes, members, [Support.pinned(0), Support.roller_x(spans)], uniform)


# --- Condition a: both rows of Table 24.2.2 --------------------------------------------------------------------------

def _two_stories():
    """A one-bay frame: live load on the floor beam, snow on the roof beam, dead load on both."""
    nodes = {1: (0.0, 0.0), 2: (6.0, 0.0), 3: (0.0, 3.0), 4: (6.0, 3.0), 5: (0.0, 6.0), 6: (6.0, 6.0)}
    stiff = {"stiffness_modifiers": {"A": 1.0e5}}   # no axial strain, as in slope deflection by hand
    members = {"FLOOR": (3, 4, "B", stiff), "ROOF": (5, 6, "B", stiff)}
    members.update({f"C{i}": (i, i + 2, "COL", stiff) for i in (1, 2, 3, 4)})
    return _project(nodes, members, [Support.fixed(1), Support.fixed(2)], {
        "dead": {"FLOOR": 12.0, "ROOF": 12.0}, "live": {"FLOOR": 9.0}, "snow": {"ROOF": 6.0}})


def test_condition_a_checks_a_roof_beam_for_snow_and_a_floor_beam_for_live_load():
    """Uncracked beams, by slope deflection. The frame is symmetric, so the joints of a story turn by equal and opposite
    angles: a beam resists with 2 E Ib / l, a column with 4 E Ic / h and half of it at its far end."""
    project = _two_stories()
    _, design = _design(project, "not_attached")
    beam, column, l = 2.0 * E * IG / 6.0, E * 0.5 ** 4 / 12.0 / 3.0, 6.0
    a11, a12, a22 = beam + 8.0 * column, 2.0 * column, beam + 4.0 * column   # floor joint, coupling, roof joint
    for element, w, row, load, divisor in (("FLOOR", 9.0, "floor", "live", 360.0), ("ROOF", 6.0, "flat_roof", "snow", 180.0)):
        fixed_end = w * l ** 2 / 12.0
        determinant = a11 * a22 - a12 ** 2
        angle = fixed_end * (a22 if element == "FLOOR" else a11) / determinant
        end_moment = fixed_end - beam * angle
        by_hand = 5.0 * w * l ** 4 / (384.0 * E * IG) - end_moment * l ** 2 / (8.0 * E * IG)
        result = design.element_results[element].deflection
        governing = result.checks[0]
        assert (governing.row, governing.load, governing.limit_divisor) == (row, load, divisor)
        assert _metres(governing.deflection) == pytest.approx(by_hand, rel=1e-4)
        assert governing.ratio == pytest.approx(by_hand / (l / divisor), rel=1e-4)
        assert all(lv.ie == pytest.approx(result.ig, rel=1e-12) for lv in governing.levels)
        assert any("Rain" in m and "does not include" in m for m in result.messages)
        check = next(c for c in design.element_results[element].code_checks if c.limit_state == "deflection")
        assert check.dcr == governing.ratio and check.passed and load in check.description and f"l/{divisor:g}" in check.description


@pytest.mark.parametrize("loads", [{"dead": 10.0}, {"dead": 10.0, "partition": 3.0}])
def test_condition_a_without_a_variable_load_is_not_checked(loads):
    project = _simple(loads)
    result, design = _design(project, "not_attached")
    assert "no live, storage live, roof live or snow load" in _reasons(design)[()]
    beam = design.element_results["B0"]
    assert beam.deflection is None and all(c.limit_state != "deflection" for c in beam.code_checks)
    assert result.data["deflection"]["n_spans_checked"] == 0
    # The other conditions compare the dead load part and need no variable load
    _, design = _design(project)
    assert design.element_results["B0"].deflection.checks[0].load is None


# --- Spans of the model ----------------------------------------------------------------------------------------------

def test_a_span_in_several_elements_is_one_span():
    loads = {"dead": 20.0, "live": 15.0}
    _, whole = _design(_simple(loads))
    one = whole.element_results["B0"].deflection
    assert one.checks[0].levels[-1].ie < one.ig
    for parts in (2, 3):
        project = _simple(loads, spans=parts)
        _, design = _design(project)
        for i in range(parts):
            result = design.element_results[f"B{i}"].deflection
            assert result.element_ids == [f"B{j}" for j in range(parts)]
            assert result.span == pytest.approx(one.span, rel=1e-12)
            for split, unsplit in zip(result.checks[0].levels, one.checks[0].levels, strict=True):
                assert split.ma == pytest.approx(unsplit.ma, rel=1e-9)
                assert split.deflection == pytest.approx(unsplit.deflection, rel=1e-9)
            assert result.checks[0].deflection == pytest.approx(one.checks[0].deflection, rel=1e-9)


def test_a_cracked_continuous_frame_beam_deflects_as_in_the_solver_times_the_stiffness_ratio():
    """The middle bay of three, in two elements: by symmetry the middle node has the largest deflection from the chord.
    The solver uses Ig, the check Ie of each load level."""
    nodes = {1: (0, 0), 2: (6, 0), 3: (14, 0), 4: (20, 0), 5: (0, 3.5), 6: (6, 3.5), 7: (10, 3.5), 8: (14, 3.5), 9: (20, 3.5)}
    members = {"A": (5, 6), "B1": (6, 7), "B2": (7, 8), "D": (8, 9)}
    beams = list(members)
    members.update({f"C{i}": (i, j, "COL") for i, j in ((1, 5), (2, 6), (3, 8), (4, 9))})
    project = _project(nodes, members, [Support.fixed(i) for i in (1, 2, 3, 4)],
                       {"dead": dict.fromkeys(beams, 25.0), "live": dict.fromkeys(beams, 20.0)})
    _, design = _design(project)
    beam = design.element_results["B1"].deflection
    assert (beam.support_condition, beam.element_ids) == ("both_ends_continuous", ["B1", "B2"])
    uy = {case: {n: project.analysis_results[case].node_results[n].displacement.uy for n in nodes} for case in ("DEAD", "LIVE")}
    chord = {case: (u[6] + u[8]) / 2.0 - u[7] for case, u in uy.items()}
    dead, _, total = beam.checks[0].levels
    for level, relative in ((dead, chord["DEAD"]), (total, chord["DEAD"] + chord["LIVE"])):
        assert level.ie < 0.6 * beam.ig
        assert _metres(level.deflection) == pytest.approx(relative * beam.ig / level.ie, rel=1e-6)


def test_the_integral_agrees_with_the_solver_on_an_end_span_and_an_overhang():
    """Two bays with each beam in two elements: with Ie = Ig, the deflection of the middle node from the chord."""
    nodes = {1: (0, 0), 2: (7, 0), 3: (12, 0), 4: (0, 3.5), 5: (3.5, 3.5), 6: (7, 3.5), 7: (9.5, 3.5), 8: (12, 3.5)}
    members = {"A1": (4, 5), "A2": (5, 6), "B1": (6, 7), "B2": (7, 8), "C1": (1, 4, "COL"), "C2": (2, 6, "COL"),
               "C3": (3, 8, "COL")}
    project = _project(nodes, members, [Support.fixed(i) for i in (1, 2, 3)],
                       {"dead": {k: 5.0 for k in ("A1", "A2", "B1", "B2")}, "live": {"A1": 4.0, "A2": 4.0}})
    _, design = _design(project)
    assert design.element_results["A1"].deflection.support_condition == "one_end_continuous"
    level = design.element_results["A1"].deflection.checks[0].levels[-1]
    uy = {n: sum(project.analysis_results[c].node_results[n].displacement.uy for c in ("DEAD", "LIVE")) for n in nodes}
    relative = (uy[4] + uy[6]) / 2.0 - uy[5]
    assert level.ie == pytest.approx(design.element_results["A1"].deflection.ig)
    # The largest deflection of an end span lies a little outside the middle
    assert relative < _metres(level.largest_deflection) < 1.02 * relative
    # The tip of an overhang is a node: there the two are equal, with the rotation of the span behind it
    nodes = {1: (0.0, 0.0), 2: (6.0, 0.0), 3: (8.0, 0.0)}
    project = _project(nodes, {"S": (1, 2), "O": (2, 3)}, [Support.pinned(1), Support.roller_x(2)],
                       {"dead": {"S": 7.0, "O": 3.0}, "live": {(3,): 10.0}})
    _, design = _design(project, "not_attached")
    tip = design.element_results["O"].deflection
    assert (tip.support_condition, tip.element_ids) == ("cantilever", ["O"])
    assert _metres(tip.checks[0].deflection) == pytest.approx(
        -project.analysis_results["LIVE"].node_results[3].displacement.uy, rel=1e-6)
    assert _metres(tip.checks[0].position) == pytest.approx(2.0)
    assert _metres(tip.span) == pytest.approx(4.0)                 # twice the projection: footnote [1]
    assert _reasons(design)[("S",)].startswith("The loads of the check do not deflect the beam downward")
    _, design = _design(project, "not_attached", design_code="ACI 318-19")
    assert _metres(design.element_results["O"].deflection.span) == pytest.approx(2.0)


def test_a_cantilever_on_a_column_takes_the_rotation_of_the_analysis():
    nodes = {1: (0.0, 0.0), 2: (0.0, 3.0), 3: (-2.0, 3.0)}
    project = _project(nodes, {"C": (1, 2, "COL"), "O": (2, 3)}, [Support.fixed(1)], {"dead": {"O": 3.0}, "live": {"O": 5.0}})
    _, design = _design(project, "not_attached")
    tip = design.element_results["O"].deflection
    moved = project.analysis_results["LIVE"].node_results
    assert _metres(tip.checks[0].deflection) == pytest.approx(
        moved[2].displacement.uy - moved[3].displacement.uy, rel=1e-6)
    assert _metres(tip.span) == pytest.approx(2.0 * (2.0 - 0.25))   # the clear projection from the column face
    assert any("rotation of the support is that of the analysis" in m for m in tip.messages)


def test_a_girder_carries_a_secondary_beam_and_is_not_carried_by_it():
    """3D: the secondary beam ends on the middle of two girders; each girder is one span between its columns."""
    nodes = {}
    for i, (x, y) in enumerate(((0, 0), (8, 0), (0, 6), (8, 6))):
        nodes[f"F{i}"], nodes[f"T{i}"] = (x, y, 0.0), (x, y, 3.5)
    nodes.update(M0=(4, 0, 3.5), M1=(4, 6, 3.5))
    members = {f"C{i}": (f"F{i}", f"T{i}", "COL") for i in range(4)}
    members.update(G0A=("T0", "M0"), G0B=("M0", "T1"), G1A=("T2", "M1"), G1B=("M1", "T3"), E0=("T0", "T2"),
                   E1=("T1", "T3"), S=("M0", "M1"))
    project = _project(nodes, members, [Support.fixed_3d(f"F{i}") for i in range(4)],
                       {"dead": {"S": 15.0}, "live": {"S": 10.0}}, dimension="3D")
    _, design = _design(project)
    spans = {k: design.element_results[k].deflection for k in ("G0A", "G0B", "S")}
    assert spans["G0A"].element_ids == spans["G0B"].element_ids == ["G0A", "G0B"]
    assert spans["S"].element_ids == ["S"]
    assert (_metres(spans["G0A"].length), _metres(spans["S"].length)) == pytest.approx((8.0, 6.0))
    assert spans["S"].support_condition == "simply_supported"


@pytest.mark.parametrize("change, reason", [
    ({"B1": (1, 2, "B2")}, "The section changes within the span"),
    ({"B1": (1, 2, "B", {"release_i": [False] * 5 + [True]})}, "moment release between its supports"),
])
def test_a_span_the_method_does_not_cover_is_not_checked(change, reason):
    members = {"B0": (0, 1), "B1": (1, 2), **change}
    project = _project({0: (0.0, 0.0), 1: (3.0, 0.0), 2: (6.0, 0.0)}, members, [Support.fixed(0), Support.fixed(2)],
                       {"dead": {"B0": 10.0, "B1": 10.0}, "live": {"B0": 5.0, "B1": 5.0}})
    _, design = _design(project)
    assert reason in _reasons(design)["B0", "B1"]
    for element in ("B0", "B1"):
        assert design.element_results[element].deflection is None
        assert all(c.limit_state != "deflection" for c in design.element_results[element].code_checks)


def test_loads_outside_the_load_levels_are_named():
    project = _simple({"dead": 10.0, "live": 5.0, "other": 2.0, "temperature": 1.0})
    project.model.load_combinations = [LoadCombination(id="U", kind="strength", method="LRFD", factors=[
        CombinationFactor(case_id="DEAD", factor=1.2), CombinationFactor(case_id="LIVE", factor=1.6)])]
    _ok(run_analysis(project))
    _, design = _design(project)
    left_out = next(n for n in design.not_checked if n.item == "Loads left out of the beam deflections")
    assert [i for _, i in left_out.objects] == ["OTHER", "TEMPERATURE"]


# --- Inputs, sources and units ---------------------------------------------------------------------------------------

def test_defaults_are_reported_and_never_stored_as_stated():
    project = _simple({"dead": 20.0, "live": 15.0})
    result, design = _design(project)
    preferences = project.design_preferences
    assert (preferences.deflection_category, preferences.sustained_live_fraction) == (None, None)
    names = {"deflection_category", "sustained_live_fraction"}
    assert {d["name"] for d in result.data["deflection"]["defaults_applied"]} == names
    assert names <= {d.name for d in design.inputs.defaults_applied}
    deflection = design.element_results["B0"].deflection
    assert (deflection.category, deflection.sustained_live_fraction) == (
        defaults.DEFLECTION_CATEGORY.value, defaults.SUSTAINED_LIVE_FRACTION.value) == ("attached_likely_damaged", 1.0)
    result, design = _design(project, "attached_not_likely_damaged", 0.25, 6)
    assert result.data["deflection"]["defaults_applied"] == []
    assert not names & {d.name for d in design.inputs.defaults_applied}
    stated = design.element_results["B0"].deflection
    assert (stated.sustained_live_fraction, stated.attachment_months, stated.checks[0].limit_divisor) == (0.25, 6, 240.0)
    assert stated.lambda_delta_before == pytest.approx(0.6 * stated.lambda_delta)


@pytest.mark.parametrize("change", [("not_attached", None, None), (None, 0.5, None), (None, None, 3)])
def test_a_change_makes_the_design_stale_and_not_the_analysis(change):
    project = _simple({"dead": 20.0, "live": 15.0})
    _, design = _design(project)
    before = design_fingerprint(project)
    assert design.model_fingerprint == before
    category, fraction, months = change
    changed = _ok(set_deflection_preferences(project, deflection_category=category, sustained_live_fraction=fraction,
                                             attachment_months=months))
    assert changed.data["previous"] == {"deflection_category": None, "sustained_live_fraction": None, "attachment_months": None}
    assert design_fingerprint(project) != before
    assert all(is_current(project, r) for r in project.analysis_results.values())
    _ok(set_deflection_preferences(project, deflection_category=None, sustained_live_fraction=None, attachment_months=None))
    assert design_fingerprint(project) == before


@pytest.mark.parametrize("category, fraction, months", [("roof", None, None), (None, 1.5, None), (None, None, 9)])
def test_a_setting_outside_the_tables_is_refused(category, fraction, months):
    project = _simple({"dead": 20.0})
    refused = set_deflection_preferences(project, deflection_category=category, sustained_live_fraction=fraction,
                                         attachment_months=months)
    assert not refused.ok and refused.error.error_type == "invalid_input"
    assert project.design_preferences.deflection_category is None


@pytest.mark.parametrize("stale", [True, False])
def test_a_missing_or_stale_service_case_is_refused_by_name(stale):
    project = _simple({"dead": 20.0, "live": 15.0, "snow": 3.0})
    _design(project)
    if stale:
        project.analysis_results["SNOW"].model_fingerprint = "outdated"
    else:
        del project.analysis_results["SNOW"]
    dead_only = next(c.id for c in project.model.load_combinations if {f.case_id for f in c.factors} == {"DEAD"})
    result = run_design(project, design_case_id="D2", combination_ids=[dead_only])
    assert not result.ok and "'SNOW'" in result.error.message and ("stale" if stale else "missing") in result.error.message
    assert "D2" not in project.design_results


def test_the_ratios_do_not_depend_on_the_units():
    project = _ok(create_frame_model(fc=30000.0, num_bays=2, bay_width=8.0, num_stories=1, story_height=3.5, dimension="2d",
                                     beam_b=0.35, beam_h=0.5, col_b=0.5, col_h=0.5)).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=4.0, tributary_width=4.0))
    _, metric = _design(project)
    customary_project = convert_project_units(project, "kip, ft", in_place=False)
    customary_project.analysis_results, customary_project.design_results = {}, {}
    customary_project.model.load_combinations = []
    _, customary = _design(customary_project)
    compared = 0
    for element, result in metric.element_results.items():
        if result.deflection is None:
            continue
        other = customary.element_results[element].deflection
        for one, two in zip(result.deflection.checks, other.checks, strict=True):
            assert two.ratio == pytest.approx(one.ratio, rel=1e-9)
            compared += 1
    assert compared == 2


# --- Tools -----------------------------------------------------------------------------------------------------------

def test_the_results_reach_the_agent():
    project = _simple({"dead": 20.0, "live": 15.0, "snow": 4.0}, length=9.0)
    result, design = _design(project)
    summary = result.data["deflection"]
    assert (summary["n_spans_checked"], summary["n_spans_failing"]) == (1, 1)
    assert (result.data["governing_limit_state"], result.data["passed"]) == ("deflection", False)
    assert result.data["governing_remedy"]["action"] == "increase_beam_depth"
    assert any("20-year" in m for m in summary["messages"]) and any("full immediate live" in m for m in summary["messages"])
    inspected = inspect_design_results(project, "D")
    entry, columns = inspected.data["elements"]["B0"]["deflection"], inspected.data["deflection_columns"]
    stored = design.element_results["B0"].deflection
    limit = dict(zip(columns["limits"], entry["limits"][0], strict=True))
    assert (limit["row"], limit["load"], limit["limit_divisor"]) == ("attached_likely_damaged", "live", 480.0)
    assert limit["ratio"] == pytest.approx(stored.checks[0].ratio, abs=1e-3)
    assert [row[1] for row in entry["levels"]] == ["dead", "sustained", "total"]
    encoded, _ = encode_tool_result(inspected, [])
    assert encoded["data"]["elements"]["B0"]["deflection"] == json.loads(json.dumps(entry))


def test_the_schema_offers_the_three_conditions():
    schema = next(s["function"] for s in ENGINEERING_TOOL_SCHEMAS if s["function"]["name"] == "set_deflection_preferences")
    properties = schema["parameters"]["properties"]
    assert properties["deflection_category"]["enum"] == [*get_args(DeflectionCategory), None]
    assert properties["attachment_months"]["enum"] == [3, 6, 12, None]
    assert schema["parameters"]["required"] == list(properties)
