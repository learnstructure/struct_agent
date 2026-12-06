"""
M2a tests: ``set_seismic_criteria`` and ELF reading ``Project.seismic_criteria`` per direction,
``SeismicAnalysisRecord``, ``LoadCase.elf_record``, D8 old-file refusals, and member-resize ELF regeneration.

Hand calculations (ASCE 7-22):
A 3D frame (kip, ft) with W = 1000 kip in each direction, S_DS = 1.0, S_D1 = 0.6, S_1 = 0.5,
Risk Category II (I_e = 1.0), T = T_a = 0.5 s (h_n = (0.5 / 0.016)^(1/0.9) = 45.676 ft),
special RC moment frame (rc_smf) in X and intermediate RC moment frame (rc_imf) in Y:
- SDC D (Tables 11.6-1 and 11.6-2, p. 108). ``set_seismic_criteria`` reports rc_imf not permitted in SDC D
  (Table 12.2-1, p. 113) without refusing, and ELF still runs (D6).
- X: C_s = S_DS / (R / I_e) = 1.0 / 8 = 0.125 <= S_D1 / (T R / I_e) = 0.6 / (0.5 * 8) = 0.15
  (Eq. 12.8-2/3, p. 124), so V_x = 0.125 * 1000 = 125 kip; elf_record has R = 8, C_d = 5.5.
- Y: C_s = 1.0 / 5 = 0.20 <= 0.6 / (0.5 * 5) = 0.24, so V_y = 200 kip; elf_record has R = 5, C_d = 4.5.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from struct_core import (
    BeamElement,
    ElasticMaterial,
    LoadCase,
    NodalMass,
    Node,
    Project,
    RectangularSection,
    Story,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent import defaults
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.loads import apply_gravity_loads, apply_lateral_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model, modify_project
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _3d_1000kip_frame() -> Project:
    hn_ft = (0.5 / 0.016) ** (1.0 / 0.9)  # Table 12.8-2: Ct=0.016, x=0.9 -> Ta = 0.5 s
    u = parse_units("kip, ft")
    m_node = (1000.0 / 4.0) / (u.consistent_mass_factor * u.gravity_acceleration)
    nodes = [
        Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=20.0, y=0.0, z=0.0),
        Node(id=3, x=20.0, y=20.0, z=0.0), Node(id=4, x=0.0, y=20.0, z=0.0),
        Node(id=5, x=0.0, y=0.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
        Node(id=6, x=20.0, y=0.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
        Node(id=7, x=20.0, y=20.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
        Node(id=8, x=0.0, y=20.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
    ]
    mat = ElasticMaterial(id="C", E=500000.0, nu=0.2, unit_weight=0.0, rho=0.0)
    sec = RectangularSection(id="COL", material_id="C", b=1.5, h=1.5)
    elems = [BeamElement(id=f"C{i}", start_node=i, end_node=i + 4, section_id="COL") for i in (1, 2, 3, 4)]
    model = StructuralModel(
        dimension="3D",
        vertical_axis="Z",
        units="kip, ft",
        nodes=nodes,
        elements=elems,
        materials=[mat],
        sections=[sec],
        supports=[Support.fixed_3d(i) for i in (1, 2, 3, 4)],
        base_elevation=0.0,
        stories=[Story(name="Roof", elevation=hn_ft)],
    )
    return Project(model=model, units="kip, ft")


def test_3d_smf_x_imf_y_hand_calc_and_non_refusal_limitation():
    proj = _3d_1000kip_frame()
    crit_res = set_seismic_criteria(
        proj,
        sds=1.0,
        sd1=0.6,
        s1=0.5,
        system_type_x="rc_smf",
        system_type_y="rc_imf",
        redundancy_factor=1.3,
    )
    assert crit_res.ok, crit_res.error
    d = crit_res.data
    assert d["seismic_design_category"] == "D"
    assert d["risk_category"] == "II"
    assert d["importance_factor"] == 1.0
    assert [df["name"] for df in d["defaults_applied"]] == ["risk_category"]
    assert d["sources"]["risk_category"]["kind"] == "default"
    assert d["sources"]["systems.x.r_factor"]["kind"] == "table"
    assert d["system_limitations"]["x"]["status"] == "not_limited"
    assert d["system_limitations"]["y"]["status"] == "not_permitted"
    assert any("rc_imf" in w and "NOT PERMITTED" in w for w in d["warnings"])

    elf_res = apply_lateral_loads(proj, direction="both", distribution="uniform")
    assert elf_res.ok, elf_res.error
    assert elf_res.data["seismic_base_shear"]["X"] == pytest.approx(125.0, rel=1e-4)
    assert elf_res.data["seismic_base_shear"]["Y"] == pytest.approx(200.0, rel=1e-4)
    assert any("rc_imf" in m and "NOT PERMITTED" in m for m in elf_res.data["messages"])

    cases = {lc.id: lc for lc in proj.model.load_cases}
    rx, ry = cases["EQ_X"].elf_record, cases["EQ_Y"].elf_record
    assert (rx.direction, rx.r_factor, rx.cd, rx.omega_0) == ("x", 8.0, 5.5, 3.0)
    assert (ry.direction, ry.r_factor, ry.cd, ry.omega_0) == ("y", 5.0, 4.5, 3.0)
    assert rx.cs_used == pytest.approx(0.125, rel=1e-6)
    assert ry.cs_used == pytest.approx(0.20, rel=1e-6)
    assert rx.seismic_weight == pytest.approx(1000.0, rel=1e-4)
    assert ry.seismic_weight == pytest.approx(1000.0, rel=1e-4)
    assert rx.base_shear == pytest.approx(125.0, rel=1e-4)
    assert ry.base_shear == pytest.approx(200.0, rel=1e-4)


def test_seismic_without_criteria_and_criteria_without_system_are_refused():
    assert not hasattr(defaults, "SYSTEM_TYPE")
    proj = _3d_1000kip_frame()

    no_crit = apply_lateral_loads(proj, direction="both")
    assert not no_crit.ok and "set_seismic_criteria" in no_crit.error.message

    no_sys = set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.5, redundancy_factor=1.3)
    assert not no_sys.ok and "system_type" in no_sys.error.message


def test_redundancy_factor_q4_and_update_staleness():
    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d"
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok

    # SDC B sets rho = 1.0 from §12.3.4.1 item 1 (table)
    res_b = set_seismic_criteria(proj, sds=0.25, sd1=0.10, s1=0.10, system_type="rc_smf")
    assert res_b.ok, res_b.error
    assert res_b.data["seismic_design_category"] == "B"
    assert res_b.data["systems"]["x"]["redundancy_factor"] == 1.0
    assert res_b.data["sources"]["systems.x.redundancy_factor"]["kind"] == "table"
    assert "12.3.4.1" in res_b.data["sources"]["systems.x.redundancy_factor"]["reference"]

    # Updating SDC B -> SDC D must NOT silently carry the SDC B table rho = 1.0
    to_d_no_rho = set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.5)
    assert not to_d_no_rho.ok and "redundancy_factor" in to_d_no_rho.error.message and "12.3.4.2" in to_d_no_rho.error.message

    # Passing rho = 1.3 succeeds, and ELF + static analysis run
    to_d = set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.5, redundancy_factor=1.3)
    assert to_d.ok, to_d.error
    assert apply_lateral_loads(proj, direction="x", distribution="uniform").ok
    assert generate_load_combinations(proj).ok
    assert run_analysis(proj, analysis_case_id="S1").ok

    # Updating criteria reports changed fields, stale_results, and stale_elf_cases
    upd = set_seismic_criteria(proj, sds=0.8)
    assert upd.ok, upd.error
    assert any(c.startswith("site.sds:") for c in upd.data["changed"])
    assert "S1" in upd.data["stale_results"]
    assert "EQ_X" in upd.data["stale_elf_cases"]


def test_old_project_files_fail_with_d8_messages():
    with pytest.raises(ValidationError, match="set_seismic_criteria"):
        Project.model_validate_json('{"seismic_basis": null}')
    with pytest.raises(ValidationError, match="elf_record"):
        LoadCase.model_validate_json('{"id": "EQ_X", "seismic_params": null}')


def test_resize_regenerates_elf_using_stored_elf_inputs_and_current_criteria():
    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
        col_b=0.40, col_h=0.40, beam_b=0.30, beam_h=0.50,
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.5, system_type="rc_smf", redundancy_factor=1.0).ok
    assert apply_lateral_loads(proj, direction="x", distribution="uniform").ok

    v_before = next(lc for lc in proj.model.load_cases if lc.id == "EQ_X").elf_record.base_shear
    assert set_seismic_criteria(proj, system_type="rc_imf").ok
    resized = modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}])
    assert resized.ok and resized.data["seismic_loads"]["updated"] is True
    eq_after = next(lc for lc in proj.model.load_cases if lc.id == "EQ_X").elf_record
    assert eq_after.r_factor == 5.0
    assert eq_after.base_shear > v_before


def test_criteria_without_site_supports_recorded_rsa_and_refuses_site_consumers():
    from struct_load import seismic_design_category, seismic_parameters
    from struct_agent.tools.design import run_design
    from struct_agent.tools.dynamics import run_response_spectrum

    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok

    no_site = set_seismic_criteria(proj, system_type="rc_smf", redundancy_factor=1.0)
    assert no_site.ok, no_site.error
    assert proj.seismic_criteria.site is None
    assert proj.seismic_criteria.sources["site"].reference == "site values not given"
    assert no_site.data["site_status"] == "site values not given"
    assert no_site.data["unavailable_without_site"] == ["ELF", "design spectrum", "Seismic Design Category", "E_v"]

    elf_refused = apply_lateral_loads(proj, direction="x")
    assert not elf_refused.ok and "site values not given" in elf_refused.error.message
    design_spec_rsa = run_response_spectrum(
        proj, analysis_case_id="RSA_DS", sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", direction="x",
    )
    assert not design_spec_rsa.ok and "sds" in design_spec_rsa.error.message
    with pytest.raises(ValueError, match="criteria.site"):
        seismic_design_category(proj.seismic_criteria)
    with pytest.raises(ValueError, match="criteria.site"):
        seismic_parameters(proj.seismic_criteria, "x")

    # Recorded-motion RSA with system/R matching the criteria: without vertical_seismic_effect='omit', design
    # envelope and run_design refuse missing S_DS; with 'omit' they succeed and report EV_OMITTED_MESSAGE
    from struct_load import EV_OMITTED_MESSAGE

    criteria_before = proj.seismic_criteria.model_copy(deep=True)
    rec_no_ev = run_response_spectrum(
        proj, analysis_case_id="RSA_REC_NO_EV", ground_motion="elcentro",
        r_factor=8.0, system_type="rc_smf", direction="x",
    )
    assert not rec_no_ev.ok and "S_DS" in rec_no_ev.error.message
    assert proj.seismic_criteria == criteria_before

    assert set_seismic_criteria(proj, vertical_seismic_effect="omit").ok
    rec_rsa = run_response_spectrum(
        proj, analysis_case_id="RSA_REC", ground_motion="elcentro",
        r_factor=8.0, system_type="rc_smf", direction="x",
    )
    assert rec_rsa.ok, rec_rsa.error
    assert EV_OMITTED_MESSAGE in rec_rsa.data["messages"]
    assert proj.seismic_analysis.procedure == "rsa"
    des_res = run_design(proj, design_case_id="D", analysis_case_id="RSA_REC_design")
    assert des_res.ok, des_res.error
    assert EV_OMITTED_MESSAGE in des_res.data["notes"]


def test_rsa_never_writes_criteria_checks_all_mismatches_and_preserves_analysis_record():
    from struct_agent.tools.dynamics import run_response_spectrum

    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok

    # Design-level RSA without criteria is refused naming set_seismic_criteria
    no_crit = run_response_spectrum(
        proj, analysis_case_id="RSA_NO_CRIT", sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", direction="x",
    )
    assert not no_crit.ok and "set_seismic_criteria" in no_crit.error.message
    assert proj.seismic_criteria is None

    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, s1=0.5, risk_category="II", system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    criteria_before = proj.seismic_criteria.model_copy(deep=True)
    assert apply_lateral_loads(proj, direction="x", distribution="uniform").ok
    prior_analysis = proj.seismic_analysis.model_copy(deep=True)

    # Unknown system does NOT overwrite criteria or clear prior seismic_analysis
    bad_sys = run_response_spectrum(
        proj, analysis_case_id="RSA_BAD", sds=1.0, sd1=0.6, r_factor=8.0, system_type="not_a_system", direction="x",
    )
    assert not bad_sys.ok
    assert proj.seismic_criteria == criteria_before
    assert proj.seismic_analysis == prior_analysis

    # Each mismatched parameter is refused and names both given and criteria values
    for label, bad_kw, v1, v2 in (
        ("sds", {"sds": 0.8, "sd1": 0.6, "r_factor": 8.0, "system_type": "rc_smf"}, "0.8", "1"),
        ("sd1", {"sds": 1.0, "sd1": 0.4, "r_factor": 8.0, "system_type": "rc_smf"}, "0.4", "0.6"),
        ("s1", {"sds": 1.0, "sd1": 0.6, "s1": 0.7, "r_factor": 8.0, "system_type": "rc_smf"}, "0.7", "0.5"),
        ("r_factor", {"sds": 1.0, "sd1": 0.6, "r_factor": 5.0, "system_type": "rc_smf"}, "5", "8"),
        ("system_type", {"sds": 1.0, "sd1": 0.6, "r_factor": 5.0, "system_type": "rc_imf"}, "rc_imf", "rc_smf"),
        ("risk_category", {"sds": 1.0, "sd1": 0.6, "risk_category": "III", "r_factor": 8.0, "system_type": "rc_smf"}, "III", "II"),
        ("importance_factor", {"sds": 1.0, "sd1": 0.6, "importance_factor": 1.5, "r_factor": 8.0, "system_type": "rc_smf"}, "1.5", "1"),
    ):
        res = run_response_spectrum(proj, analysis_case_id=f"RSA_MISMATCH_{label}", direction="x", **bad_kw)
        assert not res.ok, label
        assert v1 in res.error.message and v2 in res.error.message, (label, res.error.message)
        assert proj.seismic_criteria == criteria_before


def test_elastic_recorded_rsa_without_criteria_runs_and_design_is_refused():
    from struct_agent.tools.design import run_design
    from struct_agent.tools.dynamics import run_response_spectrum

    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok

    elastic_res = run_response_spectrum(
        proj, analysis_case_id="RSA_ELASTIC", ground_motion="elcentro", direction="x",
    )
    assert elastic_res.ok, elastic_res.error
    assert elastic_res.data["design_case_id"] is None
    assert any("set_seismic_criteria" in m for m in elastic_res.data["messages"])
    assert proj.seismic_criteria is None
    assert proj.seismic_analysis is not None and proj.seismic_analysis.procedure == "rsa"
    assert proj.seismic_analysis.note == "elastic: no R/I_e reduction, no design spectrum"

    design_refused = run_design(proj, design_case_id="D_EL", analysis_case_id="RSA_ELASTIC")
    assert not design_refused.ok and "seismic-only" in design_refused.error.message
