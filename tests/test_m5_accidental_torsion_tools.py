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
from struct_agent.tools.design import _service_results, service_result_keys
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.loads import apply_gravity_loads, apply_seismic_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from rsa_helpers import run_design_rsa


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

    assert set_seismic_criteria(
        proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0, vertical_seismic_effect="asce7"
    ).ok
    res_def = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both")
    assert res_def.ok, res_def.error
    assert res_def.data["eccentricity_ratio"] == pytest.approx(0.05)
    applied_names = {d["name"] for d in res_def.data["defaults_applied"]}
    assert defaults.ECCENTRICITY_RATIO.name in applied_names

    cases = {lc.id: lc for lc in proj.model.load_patterns}
    fx = sum(pl.fx for pl in cases["EQ_X"].point_loads)  # one story
    fy = sum(pl.fy for pl in cases["EQ_Y"].point_loads)
    assert res_def.data["seismic_story_forces"]["x"][1] == pytest.approx(fx, rel=5e-6)  # the tool data shows six digits
    for cid, expected_mta in (
        ("EQ_X_ECC_POSY", 1.0 * 0.05 * 4.0 * fx),
        ("EQ_X_ECC_NEGY", 1.0 * 0.05 * 4.0 * fx),
        ("EQ_Y_ECC_POSX", 1.0 * 0.05 * 10.0 * fy),
        ("EQ_Y_ECC_NEGX", 1.0 * 0.05 * 10.0 * fy),
    ):
        m_tot = abs(sum(float(pl.mz) for pl in cases[cid].point_loads))
        assert m_tot == pytest.approx(expected_mta, rel=1e-9), cid

    # User value 0.07: overrides default and is NOT reported in defaults_applied
    res_user = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both", eccentricity_ratio=0.07)
    assert res_user.ok, res_user.error
    assert res_user.data["eccentricity_ratio"] == pytest.approx(0.07)
    applied_user = {d["name"] for d in res_user.data.get("defaults_applied", [])}
    assert defaults.ECCENTRICITY_RATIO.name not in applied_user

    cases2 = {lc.id: lc for lc in proj.model.load_patterns}
    fx2 = sum(pl.fx for pl in cases2["EQ_X"].point_loads)
    m_pos_y = abs(sum(float(pl.mz) for pl in cases2["EQ_X_ECC_POSY"].point_loads))
    assert m_pos_y == pytest.approx(1.0 * 0.07 * 4.0 * fx2, rel=1e-9)

    # User value 0.0: centered only
    res_zero = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both", eccentricity_ratio=0.0)
    assert res_zero.ok, res_zero.error
    assert res_zero.data["eccentricity_ratio"] == 0.0
    assert defaults.ECCENTRICITY_RATIO.name not in {d["name"] for d in res_zero.data.get("defaults_applied", [])}


def test_rsa_eccentricity_ratio_default_and_user_value_hand_calc():
    proj = _make_3d_diaphragm_frame(num_stories=1)
    assert set_seismic_criteria(
        proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0, vertical_seismic_effect="asce7"
    ).ok

    res_def_x = run_design_rsa(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_DEF_X", direction="x", modal_combination="CQC",
    )
    res_def_y = run_design_rsa(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_DEF_Y", direction="y", modal_combination="CQC",
    )
    assert res_def_x.ok, res_def_x.error
    assert res_def_y.ok, res_def_y.error
    assert res_def_x.data["eccentricity_ratio"] == pytest.approx(0.05)
    assert defaults.ECCENTRICITY_RATIO.name in {d["name"] for d in res_def_x.data["defaults_applied"]}
    tors_x = proj.analysis_results["RSA_DEF_X"].rsa_torsion
    tors_y = proj.analysis_results["RSA_DEF_Y"].rsa_torsion
    assert tors_x is not None and tors_y is not None
    rec_x = tors_x.diaphragm_records[0]
    rec_y = tors_y.diaphragm_records[0]
    assert rec_x.perpendicular_dimension == pytest.approx(4.0, rel=1e-9)
    assert rec_y.perpendicular_dimension == pytest.approx(10.0, rel=1e-9)
    assert rec_x.accidental_moment == pytest.approx(rec_x.ax * 0.05 * 4.0 * rec_x.rsa_story_force, rel=1e-9)
    assert rec_y.accidental_moment == pytest.approx(rec_y.ax * 0.05 * 10.0 * rec_y.rsa_story_force, rel=1e-9)

    res_user = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_USER",
        direction="x",
        modal_combination="CQC",
        eccentricity_ratio=0.07,
    )
    assert res_user.ok, res_user.error
    assert res_user.data["eccentricity_ratio"] == pytest.approx(0.07)
    assert defaults.ECCENTRICITY_RATIO.name not in {d["name"] for d in res_user.data["defaults_applied"]}
    rec_x_u = proj.analysis_results["RSA_USER"].rsa_torsion.diaphragm_records[0]
    assert rec_x_u.eccentricity_ratio == pytest.approx(0.07)
    assert rec_x_u.accidental_moment == pytest.approx(rec_x_u.ax * 0.07 * 4.0 * rec_x_u.rsa_story_force, rel=1e-9)


def test_rsa_damping_parameter_reaches_cqc_and_reported():
    proj = _make_3d_diaphragm_frame(num_stories=1, asymmetric_y=True)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok

    r_2 = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_2PCT",
        direction="x",
        modal_combination="CQC",
        damping_ratio=0.02,
        eccentricity_ratio=0.0,
    )
    assert r_2.ok, r_2.error
    assert r_2.data["damping_ratio"] == pytest.approx(0.02)

    r_10 = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_10PCT",
        direction="x",
        modal_combination="CQC",
        damping_ratio=0.10,
        eccentricity_ratio=0.0,
    )
    assert r_10.ok, r_10.error
    assert r_10.data["damping_ratio"] == pytest.approx(0.10)

    # CQC cross-term changes nodal displacement when zeta moves from 2% to 10%
    assert r_2.data["peak_lateral_displacement"] != pytest.approx(
        r_10.data["peak_lateral_displacement"], rel=1e-4
    )

    th = run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="TH_DAMP",
        ground_motion="elcentro",
        direction="x",
        damping_ratio=0.03,
    )
    assert th.ok, th.error
    assert th.data["damping_ratio"] == pytest.approx(0.03)


def test_run_response_spectrum_matches_solve_response_spectrum_from_core():
    from struct_load import asce7_design_spectrum_points

    proj = _make_3d_diaphragm_frame(num_stories=1)
    assert set_seismic_criteria(
        proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0, vertical_seismic_effect="asce7"
    ).ok

    pts = list(zip(*asce7_design_spectrum_points(sds=0.8, sd1=0.45, tl=None)))
    tool_res = run_response_spectrum(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_TOOL",
        spectrum_curve=pts,
        direction="x",
        modal_combination="CQC",
        damping_ratio=0.05,
        eccentricity_ratio=0.05,
    )
    assert tool_res.ok, tool_res.error

    g_acc = 9.80665
    diaph_ax = {d.id: 1.0 for d in proj.model.diaphragms}
    rsa_case = ScResponseSpectrumAnalysis(
        id="RSA_CORE",
        direction="x",
        modal_combination="CQC",
        damping_ratio=0.05,
        function_id="RSA_CORE_FN",
        spectrum_scale=1.0,
        eccentricity_ratio=0.05,
        diaphragm_ax=diaph_ax,
    )
    # The tool passes its resolved mass source (here the automatic ASCE 7-22 §12.7.2 one) and leaves
    # model.mass_sources[0] unset, so the direct call names the same source
    from struct_load import create_asce7_mass_source

    auto_ms = create_asce7_mass_source(proj.model, units=proj.units)
    from struct_core import UserSpectrumFunction

    proj.model.response_spectrum_functions = [
        UserSpectrumFunction(id="RSA_CORE_FN", points=pts, damping_ratio=0.05),
        UserSpectrumFunction(id="RSA_CRACKED_CORE_FN", points=pts, damping_ratio=0.05)]
    core_run = solve_response_spectrum_from_core(proj, rsa_case, mass_source=auto_ms)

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
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_CRACKED",
        spectrum_curve=pts,
        direction="x",
        modal_combination="CQC",
        damping_ratio=0.05,
        eccentricity_ratio=0.05,
    )
    assert tool_cracked.ok, tool_cracked.error
    core_cracked = solve_response_spectrum_from_core(
        proj,
        ScResponseSpectrumAnalysis(
            id="RSA_CRACKED_CORE",
            direction="x",
            modal_combination="CQC",
            damping_ratio=0.05,
            function_id="RSA_CRACKED_CORE_FN",
            spectrum_scale=1.0,
            eccentricity_ratio=0.05,
            diaphragm_ax=diaph_ax,
        ),
        mass_source=auto_ms,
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
    assert set_seismic_criteria(proj_2s, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    too_few = run_response_spectrum(
        proj_2s, mass_source="MS_ASCE7",
        analysis_case_id="RSA_FEW", spectrum_curve=pts, direction="x",
        n_modes=1,
    )
    assert not too_few.ok
    assert too_few.error.error_type == "insufficient_modes"


def test_missing_system_type_and_redundancy_factor_raise_errors():
    proj = _make_3d_diaphragm_frame(num_stories=1)

    # a design spectrum filled from criteria without seismic_criteria fails naming set_seismic_criteria
    from struct_agent import define_response_spectrum_analysis, define_response_spectrum_function

    missing_crit = define_response_spectrum_function(proj, "ASCE7", "asce7_22_two_period")
    assert not missing_crit.ok
    assert "set_seismic_criteria" in missing_crit.error.message

    # a design block filled from criteria without system_type in them fails naming the system
    assert set_seismic_criteria(proj, redundancy_factor=1.0, vertical_seismic_effect="omit").ok
    assert define_response_spectrum_function(proj, "U", "user", points=[[0.0, 1.0]], damping_ratio=0.05).ok
    missing_sys = define_response_spectrum_analysis(proj, "RSA_MISSING_SYS", "x", "U",
                                                    design={"sds": 0.8, "sd1": 0.45, "s1": 0.4})
    assert not missing_sys.ok
    assert "system" in missing_sys.error.message.lower()

    # Missing redundancy_factor on seismic_criteria is an error in both RSA envelope and footing service results
    assert set_seismic_criteria(
        proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0, vertical_seismic_effect="asce7"
    ).ok
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok
    assert generate_load_combinations(proj).ok
    object.__setattr__(proj.seismic_criteria.systems["x"], "redundancy_factor", None)
    with pytest.raises(ValueError, match="redundancy_factor"):
        _service_results(proj, service_result_keys(proj, ()))
    object.__setattr__(proj.seismic_criteria.systems["x"], "redundancy_factor", 1.0)

    ok_elastic = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_EL",
        direction="x",
    )
    assert ok_elastic.ok


def test_tool_schemas_document_eccentricity_and_cqc_damping():
    by_name = {s["function"]["name"]: s["function"]["parameters"]["properties"] for s in ENGINEERING_TOOL_SCHEMAS}

    for tool_name in ("apply_seismic_loads", "define_response_spectrum_analysis"):
        prop = by_name[tool_name]["eccentricity_ratio"]
        assert prop["default"] == 0.05
        assert "12.8.4.2" in prop["description"]
        assert "0.05" in prop["description"]

    rsa_ecc = by_name["run_response_spectrum"]["eccentricity_ratio"]
    assert "default" not in rsa_ecc  # omitted so callers do not conflict with stored RSA cases
    assert "12.8.4.2" in rsa_ecc["description"]
    assert "0.05" in rsa_ecc["description"]

    def_damp = by_name["define_response_spectrum_analysis"]["damping_ratio"]
    assert def_damp["default"] == 0.05
    assert "CQC" in def_damp["description"]

    damp = by_name["run_response_spectrum"]["damping_ratio"]
    assert "default" not in damp  # omitted so callers do not conflict with stored RSA cases
    assert "CQC" in damp["description"]
    assert "11.4.5" in damp["description"]
    assert "5%-damped" in damp["description"]


def test_agent_rsa_damping_default_reporting_and_invalid_damping():
    proj = _make_3d_diaphragm_frame(num_stories=1, asymmetric_y=True)
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, s1=0.4, site_class="D", risk_category="II", system_type="rc_smf", redundancy_factor=1.0,
    ).ok

    # Omitting damping_ratio uses 0.05 and records it in defaults_applied
    res_omitted = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_DAMP_DEF",
        direction="x",
        eccentricity_ratio=0.0,
    )
    assert res_omitted.ok, res_omitted.error
    assert res_omitted.data["damping_ratio"] == pytest.approx(0.05)
    assert defaults.MODAL_DAMPING_RATIO.name in {d["name"] for d in res_omitted.data["defaults_applied"]}

    # Explicit damping_ratio=0.05 is NOT recorded in defaults_applied
    res_explicit = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_DAMP_EXP",
        direction="x",
        damping_ratio=0.05,
        eccentricity_ratio=0.0,
    )
    assert res_explicit.ok, res_explicit.error
    assert defaults.MODAL_DAMPING_RATIO.name not in {d["name"] for d in res_explicit.data["defaults_applied"]}

    # Out-of-range damping_ratio is refused
    res_bad = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_BAD_DAMP",
        damping_ratio=1.0,
        direction="x",
        eccentricity_ratio=0.0,
    )
    assert not res_bad.ok
    assert "damping_ratio" in res_bad.error.message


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
        assert set_seismic_criteria(
        proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0, vertical_seismic_effect="asce7"
    ).ok
        elf_none = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction=direc)
        assert elf_none.ok, elf_none.error
        assert elf_none.data["eccentricity_ratio"] == 0.0
        assert defaults.ECCENTRICITY_RATIO.name not in {
            d["name"] for d in elf_none.data.get("defaults_applied", [])
        }
        msgs_elf = elf_none.data.get("messages", [])
        assert any("Accidental torsion (ASCE 7-22 §12.8.4.2)" in m and "no horizontal rigid diaphragm" in m for m in msgs_elf)

        rsa_none = run_design_rsa(
            proj, mass_source="MS_ASCE7", analysis_case_id="RSA_NODIAPH", direction="x"
        )
        assert rsa_none.ok, rsa_none.error
        assert rsa_none.data["eccentricity_ratio"] == 0.0
        assert defaults.ECCENTRICITY_RATIO.name not in {d["name"] for d in rsa_none.data["defaults_applied"]}
        msgs_rsa = rsa_none.data.get("messages", [])
        assert any("Accidental torsion (ASCE 7-22 §12.8.4.2)" in m and "no horizontal rigid diaphragm" in m for m in msgs_rsa)

        # Explicit eccentricity_ratio > 0 fails naming input and clause without adding cases
        cases_before = [lc.id for lc in proj.model.load_patterns]
        elf_bad = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction=direc, eccentricity_ratio=0.05)
        assert not elf_bad.ok
        assert "eccentricity_ratio" in elf_bad.error.message and "12.8.4.2" in elf_bad.error.message
        assert [lc.id for lc in proj.model.load_patterns] == cases_before

        rsa_bad = run_design_rsa(
            proj, mass_source="MS_ASCE7",
            analysis_case_id="RSA_BAD_ECC",
            direction="x",
            eccentricity_ratio=0.05,
        )
        assert not rsa_bad.ok
        assert "eccentricity_ratio" in rsa_bad.error.message and "12.8.4.2" in rsa_bad.error.message
