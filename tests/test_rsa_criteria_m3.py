"""M3 tests for run_response_spectrum with spectrum functions and design blocks (D27 S3a), modal_case_id, and notes."""

from __future__ import annotations

import pytest

from struct_core import (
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
from rsa_helpers import run_design_rsa, user_function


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

    res_d = run_design_rsa(proj_d, mass_source="MS_ASCE7", analysis_case_id="RSA_D", direction="x")
    assert res_d.ok, res_d.error
    assert res_d.data["function_id"] == "ASCE7"
    assert res_d.data["design"] is True
    assert res_d.data["spectrum_note"] == TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in res_d.data["messages"]
    assert res_d.data["rsa_summary"]["spectrum_note"] == TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA_D"].notes

    ts, sas = asce7_design_spectrum_points(sds=1.0, sd1=0.6, tl=8.0)
    from struct_agent import define_response_spectrum_analysis

    fid = user_function(proj_u, list(zip(ts, sas)))
    assert define_response_spectrum_analysis(proj_u, "RSA_U", "x", fid, design={}).ok  # design level, filled
    res_u = run_response_spectrum(proj_u, mass_source="MS_ASCE7", analysis_case_id="RSA_U")
    assert res_u.ok, res_u.error
    assert res_u.data["function_id"] == fid
    assert res_u.data["design"] is True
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
    res_d = run_design_rsa(proj_d, mass_source="MS_ASCE7", analysis_case_id="RSA3_D", direction="both")
    assert res_d.ok, res_d.error
    assert res_d.data["spectrum_note"] == TWO_PERIOD_DESIGN_SPECTRUM_NOTE
    assert TWO_PERIOD_DESIGN_SPECTRUM_NOTE in proj_d.analysis_results["RSA3_D_X"].notes

    from struct_agent import define_response_spectrum_analysis

    ts, sas = asce7_design_spectrum_points(sds=1.0, sd1=0.6, tl=8.0)
    fid = user_function(proj_u, list(zip(ts, sas)))
    assert define_response_spectrum_analysis(proj_u, "RSA3_UX", "x", fid, design={}).ok
    assert define_response_spectrum_analysis(proj_u, "RSA3_UY", "y", fid, design={}, paired_case_id="RSA3_UX").ok
    res_u = run_response_spectrum(proj_u, mass_source="MS_ASCE7", analysis_case_id="RSA3_UX",
                                  paired_case_id="RSA3_UY")
    assert res_u.ok, res_u.error
    assert res_d.data["base_shear_by_direction"]["x"] == pytest.approx(
        res_u.data["base_shear_by_direction"]["x"], rel=1e-3
    )
    assert res_d.data["base_shear_by_direction"]["y"] == pytest.approx(
        res_u.data["base_shear_by_direction"]["y"], rel=1e-3
    )
    assert res_d.data["max_moment_envelope"] == pytest.approx(res_u.data["max_moment_envelope"], rel=1e-3)


def test_design_block_r_is_checked_against_table_12_2_1():
    """D27 S3a: the scale g I_e/R comes from the case's design block; an R outside Table 12.2-1 is a unit slip."""
    proj = _frame_2d_with_criteria()
    ok_res = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_OK", spectrum_scale=1.0)
    assert ok_res.ok, ok_res.error
    assert ok_res.data["acceleration_scale_factor"]["x"] == pytest.approx(9.80665 / 8.0, rel=1e-12)

    bad_res = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_R16", design={"r_factor": 16.0})
    assert not bad_res.ok
    assert "R = 16 is outside 1 to 8" in bad_res.error.message


def test_modal_case_id_validation():
    proj = create_frame_model(
        fc=27580.0, bays_x=1, bays_y=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="3d"
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5, two_way=True).ok
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, tl=8.0, system_type="rc_smf", redundancy_factor=1.0
    ).ok
    proj.model.analysis_cases = [
        ModalAnalysis(mass_source_id="MS_ASCE7", id="MODAL_A", num_modes=6),
    ]

    bad_static = run_design_rsa(
        proj, analysis_case_id="RSA_BAD_MOD", modal_case_id="STAT_DEAD"
    )
    assert not bad_static.ok
    assert "STAT_DEAD" in bad_static.error.message

    ok_modal = run_design_rsa(
        proj, analysis_case_id="RSA_GOOD_MOD", modal_case_id="MODAL_A"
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

    res = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_XY", direction="both")
    assert res.ok, res.error
    dx = res.data["elf_scaling"]["directions"]["x"]
    dy = res.data["elf_scaling"]["directions"]["y"]
    assert dx["r_factor"] == pytest.approx(8.0)
    assert dy["r_factor"] == pytest.approx(5.0)
    # W of the RSA's mass source: the automatic ASCE 7-22 §12.7.2 one (model.mass_sources[0] stays unset)
    ms = calculate_mass_source(proj, mass_source=create_asce7_mass_source(proj.model, units=proj.units))
    designs = {c.direction: c.design for c in proj.model.analysis_cases if str(c.id).startswith("RSA_XY_")}
    cs_x = calculate_seismic_response_coefficient(seismic_parameters(designs["x"]), dx["period_used"])
    cs_y = calculate_seismic_response_coefficient(seismic_parameters(designs["y"]), dy["period_used"])
    assert dx["cs"] == pytest.approx(cs_x, rel=1e-12)
    assert dy["cs"] == pytest.approx(cs_y, rel=1e-12)
    # V of the ELF code: four story weights rounded to 0.01 and V to 0.001 (struct_load.calculate_seismic_elf)
    assert dx["elf_base_shear"] == pytest.approx(cs_x * ms.total_seismic_weight["x"], abs=cs_x * 4 * 0.005 + 5e-4)
    assert dy["elf_base_shear"] == pytest.approx(cs_y * ms.total_seismic_weight["y"], abs=cs_y * 4 * 0.005 + 5e-4)
    assert dx["elf_base_shear"] == pytest.approx(cs_x * dx["seismic_weight"], abs=5e-4)
    assert dy["elf_base_shear"] == pytest.approx(cs_y * dy["seismic_weight"], abs=5e-4)
    assert dy["cs"] > dx["cs"]

    # 2. Different T_a per direction: rc_smf (Ct=0.0466, x=0.9) in X vs steel_smf (Ct=0.0724, x=0.8) in Y
    assert set_seismic_criteria(
        proj, system_type_x="rc_smf", system_type_y="steel_smf", redundancy_factor=1.0,
    ).ok
    res2 = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_TA", direction="both")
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
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_GM", ground_motion="elcentro", direction="x"
    )
    assert elastic.ok, elastic.error
    assert elastic.data["design"] is False

    des = run_design(proj, design_case_id="D_EL")
    assert not des.ok
    assert "generate_load_combinations" in des.error.message

    # D27 S3a: a design-level case holds its parameters, so validate_model needs no seismic_criteria for it
    from struct_core import Asce7TwoPeriodSpectrumFunction, SeismicDesignParameters

    proj.model.response_spectrum_functions = [Asce7TwoPeriodSpectrumFunction(id="ASCE7", sds=1.0, sd1=0.6, tl=8.0)]
    proj.model.analysis_cases = [
        ModalAnalysis(mass_source_id="MS_ASCE7", id="MODAL", num_modes=3),
        ResponseSpectrumAnalysis(id="RSX", direction="x", function_id="ASCE7", modal_case_id="MODAL", spectrum_scale=1.0,
                                 design=SeismicDesignParameters(sds=1.0, sd1=0.6, s1=None, tl=8.0, importance_factor=1.0,
                                                                system_type="rc_smf", r_factor=8.0, cd=5.5)),
    ]
    assert proj.seismic_criteria is None
    v_res = validate_model(proj)
    assert "set_seismic_criteria" not in " ".join(v_res.data.get("errors", []))
