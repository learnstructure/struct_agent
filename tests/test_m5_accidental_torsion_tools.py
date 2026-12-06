"""M5 regression tests: eccentricity_ratio in ELF/RSA agent tools, visible modal damping,
core RSA solver routing, and removal of hidden fallbacks."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from fem3d import solve_response_spectrum_from_core
from struct_core import ResponseSpectrumAnalysis as ScResponseSpectrumAnalysis
from struct_agent import defaults
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.tools.design import _service_results
from struct_agent.tools.dynamics import _rsa_design_envelope, run_response_spectrum, run_time_history
from struct_agent.tools.frame_stability import aci_cracked_stiffness_modifiers
from struct_agent.tools.loads import apply_gravity_loads, apply_lateral_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _make_3d_diaphragm_frame(*, num_stories: int = 1, asymmetric_y: bool = False):
    res = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=4.0,
        num_stories=num_stories,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
    )
    assert res.ok, res.error
    proj = res.data["project"]
    if asymmetric_y:
        # Stiffen y=0 columns relative to y=4 columns to create close coupled (ux, rz) modes
        from struct_core import RectangularSection

        sec_stiff = RectangularSection(
            id="COL_STIFF",
            material_id="CONCRETE",
            rebar_material_id="REBAR",
            transverse_rebar_material_id="REBAR",
            cover=proj.model.sections[0].cover,
            b=0.65,
            h=0.65,
        )
        proj.model.sections.append(sec_stiff)
        nodes = {n.id: n for n in proj.model.nodes}
        for el in proj.model.elements:
            n_i, n_j = nodes[el.start_node], nodes[el.end_node]
            if abs(n_i.x - n_j.x) < 1e-6 and abs(n_i.y - n_j.y) < 1e-6 and abs(n_i.y) < 1e-6:
                el.section_id = "COL_STIFF"
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    return proj


def test_elf_eccentricity_ratio_default_and_user_value_hand_calc():
    # Plan: bays_x=2 @ 5.0 m => Lx = 10.0 m (B_perp for Y); bays_y=1 @ 4.0 m => Ly = 4.0 m (B_perp for X)
    proj = _make_3d_diaphragm_frame(num_stories=1)

    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, system_type="rc_smf", redundancy_factor=1.0).ok
    res_def = apply_lateral_loads(proj, direction="both")
    assert res_def.ok, res_def.error
    assert res_def.data["eccentricity_ratio"] == pytest.approx(0.05)
    applied_names = {d["name"] for d in res_def.data["defaults_applied"]}
    assert defaults.ECCENTRICITY_RATIO.name in applied_names

    fx = float(res_def.data["seismic_story_forces"]["X"][1])
    fy = float(res_def.data["seismic_story_forces"]["Y"][1])
    cases = {lc.id: lc for lc in proj.model.load_cases}
    for cid, expected_mta in (
        ("EQ_X_ECC_POSY", 1.0 * 0.05 * 4.0 * fx),
        ("EQ_X_ECC_NEGY", 1.0 * 0.05 * 4.0 * fx),
        ("EQ_Y_ECC_POSX", 1.0 * 0.05 * 10.0 * fy),
        ("EQ_Y_ECC_NEGX", 1.0 * 0.05 * 10.0 * fy),
    ):
        m_tot = abs(sum(float(pl.mz) for pl in cases[cid].point_loads))
        assert m_tot == pytest.approx(expected_mta, rel=1e-9), cid

    # User value 0.07: overrides default and is NOT reported in defaults_applied
    res_user = apply_lateral_loads(proj, direction="both", eccentricity_ratio=0.07)
    assert res_user.ok, res_user.error
    assert res_user.data["eccentricity_ratio"] == pytest.approx(0.07)
    applied_user = {d["name"] for d in res_user.data.get("defaults_applied", [])}
    assert defaults.ECCENTRICITY_RATIO.name not in applied_user

    fx2 = float(res_user.data["seismic_story_forces"]["X"][1])
    cases2 = {lc.id: lc for lc in proj.model.load_cases}
    m_pos_y = abs(sum(float(pl.mz) for pl in cases2["EQ_X_ECC_POSY"].point_loads))
    assert m_pos_y == pytest.approx(1.0 * 0.07 * 4.0 * fx2, rel=1e-9)

    # User value 0.0: centered only
    res_zero = apply_lateral_loads(proj, direction="both", eccentricity_ratio=0.0)
    assert res_zero.ok, res_zero.error
    assert res_zero.data["eccentricity_ratio"] == 0.0
    assert defaults.ECCENTRICITY_RATIO.name not in {d["name"] for d in res_zero.data.get("defaults_applied", [])}


def test_rsa_eccentricity_ratio_default_and_user_value_hand_calc():
    proj = _make_3d_diaphragm_frame(num_stories=1)
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, system_type="rc_smf", redundancy_factor=1.0).ok

    res_def = run_response_spectrum(
        proj,
        analysis_case_id="RSA_DEF",
        sds=0.8,
        sd1=0.45,
        direction="both",
        combination="CQC",
        envelope_to_design=False,
    )
    assert res_def.ok, res_def.error
    assert res_def.data["eccentricity_ratio"] == pytest.approx(0.05)
    assert defaults.ECCENTRICITY_RATIO.name in {d["name"] for d in res_def.data["defaults_applied"]}

    tors_x = proj.analysis_results["RSA_DEF_EX"].rsa_torsion
    tors_y = proj.analysis_results["RSA_DEF_EY"].rsa_torsion
    assert tors_x is not None and tors_y is not None
    rec_x = tors_x.diaphragm_records[0]
    rec_y = tors_y.diaphragm_records[0]
    assert rec_x.perpendicular_dimension == pytest.approx(4.0, rel=1e-9)
    assert rec_y.perpendicular_dimension == pytest.approx(10.0, rel=1e-9)
    assert rec_x.accidental_moment == pytest.approx(rec_x.ax * 0.05 * 4.0 * rec_x.rsa_story_force, rel=1e-9)
    assert rec_y.accidental_moment == pytest.approx(rec_y.ax * 0.05 * 10.0 * rec_y.rsa_story_force, rel=1e-9)

    # User value 0.07 with design envelope
    res_user = run_response_spectrum(
        proj,
        analysis_case_id="RSA_USER",
        sds=0.8,
        sd1=0.45,
        r_factor=8.0,
        system_type="rc_smf",
        direction="both",
        combination="CQC",
        eccentricity_ratio=0.07,
        envelope_to_design=True,
    )
    assert res_user.ok, res_user.error
    assert res_user.data["eccentricity_ratio"] == pytest.approx(0.07)
    assert defaults.ECCENTRICITY_RATIO.name not in {d["name"] for d in res_user.data["defaults_applied"]}
    assert res_user.data["design_case_id"] == "RSA_USER_design"
    rec_x_u = proj.analysis_results["RSA_USER_EX"].rsa_torsion.diaphragm_records[0]
    assert rec_x_u.eccentricity_ratio == pytest.approx(0.07)
    assert rec_x_u.accidental_moment == pytest.approx(rec_x_u.ax * 0.07 * 4.0 * rec_x_u.rsa_story_force, rel=1e-9)


def test_rsa_damping_parameter_reaches_cqc_and_reported():
    proj = _make_3d_diaphragm_frame(num_stories=1, asymmetric_y=True)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok

    r_2 = run_response_spectrum(
        proj,
        analysis_case_id="RSA_2PCT",
        sds=1.0,
        sd1=0.6,
        direction="x",
        combination="CQC",
        damping_ratio=0.02,
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert r_2.ok, r_2.error
    assert r_2.data["damping_ratio"] == pytest.approx(0.02)

    r_10 = run_response_spectrum(
        proj,
        analysis_case_id="RSA_10PCT",
        sds=1.0,
        sd1=0.6,
        direction="x",
        combination="CQC",
        damping_ratio=0.10,
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert r_10.ok, r_10.error
    assert r_10.data["damping_ratio"] == pytest.approx(0.10)

    # CQC cross-term changes nodal displacement when zeta moves from 2% to 10%
    assert r_2.data["peak_lateral_displacement"] != pytest.approx(
        r_10.data["peak_lateral_displacement"], rel=1e-4
    )

    th = run_time_history(
        proj,
        analysis_case_id="TH_DAMP",
        ground_motion="elcentro",
        direction="x",
        damping_ratio=0.03,
    )
    assert th.ok, th.error
    assert th.data["damping_ratio"] == pytest.approx(0.03)


def test_run_response_spectrum_matches_solve_response_spectrum_from_core():
    proj = _make_3d_diaphragm_frame(num_stories=1)
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, system_type="rc_smf", redundancy_factor=1.0).ok

    tool_res = run_response_spectrum(
        proj,
        analysis_case_id="RSA_TOOL",
        sds=0.8,
        sd1=0.45,
        direction="x",
        combination="CQC",
        damping_ratio=0.05,
        eccentricity_ratio=0.05,
        envelope_to_design=False,
    )
    assert tool_res.ok, tool_res.error

    g_acc = 9.80665
    diaph_ax = {d.id: 1.0 for d in proj.model.diaphragms}
    rsa_case = ScResponseSpectrumAnalysis(
        id="RSA_CORE",
        direction="X",
        combination="CQC",
        damping_ratio=0.05,
        scale_factor=g_acc,
        sds=0.8,
        sd1=0.45,
        site_class="D",
        eccentricity_ratio=0.05,
        diaphragm_ax=diaph_ax,
    )
    core_run = solve_response_spectrum_from_core(proj, rsa_case)

    got = proj.analysis_results["RSA_TOOL"]
    ref = core_run.combined_result
    assert set(got.node_results.keys()) == set(ref.node_results.keys())
    for nid, ref_nr in ref.node_results.items():
        got_nr = got.node_results[nid]
        assert got_nr.displacement.ux == pytest.approx(ref_nr.displacement.ux, rel=1e-9, abs=1e-12)
        assert got_nr.displacement.uy == pytest.approx(ref_nr.displacement.uy, rel=1e-9, abs=1e-12)
        assert got_nr.displacement.rz == pytest.approx(ref_nr.displacement.rz, rel=1e-9, abs=1e-12)
        if ref_nr.reaction is not None:
            assert got_nr.reaction is not None
            assert got_nr.reaction.fx == pytest.approx(ref_nr.reaction.fx, rel=1e-9, abs=1e-12)
            assert got_nr.reaction.fy == pytest.approx(ref_nr.reaction.fy, rel=1e-9, abs=1e-12)
            assert got_nr.reaction.fz == pytest.approx(ref_nr.reaction.fz, rel=1e-9, abs=1e-12)

    assert set(got.element_results.keys()) == set(ref.element_results.keys())
    for eid, ref_er in ref.element_results.items():
        got_er = got.element_results[eid]
        for s_g, s_r in zip(got_er.forces, ref_er.forces):
            assert s_g.P == pytest.approx(s_r.P, rel=1e-9, abs=1e-12)
            assert s_g.V2 == pytest.approx(s_r.V2, rel=1e-9, abs=1e-12)
            assert s_g.V3 == pytest.approx(s_r.V3, rel=1e-9, abs=1e-12)
            assert s_g.T == pytest.approx(s_r.T, rel=1e-9, abs=1e-12)
            assert s_g.M2 == pytest.approx(s_r.M2, rel=1e-9, abs=1e-12)
            assert s_g.M3 == pytest.approx(s_r.M3, rel=1e-9, abs=1e-12)

    # Cracked stiffness also matches direct solve_response_spectrum_from_core
    tool_cracked = run_response_spectrum(
        proj,
        analysis_case_id="RSA_CRACKED",
        sds=0.8,
        sd1=0.45,
        direction="x",
        combination="CQC",
        damping_ratio=0.05,
        eccentricity_ratio=0.05,
        cracked_sections=True,
        envelope_to_design=False,
    )
    assert tool_cracked.ok, tool_cracked.error
    core_cracked = solve_response_spectrum_from_core(
        proj,
        ScResponseSpectrumAnalysis(
            id="RSA_CRACKED_CORE",
            direction="X",
            combination="CQC",
            damping_ratio=0.05,
            scale_factor=g_acc,
            sds=0.8,
            sd1=0.45,
            site_class="D",
            eccentricity_ratio=0.05,
            diaphragm_ax=diaph_ax,
        ),
        flexural_stiffness_modifiers=aci_cracked_stiffness_modifiers(proj.model),
    )
    got_cracked_moment = max(
        er.max_moment for er in proj.analysis_results["RSA_CRACKED"].element_results.values()
    )
    ref_cracked_moment = max(
        er.max_moment for er in core_cracked.combined_result.element_results.values()
    )
    assert got_cracked_moment == pytest.approx(ref_cracked_moment, rel=1e-9)

    # Section 12.9.1.1 90% mass participation check on 2-story model with n_modes=1
    proj_2s = _make_3d_diaphragm_frame(num_stories=2)
    assert set_seismic_criteria(proj_2s, sds=0.8, sd1=0.45, system_type="rc_smf", redundancy_factor=1.0).ok
    too_few = run_response_spectrum(
        proj_2s,
        analysis_case_id="RSA_FEW",
        sds=0.8,
        sd1=0.45,
        n_modes=1,
        envelope_to_design=False,
    )
    assert not too_few.ok
    assert too_few.error.error_type == "insufficient_modes"


def test_missing_system_type_and_redundancy_factor_raise_errors():
    proj = _make_3d_diaphragm_frame(num_stories=1)

    # r_factor without system_type must fail naming system_type and clause
    missing_sys = run_response_spectrum(
        proj,
        analysis_case_id="RSA_MISSING_SYS",
        sds=0.8,
        sd1=0.45,
        r_factor=8.0,
    )
    assert not missing_sys.ok
    assert "system_type" in missing_sys.error.message
    assert "12.9.1.4" in missing_sys.error.message

    # Params lacking system_type with r_factor also rejected cleanly
    bad_params = SimpleNamespace(
        sds=0.8, sd1=0.45, tl=None, site_class="D", risk_category="II",
        damping_ratio=0.05, r_factor=8.0, system_type=None, sa_spectrum=None, apply_sds_cap=False,
    )
    missing_sys_params = run_response_spectrum(proj, analysis_case_id="RSA_P", params=bad_params)
    assert not missing_sys_params.ok
    assert "system_type" in missing_sys_params.error.message

    # Missing redundancy_factor on seismic_criteria is an error in both RSA envelope and footing service results
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, system_type="rc_smf", redundancy_factor=1.0).ok
    assert apply_lateral_loads(proj, direction="x").ok
    assert generate_load_combinations(proj).ok
    object.__setattr__(proj.seismic_criteria.systems["x"], "redundancy_factor", None)
    with pytest.raises(ValueError, match="redundancy_factor"):
        _service_results(proj)
    object.__setattr__(proj.seismic_criteria.systems["x"], "redundancy_factor", 1.0)

    ok_elastic = run_response_spectrum(
        proj,
        analysis_case_id="RSA_EL",
        sds=0.8,
        sd1=0.45,
        direction="x",
        envelope_to_design=False,
    )
    assert ok_elastic.ok
    object.__setattr__(proj.seismic_criteria.systems["x"], "redundancy_factor", None)
    with pytest.raises(ValueError, match="redundancy_factor"):
        _rsa_design_envelope(
            proj,
            "RSA_EL",
            {"x": proj.analysis_results["RSA_EL_EX"]},
            sds=0.8,
            solver="fem3d",
            include_shear_deformation=False,
        )


def test_tool_schemas_document_eccentricity_and_cqc_damping():
    by_name = {s["function"]["name"]: s["function"]["parameters"]["properties"] for s in ENGINEERING_TOOL_SCHEMAS}

    for tool_name in ("apply_lateral_loads", "run_response_spectrum"):
        prop = by_name[tool_name]["eccentricity_ratio"]
        assert prop["default"] == 0.05
        assert "12.8.4.2" in prop["description"]
        assert "0.05" in prop["description"]

    damp = by_name["run_response_spectrum"]["damping_ratio"]
    assert damp["default"] == 0.05
    assert "CQC" in damp["description"]
    assert "11.4.5" in damp["description"]
    assert "5%-damped" in damp["description"]


def test_agent_rsa_damping_default_reporting_and_params_conflict():
    from struct_load import SeismicParameters

    proj = _make_3d_diaphragm_frame(num_stories=1, asymmetric_y=True)
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, site_class="D", risk_category="II", system_type="rc_smf", redundancy_factor=1.0,
    ).ok

    # Omitting damping_ratio uses 0.05 and records it in defaults_applied
    res_omitted = run_response_spectrum(
        proj,
        analysis_case_id="RSA_DAMP_DEF",
        sds=1.0,
        sd1=0.6,
        direction="x",
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert res_omitted.ok, res_omitted.error
    assert res_omitted.data["damping_ratio"] == pytest.approx(0.05)
    assert defaults.MODAL_DAMPING_RATIO.name in {d["name"] for d in res_omitted.data["defaults_applied"]}

    # Explicit damping_ratio=0.05 is NOT recorded in defaults_applied
    res_explicit = run_response_spectrum(
        proj,
        analysis_case_id="RSA_DAMP_EXP",
        sds=1.0,
        sd1=0.6,
        direction="x",
        damping_ratio=0.05,
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert res_explicit.ok, res_explicit.error
    assert defaults.MODAL_DAMPING_RATIO.name not in {d["name"] for d in res_explicit.data["defaults_applied"]}

    # Conflicting params.damping_ratio vs default or explicit damping_ratio raises error naming both
    params_2pct = SeismicParameters(
        sds=1.0, sd1=0.6, site_class="D", risk_category="II", system_type="rc_smf", damping_ratio=0.02
    )
    res_conflict_def = run_response_spectrum(
        proj,
        analysis_case_id="RSA_CONFLICT_DEF",
        params=params_2pct,
        direction="x",
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert not res_conflict_def.ok
    assert "0.05" in res_conflict_def.error.message and "0.02" in res_conflict_def.error.message

    res_conflict_exp = run_response_spectrum(
        proj,
        analysis_case_id="RSA_CONFLICT_EXP",
        params=params_2pct,
        damping_ratio=0.05,
        direction="x",
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert not res_conflict_exp.ok
    assert "0.05" in res_conflict_exp.error.message and "0.02" in res_conflict_exp.error.message

    # Matching damping_ratio=params.damping_ratio succeeds with 0.02
    res_match = run_response_spectrum(
        proj,
        analysis_case_id="RSA_MATCH_2PCT",
        params=params_2pct,
        damping_ratio=0.02,
        direction="x",
        eccentricity_ratio=0.0,
        envelope_to_design=False,
    )
    assert res_match.ok, res_match.error
    assert res_match.data["damping_ratio"] == pytest.approx(0.02)
    assert defaults.MODAL_DAMPING_RATIO.name not in {d["name"] for d in res_match.data["defaults_applied"]}


def test_no_rigid_diaphragm_reports_unapplied_torsion_and_refuses_explicit_ratio():
    # 3D frame without slab_type / rigid diaphragms, and 2D frame
    p3d = create_frame_model(
        fc=30000.0, bays_x=1, bays_y=1, bay_width_x=5.0, bay_width_y=4.0, num_stories=1, story_height=3.5, dimension="3d"
    ).data["project"]
    assert p3d.model.diaphragms == []
    assert apply_gravity_loads(p3d, occupancy="office", superimposed_dead=1.5).ok

    p2d = create_frame_model(
        fc=30000.0, num_bays=1, bay_width=5.0, num_stories=1, story_height=3.5, dimension="2d"
    ).data["project"]
    assert apply_gravity_loads(p2d, occupancy="office", superimposed_dead=1.5, tributary_width=4.0).ok

    for proj, direc in ((p3d, "both"), (p2d, "x")):
        assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, system_type="rc_smf", redundancy_factor=1.0).ok
        elf_none = apply_lateral_loads(proj, direction=direc)
        assert elf_none.ok, elf_none.error
        assert elf_none.data["eccentricity_ratio"] == 0.0
        assert defaults.ECCENTRICITY_RATIO.name not in {
            d["name"] for d in elf_none.data.get("defaults_applied", [])
        }
        msgs_elf = elf_none.data.get("messages", [])
        assert any("Accidental torsion (ASCE 7-22 §12.8.4.2)" in m and "no horizontal rigid diaphragm" in m for m in msgs_elf)

        rsa_none = run_response_spectrum(
            proj, analysis_case_id="RSA_NODIAPH", sds=0.8, sd1=0.45, direction="x", envelope_to_design=False
        )
        assert rsa_none.ok, rsa_none.error
        assert rsa_none.data["eccentricity_ratio"] == 0.0
        assert defaults.ECCENTRICITY_RATIO.name not in {d["name"] for d in rsa_none.data["defaults_applied"]}
        msgs_rsa = rsa_none.data.get("messages", [])
        assert any("Accidental torsion (ASCE 7-22 §12.8.4.2)" in m and "no horizontal rigid diaphragm" in m for m in msgs_rsa)

        # Explicit eccentricity_ratio > 0 fails naming input and clause without adding cases
        cases_before = [lc.id for lc in proj.model.load_cases]
        elf_bad = apply_lateral_loads(proj, direction=direc, eccentricity_ratio=0.05)
        assert not elf_bad.ok
        assert "eccentricity_ratio" in elf_bad.error.message and "12.8.4.2" in elf_bad.error.message
        assert [lc.id for lc in proj.model.load_cases] == cases_before

        rsa_bad = run_response_spectrum(
            proj,
            analysis_case_id="RSA_BAD_ECC",
            sds=0.8,
            sd1=0.45,
            direction="x",
            eccentricity_ratio=0.05,
            envelope_to_design=False,
        )
        assert not rsa_bad.ok
        assert "eccentricity_ratio" in rsa_bad.error.message and "12.8.4.2" in rsa_bad.error.message
