"""Regression tests for Core cleanup: C27 (bidirectional recorded-motion RSA), approved 0.1% GroundMotion
gravity tolerance, migrate_mass_source / analysis_case_statuses round-trip fixes, and design_code validation."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from struct_agent import (
    analysis_case_statuses,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    run_analysis,
    run_design,
)
from struct_agent.tools.diaphragms import define_rigid_diaphragms
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.loads import apply_gravity_loads, apply_seismic_loads, generate_load_combinations
from struct_agent.tools.mass_sources import migrate_mass_source
from struct_agent.tools.model import create_frame_model, load_project
from struct_agent.tools.model_state import is_current
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from struct_core import DistributedLoad, LoadCase, Project, parse_units
from structdyn import GroundMotion

from test_rsa_case import _frame_2d, _frame_3d
from test_run_inputs import ACC, DT

FIXTURE_PRE_D17 = Path(__file__).parent / "fixtures" / "project_saved_before_d17.json"


def _compare_element_results(actual: dict, expected: dict) -> None:
    assert set(actual.keys()) == set(expected.keys())
    for eid in actual:
        a, e = actual[eid], expected[eid]
        assert a.max_axial == pytest.approx(e.max_axial, rel=1e-9, abs=1e-9)
        assert a.max_shear == pytest.approx(e.max_shear, rel=1e-9, abs=1e-9)
        assert a.max_moment == pytest.approx(e.max_moment, rel=1e-9, abs=1e-9)
        assert len(a.forces) == len(e.forces)
        for sa, se in zip(a.forces, e.forces):
            for field in ("P", "V2", "V3", "T", "M2", "M3"):
                assert getattr(sa, field) == pytest.approx(getattr(se, field), rel=1e-9, abs=1e-9)


def test_c27_bidirectional_3d_recorded_rsa_matches_separate_runs_and_stamps_both():
    p_x = _frame_3d()
    p_y = _frame_3d()
    p_both = _frame_3d()

    rx = run_response_spectrum(
        p_x, analysis_case_id="RSA", spectrum="user", ground_motion="elcentro",
        direction="x", envelope_to_design=False,
    )
    ry = run_response_spectrum(
        p_y, analysis_case_id="RSA", spectrum="user", ground_motion="elcentro",
        direction="y", envelope_to_design=False,
    )
    rb = run_response_spectrum(
        p_both, analysis_case_id="RSA", spectrum="user", ground_motion="elcentro",
        direction="both", envelope_to_design=False,
    )
    assert rx.ok, rx.error
    assert ry.ok, ry.error
    assert rb.ok, rb.error

    vx_single = rx.data["base_shear_by_direction"]["x"]
    vy_single = ry.data["base_shear_by_direction"]["y"]
    assert rb.data["base_shear_by_direction"]["x"] == pytest.approx(vx_single, rel=1e-9)
    assert rb.data["base_shear_by_direction"]["y"] == pytest.approx(vy_single, rel=1e-9)
    assert vy_single != pytest.approx(vx_single, rel=1e-3)
    assert rb.data["base_shear_by_direction"]["y"] == pytest.approx(240.0384, abs=1e-2)

    _compare_element_results(
        p_both.analysis_results["RSA_EX"].element_results,
        p_x.analysis_results["RSA_EX"].element_results,
    )
    _compare_element_results(
        p_both.analysis_results["RSA_EY"].element_results,
        p_y.analysis_results["RSA_EY"].element_results,
    )

    # C23 ad hoc run-input stamp captures both directional components deterministically
    p_both_2 = _frame_3d()
    rb2 = run_response_spectrum(
        p_both_2, analysis_case_id="RSA", spectrum="user", ground_motion="elcentro",
        direction="both", envelope_to_design=False,
    )
    assert rb2.ok, rb2.error
    assert p_both.analysis_results["RSA"].case_fingerprint == p_both_2.analysis_results["RSA"].case_fingerprint

    p_north = _frame_3d()
    rn = run_response_spectrum(
        p_north, analysis_case_id="RSA", spectrum="user", ground_motion="northridge",
        direction="both", envelope_to_design=False,
    )
    assert rn.ok, rn.error
    assert p_both.analysis_results["RSA"].case_fingerprint != p_north.analysis_results["RSA"].case_fingerprint


def test_c27_bidirectional_refuses_single_component_or_missing_hor2(tmp_path):
    csv_path = tmp_path / "single.csv"
    csv_path.write_text("t,g\n" + "".join(f"{i * DT},{a}\n" for i, a in enumerate(ACC)))

    cases = [
        ("elcentro:hor1", None, None),
        ("elcentro/hor2", None, None),
        ("elcentro", "hor1", None),
        ("elcentro_chopra", None, None),
        (str(csv_path), None, None),
        (ACC, None, DT),
        (GroundMotion(ACC, DT, scale_factor=1.0), None, None),
    ]
    for gm, comp, dt in cases:
        proj = _frame_3d()
        res = run_response_spectrum(
            proj, analysis_case_id="RSA_BAD", spectrum="user", ground_motion=gm,
            component=comp, dt=dt, direction="both", envelope_to_design=False,
        )
        assert not res.ok, f"Expected refusal for ground_motion={gm!r}, component={comp!r}"
        assert not proj.analysis_results

    # Single-direction Y on a single-component event lacking hor2 is also refused
    proj_y = _frame_3d()
    res_y = run_response_spectrum(
        proj_y, analysis_case_id="RSA_CHOPRA_Y", spectrum="user", ground_motion="elcentro_chopra",
        direction="y", envelope_to_design=False,
    )
    assert not res_y.ok
    assert not proj_y.analysis_results


def test_ground_motion_gravity_tolerance_0p1_percent():
    # kN, m: exact g = 9.80665; 9.81 differs by 0.034% (accepted); 9.7 (1.09%) and 386.4 (refused)
    p_ref = _frame_2d()
    p_tol = _frame_2d()

    th_ref = run_time_history(p_ref, analysis_case_id="TH", ground_motion=GroundMotion(ACC, DT, scale_factor=1.0))
    th_tol = run_time_history(p_tol, analysis_case_id="TH", ground_motion=GroundMotion(ACC, DT, scale_factor=9.81))
    assert th_ref.ok, th_ref.error
    assert th_tol.ok, th_tol.error
    assert th_tol.data["unit_conversion"] == pytest.approx(9.80665, rel=1e-12)
    assert th_tol.data["acceleration_scale_factor"] == pytest.approx(9.80665, rel=1e-12)
    assert th_tol.data["peak_base_shear"] == pytest.approx(th_ref.data["peak_base_shear"], rel=1e-9)

    rsa_ref = run_response_spectrum(
        p_ref, analysis_case_id="RS", spectrum="user", direction="x",
        ground_motion=GroundMotion(ACC, DT, scale_factor=1.0), envelope_to_design=False,
    )
    rsa_tol = run_response_spectrum(
        p_tol, analysis_case_id="RS", spectrum="user", direction="x",
        ground_motion=GroundMotion(ACC, DT, scale_factor=9.81), envelope_to_design=False,
    )
    assert rsa_ref.ok, rsa_ref.error
    assert rsa_tol.ok, rsa_tol.error
    assert rsa_tol.data["unit_conversion"] == pytest.approx(9.80665, rel=1e-12)
    assert rsa_tol.data["acceleration_scale_factor"] == {"x": pytest.approx(9.80665, rel=1e-12)}
    assert rsa_tol.data["combined_base_shear"] == pytest.approx(rsa_ref.data["combined_base_shear"], rel=1e-9)

    for bad_sf in (9.7, 386.4):
        p_bad = _frame_2d()
        gm_bad = GroundMotion(ACC, DT, scale_factor=bad_sf)
        assert not run_time_history(p_bad, analysis_case_id="TH", ground_motion=gm_bad).ok
        assert not run_response_spectrum(
            p_bad, analysis_case_id="RS", spectrum="user", direction="x",
            ground_motion=gm_bad, envelope_to_design=False,
        ).ok
        assert not p_bad.analysis_results

    # kip, in: exact g = 386.08858...; 386.4 differs by 0.081% (accepted); 9.81 (refused)
    p_in = create_frame_model(fc=4.0, num_bays=1, bay_width=240.0, num_stories=1, story_height=144.0,
                              units="kip, in", dimension="2d").data["project"]
    assert run_time_history(p_in, analysis_case_id="TH_IN", ground_motion=GroundMotion(ACC, DT, scale_factor=386.4)).ok
    assert not run_time_history(p_in, analysis_case_id="TH_BAD", ground_motion=GroundMotion(ACC, DT, scale_factor=9.81)).ok


def _analyzed_post_d17_project(*, user_edited_active: bool = False):
    p = create_frame_model(
        bays_x=2, bay_width_x=6.0, bays_y=1, bay_width_y=5.0, num_stories=2, story_height=3.5,
        fc=28000.0, units="kN, m", dimension="3d", support_type="fixed",
    ).data["project"]
    assert define_rigid_diaphragms(p, "all", slab_type="concrete_slab", diaphragm_opening_ratio=None).ok
    assert apply_gravity_loads(p, occupancy="office", superimposed_dead=1.5, include_self_weight=True,
                               allow_partial_floor=False).ok
    assert set_seismic_criteria(
        p, sds=0.8, sd1=0.45, s1=0.45, tl=8.0, site_class="D",
        system_type_x="rc_smf", system_type_y="rc_smf",
        redundancy_factor_x=1.0, redundancy_factor_y=1.0,
    ).ok
    if user_edited_active:
        assert define_mass_source(
            p, name="USER_MS", factors={"Superimposed Dead": 1.0},
            include_element_mass=True, include_added_mass=True,
        ).ok
    # Explicitly store mass_source_id=None on MODAL and ELF patterns (meaning "active source at run time")
    assert define_modal_analysis(p, case_id="MODAL").ok
    idx = next(i for i, ac in enumerate(p.model.analysis_cases) if ac.id == "MODAL")
    p.model.analysis_cases[idx] = p.model.analysis_cases[idx].model_copy(update={"mass_source_id": None})
    assert apply_seismic_loads(p, direction="both", distribution="face").ok
    assert run_analysis(p, analysis_case_id="envelope", solver="fem3d", analysis_type="static").ok
    assert run_analysis(p, analysis_case_id="MODAL", solver="fem3d", analysis_type="modal").ok
    return p


@pytest.mark.parametrize("user_edited_active", [False, True])
def test_migrate_mass_source_preserves_post_d17_active_registered_source(tmp_path, user_edited_active):
    proj = _analyzed_post_d17_project(user_edited_active=user_edited_active)
    assert migrate_mass_source(proj) == []
    modal = next(ac for ac in proj.model.analysis_cases if ac.id == "MODAL")
    assert modal.mass_source_id is None
    checked_elf = []
    for lc in proj.model.load_cases:
        if lc.elf_record is not None and lc.elf_record.inputs is not None:
            assert lc.elf_record.inputs.mass_source_id is None
            checked_elf.append(lc.id)
    assert len(checked_elf) >= 2

    saved = tmp_path / "post_d17.json"
    saved.write_text(proj.model_dump_json(), encoding="utf-8")
    loaded_res = load_project(str(saved))
    assert loaded_res.ok, loaded_res.error
    loaded = loaded_res.data["project"]
    assert not any("saved before December 2026" in m for m in loaded_res.data.get("messages", []))

    modal_loaded = next(ac for ac in loaded.model.analysis_cases if ac.id == "MODAL")
    assert modal_loaded.mass_source_id is None
    loaded_elf = []
    for lc in loaded.model.load_cases:
        if lc.elf_record is not None and lc.elf_record.inputs is not None:
            assert lc.elf_record.inputs.mass_source_id is None
            loaded_elf.append(lc.id)
    assert loaded_elf == checked_elf
    for key, res in loaded.analysis_results.items():
        assert is_current(loaded, res), f"Result {key!r} unexpectedly stale after load_project"


def test_migrate_mass_source_still_migrates_pre_d17_fixture():
    raw = json.loads(FIXTURE_PRE_D17.read_text(encoding="utf-8"))
    assert raw["model"]["mass_source"] is None and raw["model"]["mass_sources"] == []
    loaded_res = load_project(str(FIXTURE_PRE_D17))
    assert loaded_res.ok, loaded_res.error
    loaded = loaded_res.data["project"]
    assert loaded.model.mass_source is not None
    assert loaded.model.mass_source.id == "MS_ASCE7"
    assert any("saved before December 2026 (decision D17)" in m for m in loaded_res.data["messages"])


def test_analysis_case_statuses_dedups_dynamic_envelope_after_json_roundtrip():
    p = _frame_3d()
    assert define_rigid_diaphragms(p, "all", slab_type="concrete_slab", diaphragm_opening_ratio=None).ok
    assert define_modal_analysis(p, case_id="MODAL").ok
    assert define_response_spectrum_analysis(p, "RSX", "X", "design", modal_case_id="MODAL").ok
    assert define_response_spectrum_analysis(p, "RSY", "Y", "design", modal_case_id="MODAL", paired_case_id="RSX").ok
    rsa = run_response_spectrum(p, analysis_case_id="RSX", paired_case_id="RSY", solver="fem3d")
    assert rsa.ok, rsa.error
    assert "RSX_design" in p.analysis_results and "dynamic_envelope" in p.analysis_results

    before_rows = analysis_case_statuses(p).data["rows"]
    assert all(r["case_id"] != "dynamic_envelope" for r in before_rows)
    design_before = next(r for r in before_rows if r["case_id"] == "RSX_design")
    assert "dynamic_envelope" in design_before["result_keys"]

    reloaded = Project.model_validate_json(p.model_dump_json())
    assert reloaded.analysis_results["dynamic_envelope"] is not reloaded.analysis_results["RSX_design"]
    after_rows = analysis_case_statuses(reloaded).data["rows"]
    assert after_rows == before_rows

    # Order independence: dynamic_envelope appearing before RSX_design in analysis_results
    reordered = {}
    reordered["dynamic_envelope"] = reloaded.analysis_results["dynamic_envelope"]
    for k, v in reloaded.analysis_results.items():
        if k != "dynamic_envelope":
            reordered[k] = v
    reloaded.analysis_results = reordered
    reordered_rows = analysis_case_statuses(reloaded).data["rows"]
    assert all(r["case_id"] != "dynamic_envelope" for r in reordered_rows)
    design_reordered = next(r for r in reordered_rows if r["case_id"] == "RSX_design")
    assert set(design_reordered["result_keys"]) == set(design_before["result_keys"])


def test_run_design_refuses_unrecognized_design_code_and_stores_nothing():
    p = _frame_2d()
    assert generate_load_combinations(p).ok
    assert run_analysis(p, analysis_case_id="S").ok
    res = run_design(p, design_case_id="D_BAD", design_code="unrecognized")
    assert not res.ok
    assert "ACI 318-19" in res.error.message and "ACI 318-25" in res.error.message
    assert not p.design_results
    assert not p.detailing_results
