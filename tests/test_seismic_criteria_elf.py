"""
M2a tests: ``set_seismic_criteria`` and ELF reading ``Project.seismic_criteria`` per direction,
LoadPattern.elf_record and member-resize ELF regeneration.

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
    LoadPattern,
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
from struct_agent.tools.loads import apply_gravity_loads, apply_seismic_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model, modify_project
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from rsa_helpers import run_design_rsa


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
        vertical_axis="z",

        nodes=nodes,
        elements=elems,
        materials=[mat],
        sections=[sec],
        supports=[Support.fixed_3d(i) for i in (1, 2, 3, 4)],
        base_elevation=0.0,
        stories=[Story(name="Roof", elevation=hn_ft)],
    )
    project = Project(model=model, units="kip, ft")
    # A hand-made model has no mass source (D17): the modeler defines the ASCE 7-22 §12.7.2 source
    from struct_agent.tools.loads import define_mass_source

    assert define_mass_source(project, asce7_auto=True).ok
    return project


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

    elf_res = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both", distribution="uniform")
    assert elf_res.ok, elf_res.error
    assert elf_res.data["seismic_base_shear"]["x"] == pytest.approx(125.0, rel=1e-4)
    assert elf_res.data["seismic_base_shear"]["y"] == pytest.approx(200.0, rel=1e-4)
    assert any("rc_imf" in m and "NOT PERMITTED" in m for m in elf_res.data["messages"])

    cases = {lc.id: lc for lc in proj.model.load_patterns}
    rx, ry = cases["EQ_X"].elf_record, cases["EQ_Y"].elf_record
    px, py = rx.inputs.parameters, ry.inputs.parameters  # D27 S3a: the pattern's own parameters, filled
    assert (rx.direction, px.system_type, px.r_factor, px.cd) == ("x", "rc_smf", 8.0, 5.5)
    assert (ry.direction, py.system_type, py.r_factor, py.cd) == ("y", "rc_imf", 5.0, 4.5)
    sx, sy = elf_res.data["elf_summaries"]["EQ_X"], elf_res.data["elf_summaries"]["EQ_Y"]  # D27 S3b: run numbers
    assert sx["cs"] == pytest.approx(0.125, rel=1e-6)
    assert sy["cs"] == pytest.approx(0.20, rel=1e-6)
    assert sx["seismic_weight"] == pytest.approx(1000.0, rel=1e-4)
    assert sy["seismic_weight"] == pytest.approx(1000.0, rel=1e-4)
    assert sx["base_shear"] == pytest.approx(125.0, rel=1e-4)
    assert sy["base_shear"] == pytest.approx(200.0, rel=1e-4)


def test_seismic_without_criteria_and_criteria_without_system_are_refused():
    assert not hasattr(defaults, "SYSTEM_TYPE")
    proj = _3d_1000kip_frame()

    no_crit = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both")
    assert not no_crit.ok and "set_seismic_criteria" in no_crit.error.message

    no_s1 = set_seismic_criteria(proj, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.3)
    assert not no_s1.ok and "Missing: s1." in no_s1.error.message and "§11.4.3" in no_s1.error.message
    assert proj.seismic_criteria is None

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
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", distribution="uniform").ok
    assert generate_load_combinations(proj).ok
    assert run_analysis(proj).ok

    # Updating criteria reports the changed fields and the definitions that now differ (D27 S3a); the analysis
    # results stay current and the ELF pattern keeps its own S_DS until it is defined again
    upd = set_seismic_criteria(proj, sds=0.8)
    assert upd.ok, upd.error
    assert any(c.startswith("site.sds:") for c in upd.data["changed"])
    assert [(r["definition_id"], r["field"]) for r in upd.data["differences"]] == [("EQ_X", "sds")]
    assert "stale_results" not in upd.data
    rerun = run_analysis(proj)
    assert rerun.ok and rerun.data["generated_loads"]["elf"]["EQ_X"]["changed"] is False
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", distribution="uniform").ok
    assert run_analysis(proj).data["generated_loads"]["elf"]["EQ_X"]["changed"] is False  # regenerated by the tool
    assert next(lc for lc in proj.model.load_patterns if lc.id == "EQ_X").elf_record.inputs.parameters.sds == 0.8


def test_resize_recomputes_elf_at_the_next_analysis_and_the_criteria_do_not():
    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
        col_b=0.40, col_h=0.40, beam_b=0.30, beam_h=0.50,
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.5, system_type="rc_smf", redundancy_factor=1.0).ok
    gen = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", distribution="uniform")
    assert gen.ok

    v_before = gen.data["seismic_base_shear"]["x"]
    fx_before = [pl.fx for pl in next(lc for lc in proj.model.load_patterns if lc.id == "EQ_X").point_loads]
    assert set_seismic_criteria(proj, system_type="rc_imf").ok
    resized = modify_project(proj, sections=[{"id": "COL", "b": 0.60, "h": 0.60}])
    assert resized.ok
    assert [pl.fx for pl in next(lc for lc in proj.model.load_patterns if lc.id == "EQ_X").point_loads] == fx_before
    assert run_analysis(proj).ok
    eq_after = next(lc for lc in proj.model.load_patterns if lc.id == "EQ_X").elf_record
    assert eq_after.inputs.parameters.r_factor == 8.0  # D27 S3a: the pattern keeps its own R
    assert proj.analysis_results["EQ_X"].elf_summary.base_shear != v_before  # the stiffer columns shorten T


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

    elf_refused = apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x")
    assert not elf_refused.ok and "site.sds is not set" in elf_refused.error.message
    from struct_agent import define_response_spectrum_function

    design_spec = define_response_spectrum_function(proj, "ASCE7", "asce7_22_two_period")
    assert not design_spec.ok and "site.sds" in design_spec.error.message
    with pytest.raises(ValueError, match="criteria.site"):
        seismic_design_category(proj.seismic_criteria)

    # Recorded-motion RSA with system/R on criteria: without vertical_seismic_effect='omit', design
    # envelope and run_design refuse missing S_DS; with 'omit' they succeed and report EV_OMITTED_MESSAGE
    from struct_load import EV_OMITTED_MESSAGE

    criteria_before = proj.seismic_criteria.model_copy(deep=True)
    rec_no_ev = run_response_spectrum(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_REC_NO_EV", ground_motion="elcentro", direction="x",
    )
    assert rec_no_ev.ok
    assert proj.seismic_criteria == criteria_before

    assert set_seismic_criteria(proj, vertical_seismic_effect="omit").ok
    rec_rsa = run_response_spectrum(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_REC", ground_motion="elcentro", direction="x",
    )
    assert rec_rsa.ok, rec_rsa.error
    des_res = run_design(proj, design_case_id="D")
    assert not des_res.ok


def test_rsa_never_writes_criteria_checks_all_mismatches_and_preserves_analysis_record():
    from struct_agent.tools.dynamics import run_response_spectrum

    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok

    # A design spectrum filled from criteria without criteria is refused naming set_seismic_criteria
    from struct_agent import define_response_spectrum_function

    no_crit = define_response_spectrum_function(proj, "ASCE7", "asce7_22_two_period")
    assert not no_crit.ok and "set_seismic_criteria" in no_crit.error.message
    assert proj.seismic_criteria is None

    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, s1=0.5, risk_category="II", system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    criteria_before = proj.seismic_criteria.model_copy(deep=True)
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x", distribution="uniform").ok
    prior_analysis = proj.model.elf_patterns()

    # Removed seismic value arguments are rejected; a design-level run never writes the criteria (D27 S3a: its design
    # block holds R and I_e)
    with pytest.raises(TypeError):
        run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_BAD", sds=1.0, sd1=0.6, r_factor=8.0, direction="x")
    explicit_r = run_design_rsa(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_R4", spectrum_scale=0.5, direction="x",
        design={"r_factor": 4.0},
    )
    assert explicit_r.ok, explicit_r.error
    assert explicit_r.data["acceleration_scale_factor"]["x"] == pytest.approx(9.80665 * 0.5 / 4.0, rel=1e-12)
    assert proj.seismic_criteria == criteria_before
    assert proj.model.elf_patterns() == prior_analysis


def test_elastic_recorded_rsa_without_criteria_runs_and_design_is_refused():
    from struct_agent.tools.design import run_design
    from struct_agent.tools.dynamics import run_response_spectrum

    proj = create_frame_model(
        fc=27580.0, num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok

    elastic_res = run_response_spectrum(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA_ELASTIC", ground_motion="elcentro", direction="x",
    )
    assert elastic_res.ok, elastic_res.error
    assert proj.seismic_criteria is None
    assert elastic_res.data["rsa_summary"]["elastic"]

    design_refused = run_design(proj, design_case_id="D_EL")
    assert not design_refused.ok and "generate_load_combinations" in design_refused.error.message
