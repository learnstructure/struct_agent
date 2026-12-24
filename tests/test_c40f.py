"""C40f: stations at the member loads, from the analysis to the design and the stamps; and the spectral part of the footing
reactions, from the analysis to the service combinations. Reference moments: equilibrium (kN, m)."""

import math

import pytest

from struct_agent import (
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    generate_load_combinations,
    run_analysis,
    run_design,
    set_seismic_criteria,
)
from struct_agent.tools.design import _service_results, service_result_keys
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.model_state import stale_reasons
from struct_core import DistributedLoad, ElementPointLoad, LoadPattern
from rsa_helpers import asce7_function
from tests.test_c37 import _ok
from tests.test_c40d import IMF, _bays, _designed

POSITION = 0.55


def _loaded_bay(dead, **load):
    project = _bays((9.0,), dead=dead, live=5.0)
    project.model.load_patterns[0].element_point_loads.append(
        ElementPointLoad(element_id="B00", position=POSITION, **load))
    return project, _designed(project, IMF)


def _at(project, case_id, station, component):
    return [getattr(f, component) for f in project.analysis_results[case_id].element_results["B00"].forces
            if f.station == pytest.approx(station, abs=1e-9)]


def _span_mu(design):
    """Mu (kip-in) at the bottom and at the top of the span, away from the supports."""
    return {f.face: f.mu for f in design.element_results["B00"].beam_flexure if f.location == "span"}


@pytest.mark.parametrize("load, moment, mu", [(200.0, 305.73, 3788.0), (100.0, 175.15, 2176.0)])
def test_the_design_has_the_peak_moment_under_a_point_load(load, moment, mu):
    """Without a station at the load the design took the larger moment of the stations 0.5 and 0.6: 3307 and 1982 kip-in."""
    project, design = _loaded_bay(10.0, fy=-load)
    assert _at(project, "DEAD", POSITION, "M3") == pytest.approx([moment, moment], abs=0.01)
    before, after = _at(project, "DEAD", POSITION, "V2")
    assert after - before == pytest.approx(load)
    assert _at(project, "LIVE", POSITION, "M3") == pytest.approx([22.28, 22.28], abs=0.01)  # a pattern without the load
    assert _span_mu(design)["bottom"] == pytest.approx(mu, abs=1.0)


def test_the_design_has_both_moments_at_a_concentrated_moment():
    """The moment jumps from 51.57 to -48.43 kN-m; the stations 0.5 and 0.6 have 45.88 and -42.74 kN-m."""
    project, design = _loaded_bay(0.001, mz=100.0)
    before, after = _at(project, "DEAD", POSITION, "M3")
    assert (before, after) == (pytest.approx(51.57, abs=0.01), pytest.approx(-48.43, abs=0.01))
    live = _at(project, "LIVE", POSITION, "M3")[0]
    kip_in = 8.850746
    mu = _span_mu(design)
    assert mu["bottom"] == pytest.approx((1.2 * before + 1.6 * live) * kip_in, abs=0.5)
    assert mu["top"] == pytest.approx(-1.4 * after * kip_in, abs=0.5)


def _spectrum_frame():
    """3D frame with one pair of spectrum cases on one modal case, and a time history. ``LIVE`` has a point load."""
    project = _ok(create_frame_model(fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5, num_stories=1,
                                     story_height=3.5, dimension="3d", slab_type="concrete_slab")).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=4.0))
    _ok(set_seismic_criteria(project, sds=0.6, sd1=0.4, s1=0.30, risk_category="II", system_type="rc_smf",
                             redundancy_factor=1.0))
    _ok(define_mass_source(project, name="MS", include_element_mass=True, factors={"Superimposed Dead": 1.0}))
    _ok(define_modal_analysis(project, "MODAL", num_modes=6, mass_source_id="MS"))
    function = asce7_function(project)
    _ok(define_response_spectrum_analysis(project, "RSX", "x", function, modal_case_id="MODAL", spectrum_scale=1.0))
    _ok(define_response_spectrum_analysis(project, "RSY", "y", function, modal_case_id="MODAL", spectrum_scale=1.0,
                                          paired_case_id="RSX"))
    beam = next(e.id for e in project.model.elements if str(e.id).startswith("B"))
    live = next(p for p in project.model.load_patterns if p.load_type == "live")
    live.element_point_loads.append(ElementPointLoad(element_id=beam, position=POSITION, fz=-20.0))
    live.element_loads.append(DistributedLoad(element_id=beam, wz=-1.0, start=0.15, end=0.62))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD", orthogonal_seismic=True))
    _ok(run_analysis(project))
    _ok(run_analysis(project, analysis_case_id="MODAL", analysis_type="modal"))
    _ok(run_response_spectrum(project, analysis_case_id="RSX", paired_case_id="RSY"))
    _ok(run_time_history(project, mass_source="MS", analysis_case_id="TH", direction="x", dt=0.02,
                         ground_motion=[0.05 * math.sin(2.0 * math.pi * i * 0.02) for i in range(50)]))
    _ok(run_design(project, design_case_id="D"))
    return project, beam, live


@pytest.fixture(scope="module")
def spectrum_frame():
    return _spectrum_frame()


def _all_reasons(project):
    return {key: stale_reasons(project, result) for key, result in project.analysis_results.items()}


def test_all_results_of_an_element_have_the_same_stations(spectrum_frame):
    project, beam, _ = spectrum_frame
    stations = {key: [f.station for f in result.element_results[beam].forces]
                for key, result in project.analysis_results.items() if result.element_results}
    assert {"Dead", "Live", "RSX", "RSY", "TH"} <= stations.keys()
    expected = [0.0, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.55, 0.55, 0.6, 0.62, 0.7, 0.8, 0.9, 1.0]
    assert all(values == pytest.approx(expected) for values in stations.values())


def test_a_moved_load_stales_every_result_with_member_forces(spectrum_frame):
    project, _, live = spectrum_frame
    assert not any(_all_reasons(project).values())
    load = live.element_point_loads[0]
    try:
        load.position = 0.45
        reasons = _all_reasons(project)
        assert reasons.pop("MODAL") == []
        assert reasons.pop("Live") == ["loads_changed", "load_positions_changed"]
        assert set(map(tuple, reasons.values())) == {("load_positions_changed",)}
        refused = run_design(project, design_case_id="D2")
        assert not refused.ok
        assert "stale (a member load was added, moved or removed" in refused.error.message
        assert "run_analysis" in refused.error.message and "run_response_spectrum" in refused.error.message
        assert stale_reasons(project, project.design_results["D"]) == ["model_changed"]
    finally:
        load.position = POSITION
    assert not any(_all_reasons(project).values())


def test_a_new_magnitude_stales_only_its_own_pattern_and_the_design(spectrum_frame):
    project, _, live = spectrum_frame
    load = live.element_point_loads[0]
    try:
        load.fz = -25.0
        assert {key: r for key, r in _all_reasons(project).items() if r} == {"Live": ["loads_changed"]}
        assert stale_reasons(project, project.design_results["D"]) == ["model_changed"]
    finally:
        load.fz = -20.0


def test_a_mass_pattern_stales_the_dynamic_results(spectrum_frame):
    """The mass source turns Superimposed Dead into mass."""
    project, *_ = spectrum_frame
    load = next(p for p in project.model.load_patterns if p.id == "Superimposed Dead").element_loads[0]
    original = load.wz
    try:
        load.wz = 1.1 * original
        stale = {key for key, r in _all_reasons(project).items() if r}
        assert stale == {"Superimposed Dead", "MODAL", "RSX", "RSY", "TH"}
    finally:
        load.wz = original


def test_service_combinations_give_both_signs_of_the_vertical_reaction(spectrum_frame):
    """+E and -E: P_S +- P_E; both keep the opposite branch S - E of the horizontal forces and of the moments."""
    project, *_ = spectrum_frame
    results, _ = _service_results(project, service_result_keys(project, ("RSX", "RSY")))
    combinations = {r.analysis_case_id: r for r in results}
    plus, minus = "ASD_1.084D+0.7EQ_X_RSA", "ASD_1.084D-0.7EQ_X_RSA"
    for support in project.model.supports:
        node = support.node_id
        e = project.analysis_results["RSX"].node_results[node].reaction
        up, down = (combinations[c].node_results[node] for c in (plus, minus))
        assert up.reaction.fz - down.reaction.fz == pytest.approx(2 * 0.7 * e.fz)
        for key, nr in ((plus, up), (minus, down)):
            other = nr.reversed_spectral_reactions[key]
            assert other.fz == nr.reaction.fz
            for component in ("fx", "fy", "mx", "my", "mz"):
                difference = abs(getattr(nr.reaction, component) - getattr(other, component))
                assert difference == pytest.approx(2 * 0.7 * getattr(e, component), abs=1e-9)


@pytest.mark.parametrize("dimension", ["2d", "3d"])
def test_a_time_history_holds_the_ground_motion_alone(dimension):
    """The response is linear in the ground motion and does not depend on the loads. In 3D the gravity of all patterns was in it."""
    project = _ok(create_frame_model(fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5, num_stories=1, story_height=3.5,
                                     dimension=dimension)).data["project"]
    _ok(define_mass_source(project, name="MS", include_element_mass=True, factors={}))
    beams = [e.id for e in project.model.elements if str(e.id).startswith("B")]
    gravity = "wz" if dimension == "3d" else "wy"

    def peaks(load, amplitude):
        project.model.load_patterns = [LoadPattern(id="L", load_type="live", element_loads=[
            DistributedLoad(element_id=beam, **{gravity: load}) for beam in beams])]
        _ok(run_time_history(project, mass_source="MS", analysis_case_id="TH", direction="x", dt=0.02,
                             ground_motion=[amplitude * math.sin(2.0 * math.pi * i * 0.02) for i in range(50)]))
        return [getattr(f, name) for er in project.analysis_results["TH"].element_results.values() for f in er.forces
                for name in ("P", "V2", "V3", "T", "M2", "M3")]

    reference = peaks(-20.0, 0.05)
    assert max(reference) > 1.0
    assert peaks(-20.0, 0.10) == pytest.approx([2.0 * value for value in reference], abs=1e-9 * max(reference))
    assert peaks(-40.0, 0.05) == pytest.approx(reference, abs=1e-9 * max(reference))
