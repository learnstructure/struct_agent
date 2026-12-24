"""C38: a cantilever on a girder without a column (ACI 318-25 Table 24.2.2, footnote [1]), and the cutoff of the top bars of
special moment frames from the model to the tools."""

import math

import pytest

from struct_agent import (
    apply_aci_stiffness_modifiers, generate_load_combinations, inspect_detailing_results, run_analysis, run_design,
    set_seismic_criteria,
)
from struct_core import RectangularSection, Support, convert_project_units
from tests.test_c37 import _design, _metres, _ok, _project

GIRDER = 0.4   # width of the girder, m


def _cantilever_on_a_girder(angle=90.0, column=False, girder="G"):
    """Two girder spans of 3 m along X that meet at joint M on two (or three) columns. A beam S of 5 m comes in from behind
    and continues beyond M as the cantilever O of 1.5 m, at ``angle`` to the girder."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    nodes = {"L": (-3.0, 0.0, 3.0), "M": (0.0, 0.0, 3.0), "R": (3.0, 0.0, 3.0), "B": (-5.0 * c, -5.0 * s, 3.0),
             "T": (1.5 * c, 1.5 * s, 3.0)}
    columns = ["L", "R", "B"] + (["M"] if column else [])
    nodes.update({f"F{n}": (*nodes[n][:2], 0.0) for n in columns})
    members = {"G1": ("L", "M", girder), "G2": ("M", "R", "G"), "S": ("B", "M"), "O": ("M", "T")}
    members.update({f"C{n}": (f"F{n}", n, "COL") for n in columns})
    project = _project(nodes, members, [Support.fixed_3d(f"F{n}") for n in columns],
                       {"dead": {"S": 6.0, "O": 6.0}, "live": {"O": 8.0}}, "3D")
    like = next(s for s in project.model.sections if s.id == "B").model_dump()
    project.model.sections += [RectangularSection(**{**like, "id": "G", "b": GIRDER}),
                               RectangularSection(**{**like, "id": "WIDE", "b": 0.6})]
    return project


@pytest.mark.parametrize("angle, column, girder, face", [
    (90.0, False, "G", 0.2), (90.0, False, "WIDE", 0.3), (60.0, False, "G", 0.2 / math.sin(math.radians(60.0))),
    (90.0, True, "G", 0.25),
])
def test_the_clear_projection_starts_at_the_face_of_the_girder_or_of_the_column(angle, column, girder, face):
    """2 x 1.3 = 2.6 m on a girder of 0.4 m, and l/480 = 5.42 mm (6.25 mm for the projection from the joint center)."""
    _, design = _design(_cantilever_on_a_girder(angle, column, girder), "attached_likely_damaged", fraction=0.25, months=3)
    result = design.element_results["O"].deflection
    assert result.support_condition == "cantilever"
    clear = 1.5 - face
    assert _metres(result.span) == pytest.approx(2.0 * clear, rel=1e-9)
    assert _metres(result.checks[0].limit) == pytest.approx(2.0 * clear / 480.0, rel=1e-9)
    assert _metres(result.length) == pytest.approx(1.5)
    # Table 9.3.1.1: l/8 of the clear projection, times 0.4 + fy/100,000 for 420 MPa
    assert _metres(result.min_depth) == pytest.approx(clear / 8.0 * (0.4 + 420.0 * 145.0377 / 100000.0), rel=1e-5)
    # The moment at the support stays at the joint center: no column supports the beam there
    top = next(r for r in design.element_results["O"].beam_flexure if (r.location, r.face) == ("start", "top"))
    assert top.joint_distance == 0.0


def _special_frame(split, units=None):
    """Two bays of 8 m and a cantilever of 2.5 m, as a special moment frame; the second bay in one or in two elements."""
    nodes = {1: (0.0, 0.0), 2: (8.0, 0.0), 3: (16.0, 0.0), 4: (0.0, 3.6), 5: (8.0, 3.6), 6: (12.0, 3.6), 7: (16.0, 3.6),
             8: (18.5, 3.6)}
    members = {"A": (4, 5), "O": (7, 8), "C1": (1, 4, "COL"), "C2": (2, 5, "COL"), "C3": (3, 7, "COL")}
    if split:
        members.update(B1=(5, 6), B2=(6, 7))
    else:
        members.update(B1=(7, 5))      # against the direction of the line
        del nodes[6]
    beams = [name for name in members if not name.startswith("C")]
    project = _project(nodes, members, [Support.fixed(i) for i in (1, 2, 3)],
                       {"dead": dict.fromkeys(beams, 25.0), "live": dict.fromkeys(beams, 18.0)})
    if units:
        project = convert_project_units(project, units)
    _ok(set_seismic_criteria(project, sds=1.0, sd1=0.6, s1=0.4, risk_category="II", system_type="rc_smf",
                             redundancy_factor=1.0))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    _ok(run_analysis(project))
    _ok(run_design(project, design_case_id="D"))
    return project


def _rows(project, beam):
    data = _ok(inspect_detailing_results(project, "D", element_ids=[beam])).data
    return {b["mark"].split("-")[-1]: b for b in data["elements"][beam]["beam_bars"] if b["face"] == "top"}


def test_the_design_and_the_tools_state_the_diagram_of_every_cutoff():
    split = " ".join(_special_frame(True).design_results["D"].notes)
    assert "The probable moments set the cutoff of the additional top bars in beam(s) A (end), B1 (start), B2 (end)." in split
    assert "All top bars run through" not in split      # as in the undivided bay (C40e)
    project = _special_frame(False)
    notes = " ".join(project.design_results["D"].notes)
    assert "(0.9 - 0.2 S_DS) D = 0.7 D" in notes and "partial loads are left out" in notes
    assert "No moments at yield apply to the additional top bars of beam(s) O" in notes
    assert "The probable moments set the cutoff of the additional top bars in beam(s) A (end), B1 (start and end)." in notes
    assert "The development length sets the cutoff of the additional top bars in beam(s) O (start)" in notes
    # The bar over the joint of the cantilever: B1 runs from joint 7 to joint 5
    over = _rows(project, "O")["T3"]
    assert (over["start_cutoff"], over["end_cutoff"]) == ("probable_moments", "development_length")
    assert -over["start"] > over["end"] > 0.0
    assert _rows(project, "A")["T3"]["start_cutoff"] == "probable_moments"


def test_the_bars_do_not_depend_on_the_units_of_the_model():
    a, b = (_special_frame(False, units).detailing_results["D"] for units in (None, "kip, ft"))
    for beam in ("A", "B1", "O"):
        one, two = (r.element_results[beam].bar_layout for r in (a, b))
        assert [[bar.model_dump() for bar in layer.bars] for layer in one.top_layers + one.bottom_layers] == [
            [bar.model_dump() for bar in layer.bars] for layer in two.top_layers + two.bottom_layers]
