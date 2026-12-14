"""M3 tests for run_response_spectrum reading Project.seismic_criteria, modal_case_id, scale check, and notes."""

from __future__ import annotations

import pytest

from struct_core import (
    LinearStaticAnalysis,
    ModalAnalysis,
    ResponseSpectrumAnalysis,
    TWO_PERIOD_DESIGN_SPECTRUM_NOTE,
)
from struct_load import (
    asce7_design_spectrum_points,
    calculate_mass_source,
    calculate_seismic_response_coefficient,
    create_asce7_mass_source,
    evaluate_asce7_design_spectrum,
    seismic_parameters,
)
from struct_agent.tools.design import run_design
from struct_agent.tools.dynamics import run_response_spectrum
from struct_agent.tools.loads import apply_gravity_loads
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from struct_agent.validation.model import validate_model


def _frame_2d_with_criteria(*, set_criteria: bool = True):
    proj = create_frame_model(
        fc=27580.0, num_bays=2, bay_width=5.0, num_stories=3, story_height=3.5, dimension="2d"
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    if set_criteria:
        assert set_seismic_criteria(
            proj, sds=1.0, sd1=0.6, tl=8.0, system_type="rc_smf", risk_category="II", redundancy_factor=1.0
        ).ok
    return proj


def test_design_vs_user_spectrum_equal_results_and_exception_2_notes():
    # Hand calculations (ASCE 7-22 §11.4.5.2, p. 107): S_DS=1.0, S_D1=0.6, T_L=8 s
    # T_0 = 0.2 * 0.6 / 1.0 = 0.12 s, T_S = 0.6 s
    assert evaluate_asce7_design_spectrum(0.1, sds=1.0, sd1=0.6, tl=8.0) == pytest.approx(0.90, rel=1e-12)
    assert evaluate_asce7_design_spectrum(2.0, sds=1.0, sd1=0.6, tl=8.0) == pytest.approx(0.30, rel=1e-12)
    assert evaluate_asce7_design_spectrum(10.0, sds=1.0, sd1=0.6, tl=8.0) == pytest.approx(0.048, rel=1e-12)

    proj_d = _frame_2d_with_criteria()
    proj_u = _frame_2d_with_criteria()

    res_d = run_response_spectrum(proj_d, analysis_case_id="RSA_D", spectrum="design", direction="x")
    assert res_d.ok, res_d.error
    assert res_d.data["spectrum"] == "design"
    assert res_d.data["design_level"] is True
    assert res_d.data["spectrum_note"] == TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in res_d.data["messages"]
    assert res_d.data["seismic_analysis"]["spectrum_note"] == TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA_D"].notes
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA_D_EX"].notes
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA_D_design"].notes

    ts, sas = asce7_design_spectrum_points(sds=1.0, sd1=0.6, tl=8.0)
    res_u = run_response_spectrum(
        proj_u,
        analysis_case_id="RSA_U",
        spectrum="user",
        spectrum_curve=list(zip(ts, sas)),
        design_level=True,
        direction="x",
    )
    assert res_u.ok, res_u.error
    assert res_u.data["spectrum"] == "user"
    assert res_u.data["design_level"] is True
    assert "spectrum_note" not in res_u.data
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE not in proj_u.analysis_results["RSA_U"].notes
    assert res_d.data["base_shear_by_direction"]["x"] == pytest.approx(
        res_u.data["base_shear_by_direction"]["x"], rel=1e-3
    )
    assert res_d.data["max_moment_envelope"] == pytest.approx(res_u.data["max_moment_envelope"], rel=1e-3)


def test_design_vs_user_3d_exact_points_equal_results():
    proj_base = create_frame_model(
        fc=27580.0, bays_x=1, bays_y=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="3d"
    ).data["project"]
    assert apply_gravity_loads(proj_base, occupancy="office", superimposed_dead=1.5, two_way=True).ok
    assert set_seismic_criteria(
        proj_base, sds=1.0, sd1=0.6, tl=8.0, system_type="rc_smf", risk_category="II", redundancy_factor=1.0
    ).ok

    proj_d = proj_base.model_copy(deep=True)
    proj_u = proj_base.model_copy(deep=True)
    res_d = run_response_spectrum(proj_d, analysis_case_id="RSA3_D", spectrum="design", direction="both")
    assert res_d.ok, res_d.error
    assert res_d.data["spectrum_note"] == TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA3_D"].notes
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA3_D_EX"].notes
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA3_D_EY"].notes
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA3_D_design"].notes

    ts, sas = asce7_design_spectrum_points(sds=1.0, sd1=0.6, tl=8.0)
    res_u = run_response_spectrum(
        proj_u,
        analysis_case_id="RSA3_U",
        spectrum="user",
        spectrum_curve=list(zip(ts, sas)),
        design_level=True,
        direction="both",
    )
    assert res_u.ok, res_u.error
    assert res_d.data["base_shear_by_direction"]["x"] == pytest.approx(
        res_u.data["base_shear_by_direction"]["x"], rel=1e-3
    )
    assert res_d.data["base_shear_by_direction"]["y"] == pytest.approx(
        res_u.data["base_shear_by_direction"]["y"], rel=1e-3
    )
    assert res_d.data["max_moment_envelope"] == pytest.approx(res_u.data["max_moment_envelope"], rel=1e-3)


def test_scale_factor_check_passes_at_g_ie_over_r_and_refuses_half():
    proj = _frame_2d_with_criteria()
    ok_res = run_response_spectrum(proj, analysis_case_id="RSA_OK", spectrum="design", spectrum_scale=1.0)
    assert ok_res.ok, ok_res.error

    bad_res = run_response_spectrum(proj, analysis_case_id="RSA_HALF", spectrum="design", spectrum_scale=0.5)
    assert not bad_res.ok
    assert "implies R/I_e = 16" in bad_res.error.message


def test_modal_case_id_validation():
    proj = create_frame_model(
        fc=27580.0, bays_x=1, bays_y=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="3d"
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5, two_way=True).ok
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, tl=8.0, system_type="rc_smf", redundancy_factor=1.0
    ).ok
    proj.model.analysis_cases = [
        LinearStaticAnalysis(id="STAT_DEAD", load_case_id="Dead"),
        ModalAnalysis(id="MODAL_A", num_modes=6),
    ]

    bad_static = run_response_spectrum(
        proj, analysis_case_id="RSA_BAD_MOD", spectrum="design", modal_case_id="STAT_DEAD"
    )
    assert not bad_static.ok
    assert "ModalAnalysis" in bad_static.error.message

    ok_modal = run_response_spectrum(
        proj, analysis_case_id="RSA_GOOD_MOD", spectrum="design", modal_case_id="MODAL_A"
    )
    assert ok_modal.ok, ok_modal.error


def test_section_12_9_1_4_uses_directional_r_and_ta():
    # 1. M2a 3D frame: rc_smf (R=8) in X and rc_imf (R=5) in Y
    proj = create_frame_model(
        fc=27580.0, bays_x=2, bays_y=1, bay_width_x=6.0, bay_width_y=5.0,
        num_stories=4, story_height=3.5, dimension="3d", slab_type="concrete_slab",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5, two_way=True).ok
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, tl=8.0,
        system_type_x="rc_smf", system_type_y="rc_imf", redundancy_factor=1.0,
    ).ok

    res = run_response_spectrum(proj, analysis_case_id="RSA_XY", spectrum="design", direction="both")
    assert res.ok, res.error
    dx = res.data["elf_scaling"]["directions"]["x"]
    dy = res.data["elf_scaling"]["directions"]["y"]
    assert dx["r_factor"] == pytest.approx(8.0)
    assert dy["r_factor"] == pytest.approx(5.0)
    # W of the RSA's mass source: the automatic ASCE 7-22 §12.7.2 one (model.mass_source stays unset)
    ms = calculate_mass_source(proj, mass_source=create_asce7_mass_source(proj.model, units=proj.metadata.units))
    cs_x = calculate_seismic_response_coefficient(seismic_parameters(proj.seismic_criteria, "x"), dx["period_used"])
    cs_y = calculate_seismic_response_coefficient(seismic_parameters(proj.seismic_criteria, "y"), dy["period_used"])
    assert dx["cs"] == pytest.approx(cs_x, rel=1e-12)
    assert dy["cs"] == pytest.approx(cs_y, rel=1e-12)
    # V of the ELF code: four story weights rounded to 0.01 and V to 0.001 (struct_load.calculate_seismic_elf)
    assert dx["elf_base_shear"] == pytest.approx(cs_x * ms.total_seismic_weight["X"], abs=cs_x * 4 * 0.005 + 5e-4)
    assert dy["elf_base_shear"] == pytest.approx(cs_y * ms.total_seismic_weight["Y"], abs=cs_y * 4 * 0.005 + 5e-4)
    assert dx["elf_base_shear"] == pytest.approx(cs_x * dx["seismic_weight"], abs=5e-4)
    assert dy["elf_base_shear"] == pytest.approx(cs_y * dy["seismic_weight"], abs=5e-4)
    assert dy["cs"] > dx["cs"]

    # 2. Different T_a per direction: rc_smf (Ct=0.0466, x=0.9) in X vs steel_smf (Ct=0.0724, x=0.8) in Y
    assert set_seismic_criteria(
        proj, system_type_x="rc_smf", system_type_y="steel_smf", redundancy_factor=1.0,
    ).ok
    res2 = run_response_spectrum(proj, analysis_case_id="RSA_TA", spectrum="design", direction="both")
    assert res2.ok, res2.error
    hn = 14.0
    dx2 = res2.data["elf_scaling"]["directions"]["x"]
    dy2 = res2.data["elf_scaling"]["directions"]["y"]
    assert dx2["ta"] == pytest.approx(round(0.0466 * hn ** 0.9, 3), rel=1e-9)
    assert dy2["ta"] == pytest.approx(round(0.0724 * hn ** 0.8, 3), rel=1e-9)
    assert dx2["ta"] != pytest.approx(dy2["ta"], rel=1e-3)


def test_elastic_ground_motion_without_criteria_and_validate_model_design_case():
    proj = _frame_2d_with_criteria(set_criteria=False)
    elastic = run_response_spectrum(
        proj, analysis_case_id="RSA_GM", ground_motion="elcentro", design_level=False, direction="x"
    )
    assert elastic.ok, elastic.error
    assert elastic.data["design_level"] is False

    des = run_design(proj, design_case_id="D_EL", analysis_case_id="RSA_GM")
    assert not des.ok
    assert "seismic-only" in des.error.message

    # validate_model fails on a Project with a 'design' RSA case and no seismic_criteria
    proj.model.analysis_cases = [
        ModalAnalysis(id="MODAL", num_modes=3),
        ResponseSpectrumAnalysis(id="RSX", direction="X", spectrum="design", modal_case_id="MODAL", spectrum_scale=1.0),
    ]
    v_res = validate_model(proj)
    assert not v_res.ok and "set_seismic_criteria" in " ".join(v_res.data.get("errors", []))
