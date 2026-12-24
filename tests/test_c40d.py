"""C40d: the capacity shear Ve of beams over the clear span between supports (ACI 318-25 18.6.5.1, 18.4.2.3(a)), from the model
to the design result. The reference values are hand calculations (kip, in)."""

import re

import pytest

from struct_agent import generate_load_combinations, run_analysis, run_design, set_seismic_criteria
from struct_core import DistributedLoad, LoadPattern, PointLoad, Support
from tests.test_c37 import _ok, _project

IMF = dict(sds=0.3, sd1=0.12, s1=0.05, system_type="rc_imf")          # SDC B: no Ev
SMF = dict(sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf")
KIP = 4.4482216                                                       # kN
NUMBER = r"(-?[\d.]+)"


def _bays(cuts, bays=(9.0,), dead=20.0, live=10.0, live_bays=None):
    """Bays with columns 3.6 m high. ``cuts``: the lengths of the elements of every bay. Beams are ``B<bay><element>``."""
    nodes, members, x, at = {"F0": (0.0, 0.0), "J0": (0.0, 3.6)}, {"C0": ("F0", "J0", "COL")}, 0.0, "J0"
    beams = {}
    for b in range(len(bays)):
        for k, part in enumerate(cuts):
            x += part
            node = f"J{b + 1}" if k == len(cuts) - 1 else f"M{b}{k}"
            nodes[node], members[f"B{b}{k}"], beams[f"B{b}{k}"], at = (x, 3.6), (at, node), b, node
        nodes[f"F{b + 1}"], members[f"C{b + 1}"] = (x, 0.0), (f"F{b + 1}", at, "COL")
    return _project(nodes, members, [Support.fixed(n) for n in nodes if n.startswith("F")], {
        "dead": {n: dead for n in beams}, "live": {n: live for n, b in beams.items() if live_bays is None or b in live_bays}})


def _designed(project, system):
    _ok(set_seismic_criteria(project, risk_category="II", redundancy_factor=1.0, **system))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    _ok(run_analysis(project))
    _ok(run_design(project, design_case_id="D"))
    return project.design_results["D"]


def _capacity_shear(design, beam):
    """Of every kind of zone, "end" or "mid": Ve, its moment part, its gravity part (kip) and ln (in), as the check states them."""
    check = next(c for c in design.element_results[beam].code_checks if c.limit_state == "capacity_shear")
    stated = {("end" if "within 2h" in message else "mid"): re.search(
        rf"Ve = {NUMBER} kip \(moments {NUMBER} \+ gravity {NUMBER}; ln = {NUMBER} in\)", message) for message in check.messages}
    return {zone: tuple(map(float, values.groups())) for zone, values in stated.items()}, check


def _bottom_bars(project, beam):
    layers = project.detailing_results["D"].element_results[beam].bar_layout.bottom_layers
    bars = [bar for layer in layers for bar in layer.bars]
    return sum(bar.count for bar in bars), {bar.size for bar in bars}


@pytest.mark.parametrize("cuts", [(9.0,), (4.5, 4.5), (3.0, 3.0, 3.0)])
def test_ve_does_not_depend_on_the_elements_of_a_span(cuts):
    """ln = 8.5 m = 334.6 in and wu = 34 kN/m: wu ln / 2 = 32.5 kip at the face, 23.3 kip at 2h = 1.2 m, and 11.5 kip where the middle one
    of 3 elements begins; 5 #5 bottom bars and 5 #6 top bars give 13.6 kip."""
    project = _bays(cuts)
    design = _designed(project, IMF)
    beams = [f"B0{k}" for k in range(len(cuts))]
    for beam in beams:
        zones, _ = _capacity_shear(design, beam)
        gravity = 11.5 if len(cuts) == 3 and beam == "B01" else 23.3
        assert zones["mid"] == pytest.approx((13.6 + gravity, 13.6, gravity, 334.6), abs=0.06)
        assert _bottom_bars(project, beam) == (5, {5})
    for beam in (beams[0], beams[-1]):
        assert _capacity_shear(design, beam)[0]["end"] == pytest.approx((46.1, 13.6, 32.5, 334.6), abs=0.06)


def test_all_elements_of_a_span_have_the_bottom_bars_of_its_midspan():
    """With 28 kN/m dead load the outer elements alone would need 2 bars, and 3 of the 5 would end inside the span (9.7.3.3)."""
    project = _bays((2.25,) * 4, dead=28.0)
    _designed(project, IMF)
    assert {_bottom_bars(project, f"B0{k}")[0] for k in range(4)} == {5}


@pytest.mark.parametrize("system, gravity, moments", [(IMF, 59.5, 31.9), (SMF, 67.8, 39.5)])
def test_a_point_load_counts_in_ve(system, gravity, moments):
    """200 kN dead at midspan adds 1.2 x 100 kN = 27.0 kip; with Ev 1.4 x 100 kN = 31.5 kip. In the special frame the moments then give
    less than half of Ve, so Vc counts in the end zones (18.6.5.2(a))."""
    project = _bays((4.5, 4.5))
    project.model.load_patterns[0].point_loads.append(PointLoad(node_id="M00", fy=-200.0))
    zones, check = _capacity_shear(_designed(project, system), "B00")
    assert zones["end"] == pytest.approx((gravity + moments, moments, gravity, 334.6), abs=0.11)
    assert check.passed and all("Vc = 31.6 kip" in m for m in check.messages if "within 2h" in m)


def test_the_self_weight_of_a_pattern_counts_in_ve():
    project = _bays((9.0,))
    project.model.load_patterns[0].self_weight_multiplier = 1.0
    assert _capacity_shear(_designed(project, IMF), "B00")[0]["end"][2] == pytest.approx(37.4, abs=0.06)


def test_a_load_at_an_inner_joint_counts_at_both_faces():
    """200 kN at 2.75 m of 8.5 m: 1.2 x 200 x 5.75 / 8.5 = 36.5 kip at the near face and 17.4 kip at the far one, with 32.5 kip of the
    uniform loads."""
    project = _bays((3.0, 3.0, 3.0))
    project.model.load_patterns[0].point_loads.append(PointLoad(node_id="M00", fy=-200.0))
    design = _designed(project, IMF)
    near, far = (_capacity_shear(design, beam)[0]["end"][2] for beam in ("B00", "B02"))
    assert (near, far) == pytest.approx((32.5 + 36.5, 32.5 + 17.45), abs=0.11)


def test_the_live_load_of_another_span_adds_nothing():
    """1.2 x 20 kN/m over 8.5 m: 22.9 kip in the first bay."""
    design = _designed(_bays((9.0,), bays=(9.0, 9.0), live_bays=(1,)), IMF)
    assert _capacity_shear(design, "B00")[0]["end"][2] == pytest.approx(22.9, abs=0.06)
    assert _capacity_shear(design, "B10")[0]["end"][2] == pytest.approx(32.5, abs=0.06)


def test_a_cantilever_has_no_moment_part():
    """34 kN/m over 2.75 m and 1.2 x 50 kN at the tip: 21.0 + 13.5 = 34.5 kip."""
    project = _project({"F": (0, 0), "J": (0, 3.6), "T": (3.0, 3.6)}, {"C": ("F", "J", "COL"), "B": ("J", "T")}, [Support.fixed("F")],
                       {"dead": {"B": 20.0, ("T",): 50.0}, "live": {"B": 10.0}})
    design = _designed(project, IMF)
    messages = next(c for c in design.element_results["B"].code_checks if c.limit_state == "capacity_shear").messages
    assert any("Ve = 34.5 kip" in m and "no end moments" in m for m in messages)


def test_fluid_and_snow_loads_count_with_their_factors():
    """1.2 F and 0.15 S (ASCE 7-22 2.3.6): 10 kN/m of each over 8.5 m add 1.35 x 10 x 8.5 / 2 kN = 12.9 kip."""
    project = _bays((4.5, 4.5))
    project.model.load_patterns += [LoadPattern(id=kind.upper(), load_type=kind, element_loads=[
        DistributedLoad(element_id=beam, wy=-10.0) for beam in ("B00", "B01")]) for kind in ("fluid", "snow")]
    assert _capacity_shear(_designed(project, IMF), "B00")[0]["end"][2] == pytest.approx(32.5 + 12.9, abs=0.06)


def test_a_missing_pattern_result_is_refused_by_name():
    """Also where the pattern is in no design combination: the gravity part has no other source."""
    project = _bays((9.0,))
    _ok(set_seismic_criteria(project, risk_category="II", redundancy_factor=1.0, **IMF))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    _ok(run_analysis(project))
    dead_only = [c.id for c in project.model.load_combinations if {f.case_id for f in c.factors} == {"DEAD"}]
    _ok(run_design(project, design_case_id="D", combination_ids=dead_only))
    del project.analysis_results["LIVE"]
    result = run_design(project, design_case_id="D", combination_ids=dead_only)
    assert not result.ok and "LIVE" in result.error.message


def test_grade_80_bars_have_a_ktr_check_in_every_element_they_are_developed_in():
    """The bottom bars are developed on both sides of midspan, so also in the inner element, which has no anchorage of its own."""
    project = _bays((3.0, 3.0, 3.0))
    next(m for m in project.model.materials if m.id == "S").fy = 550.0e3
    project.model.materials.append(next(m for m in project.model.materials if m.id == "S").model_copy(update={"id": "T", "fy": 420.0e3}))
    for section in project.model.sections:
        section.transverse_rebar_material_id = "T"
    design = _designed(project, IMF)
    for beam in ("B00", "B01", "B02"):
        checks = [c for c in design.element_results[beam].code_checks if "Ktr" in c.description]
        assert len(checks) == 1 and checks[0].passed, beam


# --- A girder that carries a secondary beam ----------------------------------------------------------------------------

def _girder(secondary):
    """A special frame of one 9 m bay in 3D. The secondary beam runs skew from midspan to a support, so its end moment also bends
    the girder."""
    nodes = {"F0": (0, 0, 0), "F1": (9, 0, 0), "J0": (0, 0, 3.6), "J1": (9, 0, 3.6), "M": (4.5, 0, 3.6)}
    members = {"C0": ("F0", "J0", "COL"), "C1": ("F1", "J1", "COL"), "G0": ("J0", "M"), "G1": ("M", "J1")}
    dead, live, supports = {"G0": 12.0, "G1": 12.0}, {"G0": 5.0, "G1": 5.0}, [Support.fixed_3d("F0"), Support.fixed_3d("F1")]
    if secondary:
        nodes["E"], members["S"] = (7.5, 6.0, 3.6), ("M", "E", "B2")
        dead["S"], live["S"] = 15.0, 10.0
        supports.append(Support.fixed_3d("E"))
    return _project(nodes, members, supports, {"dead": dead, "live": live}, dimension="3D")


def _end_forces_of_the_secondary(project, pattern):
    """The downward force and the moment about +y that the secondary beam applies to the girder at their joint, and its axial force:
    the steps in the girder forces there. V2 and M3 of an element along +x grow with a downward load and with sagging."""
    elements = project.analysis_results[pattern].element_results
    left, right = elements["G0"].forces[-1], elements["G1"].forces[0]
    return {"fx": left.P - right.P, "fz": left.V2 - right.V2, "my": right.M3 - left.M3}


def test_a_secondary_beam_loads_its_girder_as_the_forces_at_its_end():
    """The gravity part is that of the girder under these forces as point loads, and that of the simple span by statics."""
    with_beam, alone, by_statics = _girder(True), _girder(False), 0.0
    first, ln = _designed(with_beam, SMF), 8.5
    for pattern, w, factor in zip(alone.model.load_patterns, (12.0, 5.0), (1.4, 1.0)):
        forces = _end_forces_of_the_secondary(with_beam, pattern.id)
        assert -forces["fz"] > 20.0 and abs(forces["my"]) > 1.0
        pattern.point_loads.append(PointLoad(node_id="M", **forces))
        by_statics += factor * (w * ln / 2.0 - forces["fz"] / 2.0 + abs(forces["my"]) / ln) / KIP
    second = _designed(alone, SMF)
    gravity = [[_capacity_shear(design, beam)[0]["end"][2] for beam in ("G0", "G1")] for design in (first, second)]
    assert gravity[0] == gravity[1]
    assert max(gravity[0]) == pytest.approx(by_statics, abs=0.06)
