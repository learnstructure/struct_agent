"""C40e: unstable models are refused by every analysis tool, with the joint and the direction; the top bars of a beam and its
check ln >= 4d (ACI 318-25 18.6.2.1(a)) do not depend on the number of elements of a span."""

import pytest

from struct_agent import (
    apply_seismic_loads, define_mass_source, define_modal_analysis, run_analysis, run_time_history, set_seismic_criteria,
)
from struct_agent.llm.prompts import DEFAULT_SYSTEM_PROMPT
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.tools.dynamics import run_response_spectrum
from struct_core import Support
from tests.test_c37 import _ok, _project
from tests.test_c40d import IMF, SMF, _bays, _designed

BALL = Support.pinned_3d


def _portal(supports, dimension="3D"):
    """Beam of 9 m with 20 kN/m on columns of 3.6 m, in the plane of x and z (3D) or x and y (2D)."""
    joints = {"F1": (0.0, 0.0), "J1": (0.0, 3.6), "J2": (9.0, 3.6), "F2": (9.0, 0.0)}
    if dimension == "3D":
        joints = {name: (x, 0.0, z) for name, (x, z) in joints.items()}
    return _project(joints, {"C1": ("F1", "J1", "COL"), "B1": ("J1", "J2"), "C2": ("F2", "J2", "COL")}, supports,
                    {"dead": {"B1": 20.0}}, dimension=dimension)


def _dynamic(project):
    _ok(define_mass_source(project, name="MS", include_element_mass=True, factors={}))
    _ok(define_modal_analysis(project, "MODAL", num_modes=2, mass_source_id="MS"))
    return project


@pytest.mark.parametrize("supports, dimension, directions", [
    ([Support.fixed("F1"), Support.fixed("F2")], "3D", {"uz", "ux", "uy"}),
    ([BALL("F1")], "3D", {"ux", "uy", "uz"}),
    ([BALL("F1"), BALL("F2")], "3D", {"uy"}),
    ([Support(node_id="F1", uz=True), Support(node_id="F2", uz=True)], "3D", {"ux", "uy"}),
    ([Support(node_id="F1", uy=True), Support(node_id="F2", uy=True)], "2D", {"ux"}),
    ([Support.pinned("F1")], "2D", {"uy"}),
], ids=["2D supports in 3D", "one ball", "two balls", "uz alone", "uy alone", "one pin"])
def test_a_static_analysis_names_the_joint_and_the_direction(supports, dimension, directions):
    """Before, each of them was a success. The vertical reactions of 180 kN added up to 0, 90, 180, 180, 180 and 88 kN."""
    project = _portal(supports, dimension)
    result = run_analysis(project)
    assert result.error.error_type == "unstable_model" and project.analysis_results == {}
    words = result.error.message.split()
    assert words[:5] == ["The", "model", "is", "unstable:", "joint"] and words[5] in ("F1", "F2", "J1", "J2")
    assert words[9] in directions, result.error.message
    assert not any("mass" in cause.lower() for cause in result.error.possible_causes)


@pytest.mark.parametrize("supports, dimension", [
    ([Support.pinned("F1"), Support.pinned("F2")], "2D"), ([Support.fixed("F1"), Support.fixed("F2")], "2D"),
    ([Support.fixed_3d("F1"), Support.fixed_3d("F2")], "3D")])
def test_a_stable_portal_carries_its_load(supports, dimension):
    project = _portal(supports, dimension)
    _ok(run_analysis(project))
    reactions = [node.reaction for node in project.analysis_results["DEAD"].node_results.values() if node.reaction]
    assert sum(r.fy if dimension == "2D" else r.fz for r in reactions) == pytest.approx(180.0)


RUNS = {
    "modal": lambda p: run_analysis(p, analysis_type="modal", analysis_case_id="MODAL"),
    "time history": lambda p: run_time_history(p, analysis_case_id="TH", ground_motion=[0.0, 0.1, 0.0], dt=0.01, mass_source="MS"),
    "response spectrum": lambda p: run_response_spectrum(
        p, analysis_case_id="RS", spectrum_curve=[[0.0, 0.4], [4.0, 0.4]], mass_source="MS", direction="x", eccentricity_ratio=0.0),
}


@pytest.mark.parametrize("supports, dimension", [
    ([BALL("F1"), BALL("F2")], "3D"), ([Support(node_id="F1", uy=True), Support(node_id="F2", uy=True)], "2D")])
@pytest.mark.parametrize("run", RUNS)
def test_a_dynamic_analysis_refuses_the_model_for_its_own_reason(run, supports, dimension):
    project = _dynamic(_portal(supports, dimension))
    result = RUNS[run](project)
    assert result.error.error_type == "unstable_model", result.error
    assert project.analysis_results == {} and not any("mass" in cause.lower() for cause in result.error.possible_causes)


def test_a_missing_mass_is_not_called_unstable():
    project = _dynamic(_portal([Support.pinned("F1"), Support.pinned("F2")], "2D"))
    for material in project.model.materials:
        material.unit_weight = 0.0
    result = RUNS["modal"](project)
    assert result.error.error_type != "unstable_model"
    assert not any("mechanism" in cause or "support" in cause.lower() for cause in result.error.possible_causes)


def test_the_modal_case_of_an_elf_period():
    """apply_seismic_loads runs the modal case that gives its period."""
    project = _dynamic(_portal([Support(node_id="F1", uy=True), Support(node_id="F2", uy=True)], "2D"))
    _ok(set_seismic_criteria(project, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf", risk_category="II", redundancy_factor=1.0))
    result = apply_seismic_loads(project, direction="x", mass_source_id="MS", period_modal_case_id="MODAL")
    assert result.error.error_type == "unstable_model" and "joint F1 can move in ux" in result.error.message


def test_the_agent_knows_the_error():
    described = {s["function"]["name"]: s["function"]["description"] for s in ENGINEERING_TOOL_SCHEMAS}
    for tool in ("run_analysis", "run_time_history", "run_response_spectrum"):
        assert "'unstable_model'" in described[tool]
    assert "`unstable_model`" in DEFAULT_SYSTEM_PROMPT


OMF = dict(sds=0.1, sd1=0.05, s1=0.03, system_type="rc_omf")
DIVISIONS = [(9.0,), (2.25, 6.75), (4.5, 4.5), (3.0, 3.0, 3.0)]


def _bars_of_the_span(project, cuts, face):
    """The bars of the first bay by mark: number, size, and ends in inches from the axis of the left column."""
    placed, axis = {}, 0.0
    for k, part in enumerate(cuts):
        layout = project.detailing_results["D"].element_results[f"B0{k}"].bar_layout
        for bar in (bar for layer in getattr(layout, face) for bar in layer.bars):
            placed.setdefault(bar.mark, []).append((bar.count, bar.size, axis + bar.start, axis + bar.end))
        axis += part / 0.0254
    return placed


def _continuous_and_additional(project, cuts):
    additional = {mark: bars for mark, bars in _bars_of_the_span(project, cuts, "top_layers").items() if not mark.endswith("-T1")}
    continuous = [bars[0][:2] for mark, bars in _bars_of_the_span(project, cuts, "top_layers").items() if mark.endswith("-T1")]
    return continuous, sorted((bars[0] for bars in additional.values()), key=lambda bar: bar[2]), additional


@pytest.mark.parametrize("cuts", DIVISIONS, ids=str)
@pytest.mark.parametrize("system, dead, top, left_end, right_start, bottom", [
    (SMF, 28.0, (2, 7), 93.2, 261.1, (5, 6)), (SMF, 45.0, (2, 9), 95.9, 258.4, (4, 8)),
    (IMF, 28.0, (2, 7), 64.3, 290.0, (5, 6)), (OMF, 28.0, (2, 7), 64.3, 290.0, (5, 6)),
], ids=["SMF 28", "SMF 45", "IMF 28", "OMF 28"])
def test_a_divided_span_has_the_bars_of_the_undivided_beam(system, dead, top, left_end, right_start, bottom, cuts):
    """The numbers are those of the undivided beam. Before, every top bar of a divided span in a special frame was continuous."""
    project = _bays(cuts, dead=dead)
    _designed(project, system)
    continuous, (left, right), _ = _continuous_and_additional(project, cuts)
    assert set(continuous) == {top} and left[:2] == right[:2] == top
    assert left[3] == pytest.approx(left_end, abs=0.3) and right[2] == pytest.approx(right_start, abs=0.3)
    assert {bars[0][:2] for bars in _bars_of_the_span(project, cuts, "bottom_layers").values()} == {bottom}


def test_a_bar_that_passes_an_inner_joint_is_one_bar():
    """The joint is at 88.6 in and the bar ends at 93.2 in: it lies in both elements, and stands once in the schedule."""
    cuts = (2.25, 6.75)
    project = _bays(cuts, dead=28.0)
    _designed(project, SMF)
    placed = _continuous_and_additional(project, cuts)[2]["B00-T2"]
    assert len(placed) == 2 and placed[0] == pytest.approx(placed[1], abs=0.05)
    assert placed[0][3] - 2.25 / 0.0254 == pytest.approx(4.6, abs=0.1)
    items = [item for k in range(2) for item in project.detailing_results["D"].element_results[f"B0{k}"].bar_schedule.items]
    assert [item.quantity for item in items if item.mark == "B00-T2"] == [2]
    # The hook at the column and the straight part belong to the element beside the support
    anchored = {k: {entry.mark for entry in project.detailing_results["D"].element_results[f"B0{k}"].anchorage} for k in range(2)}
    assert "B00-T2" in anchored[0] and "B00-T2" not in anchored[1]


@pytest.mark.parametrize("cuts", DIVISIONS, ids=str)
def test_the_deflection_and_the_clear_span_check_are_those_of_the_undivided_beam(cuts):
    """Before, with (2.25, 6.75): ln/4d failed in the first element with 1.08, and the deflection ratio was 1.73."""
    project = _bays(cuts, dead=28.0)
    design = _designed(project, SMF)
    for k in range(len(cuts)):
        beam = design.element_results[f"B0{k}"]
        assert max(check.ratio for check in beam.deflection.checks) == pytest.approx(2.05, abs=0.01)
        assert _span_depth(beam) == pytest.approx(0.255, abs=0.001)


def _span_depth(beam):
    return next(check.dcr for check in beam.code_checks if check.limit_state == "beam_span_depth")


def test_a_short_bay_of_two_elements_meets_the_least_clear_span():
    """Before, a bay of 3 m as two elements failed with 1.74."""
    for cuts in ((3.0,), (1.5, 1.5)):
        design = _designed(_bays(cuts, bays=(3.0,), dead=20.0), SMF)
        assert [_span_depth(design.element_results[f"B0{k}"]) for k in range(len(cuts))] == pytest.approx(
            [0.871] * len(cuts), abs=0.001)
