"""C32 tests for struct_agent: case-only stored results, set_second_order_method, on-demand evaluation."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from struct_agent import (
    analysis_case_statuses,
    apply_aci_stiffness_modifiers,
    apply_gravity_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    generate_load_combinations,
    inspect_analysis_results,
    run_analysis,
    run_design,
    run_time_history,
    set_seismic_criteria,
)
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.model_state import is_current
from rsa_helpers import asce7_function


def _rsa_3d_project(*, with_diaphragm: bool = True, cracked: bool = True):
    proj = create_frame_model(
        fc=30000.0,
        bays_x=1,
        bays_y=1,
        bay_width_x=6.0,
        bay_width_y=6.0,
        num_stories=1,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab" if with_diaphragm else "none",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=4.0).ok
    if cracked:
        assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert set_seismic_criteria(
        proj, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0
    ).ok
    assert define_mass_source(proj, name="MS1", include_element_mass=True, factors={"Dead": 1.0}).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(
        proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=25.0
    ).ok
    assert define_response_spectrum_analysis(
        proj, "RSY", "y", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=25.0, paired_case_id="RSX"
    ).ok
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    return proj


def test_stored_keys_are_case_ids_only_across_all_analyses():
    proj = _rsa_3d_project(with_diaphragm=True, cracked=True)
    expected_static = {lc.id for lc in proj.model.load_patterns}

    ra = run_analysis(proj)
    assert ra.ok, ra.error
    assert set(proj.analysis_results) == expected_static
    assert "envelope" not in proj.analysis_results
    assert "Total" not in proj.analysis_results
    assert "Static" not in proj.analysis_results

    rs = run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY")
    assert rs.ok, rs.error
    assert set(proj.analysis_results) == expected_static | {"RSX", "RSY"}
    assert "dynamic_envelope" not in proj.analysis_results
    assert "RSX_design" not in proj.analysis_results
    for cid, d in (("RSX", "x"), ("RSY", "y")):
        res = proj.analysis_results[cid]
        assert res.rsa_torsion is not None
        assert res.rsa_centered_result is not None
        assert res.rsa_static_torsion_result is not None
        assert res.rsa_summary is not None
        assert res.drift_stability is not None
        assert res.rsa_pattern_flexibility is not None and d in res.rsa_pattern_flexibility
    assert rs.data["flexibility_solves"] == 2

    th = run_time_history(proj, mass_source="MS_ASCE7", analysis_case_id="TH1", ground_motion="elcentro", direction="x")
    assert th.ok, th.error
    assert set(proj.analysis_results) == expected_static | {"RSX", "RSY", "TH1"}
    assert "dynamic_envelope" not in proj.analysis_results


def test_set_second_order_method_refuses_uncracked_and_preserves_analysis_currency():
    from struct_agent import set_second_order_method

    gross = _rsa_3d_project(with_diaphragm=True, cracked=False)
    ref = set_second_order_method(gross, "aci_moment_magnification")
    assert not ref.ok
    assert "cracked" in ref.error.message.lower()
    assert gross.design_preferences.second_order_method is None

    proj = _rsa_3d_project(with_diaphragm=True, cracked=True)
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok
    assert run_design(proj, design_case_id="D1").ok
    assert is_current(proj, proj.design_results["D1"])

    sw = set_second_order_method(proj, "aci_moment_magnification")
    assert sw.ok, sw.error
    assert all(is_current(proj, r) for r in proj.analysis_results.values())
    assert not is_current(proj, proj.design_results["D1"])


def test_inspect_analysis_results_evaluates_combinations_and_statuses_track_deps():
    proj = _rsa_3d_project(with_diaphragm=False, cracked=True)
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok

    ins = inspect_analysis_results(proj, "ENV_STRENGTH")
    assert ins.ok, ins.error
    assert ins.data["evaluated"] is True
    assert ins.data["combination_type"] == "envelope"
    assert "ENV_STRENGTH" not in proj.analysis_results

    st = analysis_case_statuses(proj)
    assert st.ok, st.error
    combo_map = {c["combination_id"]: c for c in st.data["combinations"]}
    assert combo_map["ENV_STRENGTH"]["status"] == "current"


def test_run_design_refuses_env_strength_and_does_zero_fem_solves():
    proj = _rsa_3d_project(with_diaphragm=True, cracked=True)
    assert run_analysis(proj).ok
    assert run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY").ok

    ref = run_design(proj, design_case_id="BAD", combination_ids=["ENV_STRENGTH"])
    assert not ref.ok
    assert "envelope" in ref.error.message.lower()

    with patch("fem2d.structure.Structure.solve") as s2, patch("fem3d.structure.Structure.solve") as s3:
        ok = run_design(proj, design_case_id="D1")
        assert ok.ok, ok.error
        assert s2.call_count == 0
        assert s3.call_count == 0
    # source_analysis_stamps holds case IDs only
    stamps = proj.design_results["D1"].source_analysis_stamps
    assert set(stamps) <= set(proj.analysis_results)
    assert "ENV_STRENGTH" not in stamps


# ── C32 correction round (B1, B2) ────────────────────────────────────────────


def _b1_reviewer_probe_frame():
    """Exact reviewer probe 3D frame from C32 review B1."""
    proj = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=1,
        bay_width_x=6.0,
        bay_width_y=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=4.0).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert set_seismic_criteria(
        proj, sds=0.6, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf", redundancy_factor=1.0
    ).ok
    assert define_mass_source(
        proj,
        name="MS1",
        include_element_mass=True,
        factors={"Dead": 1.0, "Superimposed Dead": 1.0},
    ).ok
    assert define_modal_analysis(proj, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(
        proj, "RSX", "x", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=25.0
    ).ok
    assert define_response_spectrum_analysis(
        proj, "RSY", "y", asce7_function(proj), modal_case_id="MODAL", spectrum_scale=25.0, paired_case_id="RSX"
    ).ok
    assert generate_load_combinations(proj, standard="ACI318_LRFD", orthogonal_seismic=True).ok
    return proj


def test_b1_fresh_project_rsa_runs_static_first_and_computes_full_px():
    fresh = _b1_reviewer_probe_frame()
    ref = fresh.model_copy(deep=True)
    assert run_analysis(ref).ok
    rs_ref = run_response_spectrum(ref, analysis_case_id="RSX", paired_case_id="RSY")
    assert rs_ref.ok, rs_ref.error

    rs_fresh = run_response_spectrum(fresh, analysis_case_id="RSX", paired_case_id="RSY")
    assert rs_fresh.ok, rs_fresh.error

    all_pattern_ids = [str(lc.id) for lc in fresh.model.load_patterns]
    assert set(all_pattern_ids).issubset(fresh.analysis_results)
    assert all(is_current(fresh, fresh.analysis_results[pid]) for pid in all_pattern_ids)
    assert rs_fresh.data["static_analysis_run_first"] == all_pattern_ids
    msgs = rs_fresh.data.get("messages", [])
    assert any("12.8.7" in m and "Px" in m for m in msgs), msgs

    for cid in ("RSX", "RSY"):
        rep_new = fresh.analysis_results[cid].drift_stability
        rep_ref = ref.analysis_results[cid].drift_stability
        assert rep_new.status == "checked"
        assert rep_ref.status == "checked"
        assert len(rep_new.rows) == len(rep_ref.rows)
        for rn, rr in zip(rep_new.rows, rep_ref.rows):
            assert rn.gravity_load_px == pytest.approx(rr.gravity_load_px, rel=1e-12, abs=1e-12)
            assert rn.stability_coefficient == pytest.approx(rr.stability_coefficient, rel=1e-12, abs=1e-12)

    s1x = next(r for r in fresh.analysis_results["RSX"].drift_stability.rows if r.story == 1 and r.direction == "x")
    assert s1x.gravity_load_px == pytest.approx(1055.75, abs=0.05)
    assert s1x.stability_coefficient == pytest.approx(0.00723, abs=5e-5)


def test_b1_partial_dead_only_triggers_full_static_rerun_including_live():
    proj = _b1_reviewer_probe_frame()
    assert run_analysis(proj, pattern_id="Dead").ok
    assert run_analysis(proj, pattern_id="Superimposed Dead").ok
    assert "Live" not in proj.analysis_results

    rs = run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY")
    assert rs.ok, rs.error
    assert "Live" in proj.analysis_results
    assert is_current(proj, proj.analysis_results["Live"])
    assert rs.data["static_analysis_run_first"] == [str(lc.id) for lc in proj.model.load_patterns]

    rep = proj.analysis_results["RSX"].drift_stability
    assert rep.status == "checked"
    s1x = next(r for r in rep.rows if r.story == 1 and r.direction == "x")
    assert s1x.gravity_load_px == pytest.approx(1055.75, abs=0.05)
    assert s1x.stability_coefficient == pytest.approx(0.00723, abs=5e-5)


def test_b1_current_static_skips_static_solve_inside_rsa():
    import fem3d.structure as f3_struct
    import struct_agent.tools.analysis as analysis_mod

    proj = _b1_reviewer_probe_frame()
    assert run_analysis(proj).ok

    orig_solve = f3_struct.Structure.solve
    solve_count = [0]

    def counting_solve(self, *args, **kwargs):
        solve_count[0] += 1
        return orig_solve(self, *args, **kwargs)

    with (
        patch.object(f3_struct.Structure, "solve", counting_solve),
        patch.object(analysis_mod, "run_analysis", wraps=analysis_mod.run_analysis) as spy_ra,
    ):
        rs = run_response_spectrum(proj, analysis_case_id="RSX", paired_case_id="RSY")
    assert rs.ok, rs.error
    assert spy_ra.call_count == 0
    assert rs.data["static_analysis_run_first"] == []
    # Only the 2 auxiliary flexibility solves (no static load pattern solves)
    assert solve_count[0] == 2


def test_b1_missing_dead_pattern_refusal_and_missing_live_raises():
    from struct_agent.tools.analysis import _attach_elf_drift_checks
    from struct_agent.tools.dynamics import _rsa_drift_checks
    from struct_agent.tools.frame_stability import gravity_story_load
    from struct_core import cracked_flexural_status

    # (i) No dead pattern: RSA keeps HEAD's missing_input refusal
    no_dead = _b1_reviewer_probe_frame()
    no_dead.model.load_patterns = [lc for lc in no_dead.model.load_patterns if lc.load_type not in ("dead", "super_dead")]
    no_dead.model.load_combinations = []
    no_dead.model.mass_sources = []
    no_dead.model.mass_sources = []
    assert define_mass_source(no_dead, name="MS1", include_element_mass=True, factors={}).ok
    assert define_modal_analysis(no_dead, "MODAL", num_modes=12, mass_source_id="MS1").ok
    assert define_response_spectrum_analysis(
        no_dead, "RSX", "x", asce7_function(no_dead), modal_case_id="MODAL", spectrum_scale=25.0
    ).ok
    assert define_response_spectrum_analysis(
        no_dead, "RSY", "y", asce7_function(no_dead), modal_case_id="MODAL", spectrum_scale=25.0, paired_case_id="RSX"
    ).ok
    ref = run_response_spectrum(no_dead, analysis_case_id="RSX", paired_case_id="RSY")
    assert not ref.ok
    assert ref.error.error_type == "missing_input"
    assert "Story drift / stability checks need the dead (and live) load patterns for Px" in ref.error.message

    # (ii) Missing Live result raises ValueError in gravity_story_load, _rsa_drift_checks, and _attach_elf_drift_checks
    proj = _b1_reviewer_probe_frame()
    assert run_analysis(proj, pattern_id="Dead").ok
    assert run_analysis(proj, pattern_id="Superimposed Dead").ok
    partial = {k: v for k, v in proj.analysis_results.items() if k != "Live"}
    with pytest.raises(ValueError, match="Live"):
        gravity_story_load(proj, partial, ["Dead", "Superimposed Dead"], ["Live"])
    with pytest.raises(ValueError, match="Live"):
        _rsa_drift_checks(proj, {"x": {0: (0.001, 0.001, 100.0)}}, partial, {"x": 1.0},
                          case_parameters={"x": __import__("types").SimpleNamespace(cd=5.5, importance_factor=1.0)},
                          defaults_applied=[])

    from struct_agent import apply_seismic_loads
    elf_proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.0, dimension="2d"
    ).data["project"]
    assert apply_gravity_loads(elf_proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert apply_aci_stiffness_modifiers(elf_proj, mode="aci_cracked").ok
    assert set_seismic_criteria(
        elf_proj, sds=0.8, sd1=0.4, s1=0.4, r_factor=8.0, system_type="rc_smf", risk_category="II", redundancy_factor=1.0
    ).ok
    assert apply_seismic_loads(elf_proj, mass_source_id="MS_ASCE7", direction="x", distribution="uniform").ok
    assert run_analysis(elf_proj, pattern_id="Dead").ok
    assert run_analysis(elf_proj, pattern_id="EQ_X").ok
    elf_partial = {k: v for k, v in elf_proj.analysis_results.items() if k != "Live"}
    with pytest.raises(ValueError, match="Live"):
        _attach_elf_drift_checks(elf_proj, elf_partial, [], cracked_flexural_status(elf_proj.model))


def test_b2_verify_with_csi_catches_evaluator_value_error(monkeypatch):
    import struct_link.compare as cmp_mod
    from struct_agent import set_second_order_method, verify_with_csi
    from struct_agent.tools.link import _select_verification_inputs

    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.0, dimension="2d"
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert generate_load_combinations(proj).ok
    assert set_second_order_method(proj, "aci_moment_magnification").ok
    assert apply_aci_stiffness_modifiers(proj, mode="gross").ok
    assert run_analysis(proj).ok

    selected, not_compared, basis, source, _reason, _notes = _select_verification_inputs(proj, include_modal=False)
    assert selected is not None
    assert source == "stored"
    assert basis == "gross"
    assert "Dead" in selected
    linear_lrfd = [
        str(c.id)
        for c in proj.model.load_combinations
        if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"
    ]
    assert linear_lrfd
    for cid in linear_lrfd:
        assert cid in not_compared
        assert "cracked" in not_compared[cid].lower()

    def fake_verify(
        proj_arg,
        *,
        ecosystem_results=None,
        not_compared_cases=None,
        stiffness_basis="gross",
        result_source="computed",
        **kw,
    ):
        csi_sim = dict(ecosystem_results)
        return cmp_mod.compare_results(
            ecosystem_results,
            csi_sim,
            model=proj_arg.model,
            program="SAP2000",
            program_version="27.0.0-mock",
            stiffness_basis=stiffness_basis,
            result_source=result_source,
            not_compared_cases=not_compared_cases,
        )

    monkeypatch.setattr(cmp_mod, "sap2000_availability", lambda program_path=None: (True, ""))
    monkeypatch.setattr(cmp_mod, "verify_project_with_sap2000", fake_verify)
    vres = verify_with_csi(proj, program="sap2000", include_modal=False)
    assert vres.ok, vres.error
    for cid in linear_lrfd:
        assert cid in vres.data["not_compared_cases"]


def test_c33_static_rejects_case_id():
    result = run_analysis(_rsa_3d_project(), analysis_case_id="Static")
    assert not result.ok and "analysis_case_id" in result.error.message


def test_c33_modal_requires_case_id():
    result = run_analysis(_rsa_3d_project(), mass_source="MS_ASCE7", analysis_type="modal")
    assert not result.ok and "analysis_case_id" in result.error.message


def test_c33_static_diagnostics(monkeypatch):
    from struct_agent.tools import analysis

    def static(project, **kwargs):
        result = run_analysis(project, **kwargs)
        result.data["warnings"] = ["static warning"]
        result.data["defaults_applied"] = [{"name": "static default"}]
        return result

    monkeypatch.setattr(analysis, "run_analysis", static)
    result = run_response_spectrum(_b1_reviewer_probe_frame(), analysis_case_id="RSX", paired_case_id="RSY")
    assert result.ok
    assert "static warning" in result.data.get("warnings", [])
    assert {"name": "static default"} in result.data["defaults_applied"]


def test_c33_repeat_spectrum_uses_stored_pair():
    from struct_agent.tools.design import _repeat_spectrum

    model = _b1_reviewer_probe_frame().model
    assert _repeat_spectrum(model, ("RSY",)) == "run_response_spectrum(analysis_case_id='RSX', paired_case_id='RSY')"
    for case in model.analysis_cases:
        if case.id in ("RSX", "RSY"):
            case.paired_case_id = None
    calls = _repeat_spectrum(model, ("RSX", "RSY"))
    assert "paired_case_id" not in calls and calls.count("run_response_spectrum") == 2
