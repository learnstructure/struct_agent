"""C23. The run inputs travel with every result created by the same ad hoc call."""
import json
from pathlib import Path

import pytest
from struct_core import Project
from structdyn import GroundMotion
from tests.test_modal_case import _cantilever_project
from tests.test_rsa_case import _frame_3d
from struct_agent.tools.model_state import is_current, stale_reasons
from tests.test_criteria_staleness import (
    ACC, DT, CRITERIA_2D, USER_SPECTRUM, _frame_2d, define_modal_analysis, define_response_spectrum_analysis,
    run_analysis, run_design, run_response_spectrum, run_time_history, set_seismic_criteria,
)
from rsa_helpers import run_design_rsa


def frame():
    p = _frame_2d()
    assert set_seismic_criteria(p, **CRITERIA_2D).ok
    return p


def spectrum(p, curve, *, mass_source="MS_ASCE7", **kw):
    out = run_response_spectrum(p, mass_source=mass_source, analysis_case_id="RU", spectrum_curve=curve, **kw)
    assert out.ok, out.error
    return p.analysis_results["RU"]


def test_curve_repeat_and_replacement():
    p = frame()
    first = spectrum(p, USER_SPECTRUM)
    repeat = spectrum(p, USER_SPECTRUM, direction="x")
    assert first.case_fingerprint == repeat.case_fingerprint
    changed = spectrum(p, [(t, 2 * a) for t, a in USER_SPECTRUM])
    assert is_current(p, changed)
    assert first.case_fingerprint != changed.case_fingerprint
    restored = Project.model_validate_json(p.model_dump_json())
    assert is_current(restored, restored.analysis_results["RU"])
    assert first.case_fingerprint == spectrum(p, USER_SPECTRUM).case_fingerprint


@pytest.mark.parametrize("option", [{"spectrum_scale": 1.1}, {"damping_ratio": 0.03}, {"modal_combination": "SRSS"}])
def test_every_rsa_output(option):
    p = frame()
    old = spectrum(p, USER_SPECTRUM)
    new = spectrum(p, USER_SPECTRUM, **option)
    assert old.case_fingerprint != new.case_fingerprint
    assert p.analysis_results["RU"].case_fingerprint == new.case_fingerprint


def test_callable_samples():
    p = frame()
    ordinate = 0.3
    def curve(t):
        return ordinate
    old = spectrum(p, curve)
    assert spectrum(p, curve).case_fingerprint == old.case_fingerprint
    ordinate *= 2
    assert spectrum(p, curve).case_fingerprint != old.case_fingerprint


@pytest.mark.parametrize("record", [ACC, GroundMotion(ACC, DT, scale_factor=9.80665)])
def test_record_scale_and_envelope(record):
    p = frame()
    assert run_time_history(p, mass_source=p.model.mass_sources[0].id, analysis_case_id="TH", ground_motion=record, dt=DT).ok
    prior = p.analysis_results["TH"]
    assert run_time_history(p, mass_source=p.model.mass_sources[0].id, analysis_case_id="TH", ground_motion=record, dt=DT, record_scale=2.).ok
    latest = p.analysis_results["TH"]
    assert latest.case_fingerprint != prior.case_fingerprint
    assert is_current(p, latest) and not is_current(p, prior)
    assert stale_reasons(p, prior) == ["run_inputs_changed"]
    assert "dynamic_envelope" not in p.analysis_results


def history(p, record, amplitude):
    out = run_time_history(p, mass_source=p.model.mass_sources[0].id, analysis_case_id="TH", ground_motion=record, dt=DT, record_scale=amplitude)
    assert out.ok, out.error
    return out.data


def test_c24_linear_response_and_stamp():
    p = frame()
    gm = GroundMotion(ACC, DT, name="pulse", component="hor1", scale_factor=9.80665)
    first = history(p, gm, 1)
    doubled = history(p, gm, 2)
    prior = p.analysis_results["TH"]
    array = history(p, ACC, 2)
    assert doubled["peak_base_shear"] == pytest.approx(2 * first["peak_base_shear"])
    assert doubled["peak_base_shear"] == pytest.approx(array["peak_base_shear"])
    assert prior.case_fingerprint == p.analysis_results["TH"].case_fingerprint
    assert doubled["ground_motion"] == "pulse"
    assert gm.scale_factor == 9.80665 and gm.acc_g.tolist() == ACC


@pytest.mark.parametrize("units,g", [("kN, m", 9.80665), ("kip, in", 9.80665 / 0.0254)])
def test_c24_object_in_g(units, g):
    p = _cantilever_project(units=units, dimension="2D", mass_mode="tip", n_elements=1)
    gm = GroundMotion(ACC, DT, scale_factor=1)
    data = history(p, gm, 2)
    assert data["pga"] == pytest.approx(max(map(abs, ACC)) * g * 2)
    assert data["peak_base_shear"] == pytest.approx(history(p, ACC, 2)["peak_base_shear"])
    assert gm.scale_factor == 1 and gm.acc_g.tolist() == ACC


@pytest.mark.parametrize("form", ["array", "file", "event", "object"])
def test_c24_factors(form, tmp_path):
    path = tmp_path / "motion.csv"
    path.write_text("t,g\n" + "".join(f"{i * DT},{a}\n" for i, a in enumerate(ACC)))
    record = {"array": ACC, "file": path, "event": "elcentro",
              "object": GroundMotion(ACC, DT, scale_factor=9.80665)}[form]
    p = frame()
    first = history(p, record, 1)
    data = history(p, record, 2)
    assert data["pga"] == pytest.approx(2 * first["pga"])
    assert data["unit_conversion"] == 9.80665
    assert data["record_scale"] == 2
    assert data["acceleration_scale_factor"] == 19.6133


def test_c24_mismatched_object():
    p = _cantilever_project(units="kip, in", dimension="2D", mass_mode="tip", n_elements=1)
    out = run_time_history(p, mass_source=p.model.mass_sources[0].id, analysis_case_id="TH", ground_motion=GroundMotion(ACC, DT, scale_factor=9.81))
    assert not out.ok and not p.analysis_results
    assert out.error.message == (
        f"GroundMotion.scale_factor is 9.81. The model requires {9.80665 / 0.0254} in/s² per g. "
        "Build the record in g with scale_factor = 1 for automatic conversion or match the model's units."
    )


def test_c24_removed_keyword():
    with pytest.raises(TypeError, match="unexpected keyword argument 'scale_factor'"):
        run_time_history(frame(), mass_source="MS_ASCE7", analysis_case_id="TH", ground_motion=ACC, dt=DT, scale_factor=2)


def recorded_rsa(p, record, scale, **kw):
    out = run_response_spectrum(p, mass_source=p.model.mass_sources[0].id, analysis_case_id="RS", direction="x",
                                ground_motion=record, spectrum_scale=scale, **kw)
    assert out.ok, out.error
    return out.data


@pytest.mark.parametrize("make_frame", [frame, _frame_3d])
@pytest.mark.parametrize("conversion", [1., 9.80665])
def test_c25_recorded_rsa(make_frame, conversion):
    p = make_frame()
    gm = GroundMotion(ACC, DT, scale_factor=conversion)
    first = recorded_rsa(p, gm, 1)
    second = recorded_rsa(p, gm, 2)
    assert second["combined_base_shear"] == pytest.approx(2 * first["combined_base_shear"])
    for scale, data in [(1, first), (2, second)]:
        array = recorded_rsa(p, ACC, scale, dt=DT)
        assert data["combined_base_shear"] == pytest.approx(array["combined_base_shear"])
        assert data["unit_conversion"] == 9.80665
        assert data["spectrum_scale"] == scale
        assert data["acceleration_scale_factor"] == {"x": 9.80665 * scale}
    assert gm.scale_factor == conversion and gm.acc_g.tolist() == ACC


def test_c25_stamp_uses_effective_motion():
    p = frame()
    gm = GroundMotion(ACC, DT, scale_factor=9.80665)
    recorded_rsa(p, gm, 1)
    old = p.analysis_results["RS"]
    recorded_rsa(p, gm, 2)
    latest = p.analysis_results["RS"]
    assert old.case_fingerprint != latest.case_fingerprint
    assert stale_reasons(p, old) == ["run_inputs_changed"]
    recorded_rsa(p, GroundMotion(ACC, DT, scale_factor=1), 2)
    assert latest.case_fingerprint == p.analysis_results["RS"].case_fingerprint
    recorded_rsa(p, ACC, 2, dt=DT)
    assert is_current(p, latest)


def test_c25_kip_in():
    p = _cantilever_project(units="kip, in", dimension="2D", mass_mode="tip", n_elements=1)
    g = 9.80665 / 0.0254
    array = recorded_rsa(p, ACC, 2, dt=DT)
    for factor in (1, g):
        data = recorded_rsa(p, GroundMotion(ACC, DT, scale_factor=factor), 2)
        assert data["unit_conversion"] == g
        assert data["acceleration_scale_factor"] == {"x": 2 * g}
        assert data["combined_base_shear"] == pytest.approx(array["combined_base_shear"])


@pytest.mark.parametrize("dt", [None, 0, -DT, float("nan")])
def test_c25_array_requires_valid_step(dt):
    p = frame()
    out = run_response_spectrum(p, mass_source="MS_ASCE7", analysis_case_id="RS", ground_motion=ACC, dt=dt)
    assert not out.ok and "dt" in out.error.message and not p.analysis_results


def test_c25_wrong_conversion():
    p = frame()
    gm = GroundMotion(ACC, DT, scale_factor=386.09)
    th = run_time_history(p, mass_source=p.model.mass_sources[0].id, analysis_case_id="TH", ground_motion=gm)
    rsa = run_response_spectrum(p, mass_source="MS_ASCE7", analysis_case_id="RS", ground_motion=gm, spectrum_scale=2)
    assert not rsa.ok and not p.analysis_results
    assert rsa.error.message == th.error.message
    assert "386.09" in rsa.error.message and "9.80665" in rsa.error.message


@pytest.mark.parametrize("kind", ["file", "event"])
def test_c25_file_and_event(kind, tmp_path):
    record = "elcentro"
    if kind == "file":
        record = tmp_path / "motion.csv"
        record.write_text("t,g\n" + "".join(f"{i * DT},{a}\n" for i, a in enumerate(ACC)))
    p = frame()
    first = recorded_rsa(p, record, 1)
    second = recorded_rsa(p, record, 2)
    assert second["combined_base_shear"] == pytest.approx(2 * first["combined_base_shear"])
    assert second["unit_conversion"] == 9.80665
    assert second["acceleration_scale_factor"] == {"x": 19.6133}


def test_c25_design_level_user_function_is_reduced_by_r_over_i_e():
    """D27 S3a: an ad hoc run is elastic; a design-level user spectrum is a user function named by a stored case with
    a design block, its modal response divided by R/I_e (§12.9.1.2) before the §12.9.1.4 scaling."""
    from rsa_helpers import user_function

    p = frame()
    elastic = spectrum(p, USER_SPECTRUM, direction="x")
    elastic_v = p.analysis_results["RU"]
    fid = user_function(p, USER_SPECTRUM)
    assert define_response_spectrum_analysis(p, "RD", "x", fid, design={}).ok
    out = run_response_spectrum(p, mass_source="MS_ASCE7", analysis_case_id="RD")
    assert out.ok, out.error
    assert out.data["acceleration_scale_factor"] == {"x": pytest.approx(9.80665 / 8)}
    vt = p.analysis_results["RD"].rsa_summary.direction("x").scaling.modal_base_shear
    assert vt == pytest.approx(elastic_v.rsa_summary.direction("x").base_shear / 8, rel=1e-9)
    assert elastic is not None


def test_modal_modes_independent_of_rsa():
    p = frame()
    assert run_analysis(p, mass_source="MS_ASCE7", analysis_type="modal", analysis_case_id="M", num_modes=2).ok
    old = p.analysis_results["M"]
    rsa = spectrum(p, USER_SPECTRUM)
    assert run_analysis(p, mass_source="MS_ASCE7", analysis_type="modal", analysis_case_id="M", num_modes=3).ok
    assert old.case_fingerprint != p.analysis_results["M"].case_fingerprint
    assert is_current(p, rsa)  # RSA solves its own modes


def test_static_weight_and_pattern():
    p = frame()
    def run(pattern, weight):
        assert run_analysis(p, pattern_id=pattern, include_self_weight=weight).ok
        return p.analysis_results[pattern].case_fingerprint
    assert len({run("Dead", True), run("Dead", False), run("Live", True)}) == 3


def test_bidirectional_ax_and_named_modal_definition():
    from tests.test_rsa_case import _frame_3d

    p = _frame_3d()
    assert define_modal_analysis(p, "MOD", mass_source_id="MS_ASCE7", num_modes=6).ok

    def run(ax, **options):
        out = run_design_rsa(p, analysis_case_id="R", direction="both",
                             modal_case_id="MOD", eccentricity_ratio=0.05, diaphragm_ax=ax, **options)
        assert out.ok, out.error
        return tuple(p.analysis_results[k].case_fingerprint for k in ("R_X", "R_Y"))

    first = run({"D1": 1., "D2": 1.3})
    assert run({"D1": 1., "D2": 1.3}, n_modes=6) == first  # the same definition, the same stamps
    assert run({"D1": 1., "D2": 1.2}) != first
    assert define_modal_analysis(p, "MOD", mass_source_id="MS_ASCE7", num_modes=5).ok
    assert stale_reasons(p, p.analysis_results["R_X"]) == ["case_definition_changed"]
