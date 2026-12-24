"""
Milestone 6 tests for struct_agent rigid floor diaphragms:
- Deterministic ASCE 7-22 §12.3.1.2 & Table 12.3-1 eligibility checker
- create_frame_model, create_model_from_plan_draft, create_project, inspect_project, validate_model
- End-to-end verification of every agent analysis tool with rigid diaphragms:
  run_analysis (static + cracked + 2nd-order, modal), inspect_analysis_results,
  run_response_spectrum (with _rsa_support_reactions, _rsa_story_response, _rsa_drift_checks),
  run_time_history, and verify_with_csi (mocked + live).
"""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import math
from typing import Any, Dict, List

import numpy as np
import pytest
from struct_core import NodalMass

from struct_agent.tools import (
    apply_gravity_loads,
    apply_seismic_loads,
    create_frame_model,
    create_model_from_plan_draft,
    create_project,
    generate_load_combinations,
    inspect_analysis_results,
    inspect_project,
    run_analysis,
    run_response_spectrum,
    run_time_history,
    set_seismic_criteria,
    validate_model,
    verify_with_csi,
)
from struct_agent.llm.schemas import get_tool_schemas, normalize_tool_arguments
from struct_load import check_rigid_diaphragm_eligibility
from rsa_helpers import run_design_rsa


def _assert_floor_rigid_kinematics(model: Any, disp_map: Dict[Any, Any], tol: float = 1e-10) -> None:
    nodes_by_id = {n.id: n for n in model.nodes}
    for d in model.diaphragms:
        pts = [nodes_by_id[nid] for nid in d.node_ids]
        ref = pts[0]
        dr = disp_map[ref.id]
        for pt in pts[1:]:
            dp = disp_map[pt.id]
            exp_ux = float(dr.ux) - (float(pt.y) - float(ref.y)) * float(dr.rz)
            exp_uy = float(dr.uy) + (float(pt.x) - float(ref.x)) * float(dr.rz)
            assert float(dp.ux) == pytest.approx(exp_ux, abs=tol, rel=1e-9)
            assert float(dp.uy) == pytest.approx(exp_uy, abs=tol, rel=1e-9)
            assert float(dp.rz) == pytest.approx(float(dr.rz), abs=tol, rel=1e-9)


# ── ASCE 7-22 §12.3.1.2 deterministic eligibility & model builders ──────────────────────────────────────────────


def test_asce7_12_3_1_2_eligibility_on_create_frame_model():
    # 1. Default without slab_type: does NOT apply, reports undetermined condition
    res_undet = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=2,
        bay_width_x=6.0,
        bay_width_y=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
    )
    assert res_undet.ok, res_undet.error
    p_undet = res_undet.data["project"]
    assert p_undet.model.diaphragms == []
    assert res_undet.data["n_diaphragms"] == 0
    da = res_undet.data["diaphragm_assumption"]
    assert da["applied"] is False
    assert "diaphragm_construction" in da["undetermined_conditions"]
    assert not any(d.name == "rigid_diaphragm" for d in p_undet.defaults_applied)

    # 2. Eligible concrete_slab and concrete_filled_metal_deck: auto-applies D1, D2
    for slab in ("concrete_slab", "concrete_filled_metal_deck"):
        res_ok = create_frame_model(
            fc=30000.0,
            bays_x=2,
            bays_y=2,
            bay_width_x=6.0,
            bay_width_y=5.0,
            num_stories=2,
            story_height=3.5,
            dimension="3d",
            slab_type=slab,
        )
        assert res_ok.ok, res_ok.error
        proj = res_ok.data["project"]
        assert [d.id for d in proj.model.diaphragms] == ["D1", "D2"]
        assert res_ok.data["n_diaphragms"] == 2
        assert res_ok.data["diaphragm_assumption"]["applied"] is True
        assert res_ok.data["diaphragm_assumption"]["eligible"] is True
        assert any(d.name == "rigid_diaphragm" for d in proj.defaults_applied)

    # 3. Non-permitted slab construction (wood, untopped_metal_deck): fails construction
    for bad_slab in ("wood", "untopped_metal_deck"):
        res_bad = create_frame_model(
            fc=30000.0,
            bays_x=2,
            bays_y=2,
            bay_width=5.0,
            num_stories=2,
            story_height=3.5,
            dimension="3d",
            slab_type=bad_slab,
        )
        assert res_bad.ok
        assert res_bad.data["project"].model.diaphragms == []
        assert "diaphragm_construction" in res_bad.data["diaphragm_assumption"]["failed_conditions"]

    # 4. Span-to-depth > 3.0 (L_x = 20 m, L_y = 5 m -> 4.0 > 3.0): fails
    res_slender = create_frame_model(
        fc=30000.0,
        bay_widths_x=[10.0, 10.0],
        bay_widths_y=[5.0],
        story_heights=[3.5, 3.5],
        dimension="3d",
        slab_type="concrete_slab",
    )
    assert res_slender.ok
    assert res_slender.data["project"].model.diaphragms == []
    assert "span_to_depth_ratio" in res_slender.data["diaphragm_assumption"]["failed_conditions"]

    # 5. Openings > 25% fail vs <= 25% pass
    res_open_fail = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=2,
        bay_width=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
        diaphragm_opening_ratio=0.30,
    )
    assert res_open_fail.ok
    assert res_open_fail.data["project"].model.diaphragms == []
    assert "type_3_diaphragm_discontinuity" in res_open_fail.data["diaphragm_assumption"]["failed_conditions"]

    res_open_ok = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=2,
        bay_width=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
        diaphragm_opening_ratio=0.20,
    )
    assert res_open_ok.ok and res_open_ok.data["n_diaphragms"] == 2

    # 6. Opt-out rigid_diaphragm=False on an eligible model
    res_optout = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=2,
        bay_width=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
        rigid_diaphragm=False,
    )
    assert res_optout.ok
    assert res_optout.data["project"].model.diaphragms == []
    assert res_optout.data["diaphragm_assumption"]["mode"] == "disabled"
    assert res_optout.data["diaphragm_assumption"]["applied"] is False

    # 7. Forced override rigid_diaphragm=True on non-eligible 3D applies diaphragms with warning
    res_force = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=2,
        bay_width=5.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="wood",
        rigid_diaphragm=True,
    )
    assert res_force.ok
    assert res_force.data["n_diaphragms"] == 2
    assert "warning" in res_force.data["diaphragm_assumption"]

    # 8. 2D refuses explicit rigid_diaphragm=True; default 2D stays unchanged
    res_2d_ok = create_frame_model(fc=30000.0, num_bays=2, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d")
    assert res_2d_ok.ok and res_2d_ok.data["project"].model.diaphragms == []

    res_2d_bad = create_frame_model(
        fc=30000.0, num_bays=2, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d", rigid_diaphragm=True
    )
    assert not res_2d_bad.ok
    assert "2D" in res_2d_bad.error.message


def test_asce7_table_12_3_1_reentrant_offset_nonparallel_and_cutout_on_plan_draft():
    def _base_draft(**extra):
        d = {
            "title": "Plan Draft Test",
            "units": "kN, m",
            "fc": 30000.0,
            "x_grids": [{"name": "A", "coordinate": 0.0}, {"name": "B", "coordinate": 5.0}, {"name": "C", "coordinate": 10.0}],
            "y_grids": [{"name": "1", "coordinate": 0.0}, {"name": "2", "coordinate": 5.0}, {"name": "3", "coordinate": 10.0}],
            "stories": [{"name": "S1", "height": 3.5}, {"name": "S2", "height": 3.5}],
        }
        d.update(extra)
        return d

    # 1. Undetermined when slab_type omitted; auto-applies when slab_type='concrete_slab'
    res_u = create_model_from_plan_draft(_base_draft())
    assert res_u.ok
    assert res_u.data["n_diaphragms"] == 0
    assert "diaphragm_construction" in res_u.data["diaphragm_assumption"]["undetermined_conditions"]

    res_p = create_model_from_plan_draft(_base_draft(slab_type="concrete_slab"))
    assert res_p.ok
    assert res_p.data["n_diaphragms"] == 2
    assert res_p.data["diaphragm_assumption"]["eligible"] is True

    # 2. Type 2 reentrant corner: 50% x 50% corner notch (> 20% both ways) fails
    cols_L = [
        {"grid_x": gx, "grid_y": gy}
        for gx in ("A", "B", "C")
        for gy in ("1", "2", "3")
        if not (gx == "C" and gy == "3")
    ]
    res_t2_fail = create_model_from_plan_draft(_base_draft(columns=cols_L, slab_type="concrete_slab"))
    assert res_t2_fail.ok
    assert res_t2_fail.data["n_diaphragms"] == 0
    assert "type_2_reentrant_corner" in res_t2_fail.data["diaphragm_assumption"]["failed_conditions"]

    # Type 2 compliant: 1.5m / 10m = 15% (<= 20%) X notch passes Type 2
    res_t2_ok = create_model_from_plan_draft(
        _base_draft(
            x_grids=[{"name": "A", "coordinate": 0.0}, {"name": "B", "coordinate": 8.5}, {"name": "C", "coordinate": 10.0}],
            columns=cols_L,
            slab_type="concrete_slab",
        )
    )
    assert res_t2_ok.ok
    assert res_t2_ok.data["n_diaphragms"] == 2

    # 3. Type 3 framed interior cutout: missing center node on 4x4 grid (inner 4 cells = 50% > 25%) fails
    x4 = [{"name": n, "coordinate": v} for n, v in (("A", 0.0), ("B", 2.0), ("C", 8.0), ("D", 10.0))]
    y4 = [{"name": n, "coordinate": v} for n, v in (("1", 0.0), ("2", 2.0), ("3", 8.0), ("4", 10.0))]
    cols_hole = [
        {"grid_x": gx, "grid_y": gy}
        for gx in ("A", "B", "C", "D")
        for gy in ("1", "2", "3", "4")
        if not (gx == "B" and gy == "2")
    ]
    res_hole = create_model_from_plan_draft(_base_draft(x_grids=x4, y_grids=y4, columns=cols_hole, slab_type="concrete_slab"))
    assert res_hole.ok
    assert res_hole.data["n_diaphragms"] == 0
    assert "type_3_diaphragm_discontinuity" in res_hole.data["diaphragm_assumption"]["failed_conditions"]

    # 4. Type 4 out-of-plane vertical offset & Type 5 nonparallel framing checked directly on StructuralModel
    m_base = res_p.data["project"].model.model_copy(deep=True)
    m_base.diaphragms = []
    # Shift one column's top/bottom on S2 only -> planted column discontinuity
    m_offset = m_base.model_copy(deep=True)
    m_offset.elements = [e for e in m_offset.elements if e.id != "COL_B_2_S1"]
    elig_t4 = check_rigid_diaphragm_eligibility(m_offset, slab_type="concrete_slab")
    assert "type_4_out_of_plane_offset" in elig_t4.failed_conditions

    # Rotate column roll_angle -> Type 5 nonparallel
    m_skew = m_base.model_copy(deep=True)
    m_skew.elements[0].roll_angle = 25.0
    elig_t5 = check_rigid_diaphragm_eligibility(m_skew, slab_type="concrete_slab")
    assert "type_5_nonparallel_system" in elig_t5.failed_conditions


def test_create_project_inspect_validate_and_runner_dispatch_with_diaphragms():
    model_dict = {
        "dimension": "3D",
        "vertical_axis": "z",
        "nodes": [
            {"id": "1", "x": 0.0, "y": 0.0, "z": 0.0},
            {"id": "2", "x": 5.0, "y": 0.0, "z": 0.0},
            {"id": "3", "x": 5.0, "y": 4.0, "z": 0.0},
            {"id": "4", "x": 0.0, "y": 4.0, "z": 0.0},
            {"id": "5", "x": 0.0, "y": 0.0, "z": 3.5},
            {"id": "6", "x": 5.0, "y": 0.0, "z": 3.5},
            {"id": "7", "x": 5.0, "y": 4.0, "z": 3.5},
            {"id": "8", "x": 0.0, "y": 4.0, "z": 3.5},
        ],
        "materials": [{"id": "C30", "type": "concrete", "fc": 30000.0}],
        "sections": [
            {"id": "COL", "type": "rectangular", "b": 0.4, "h": 0.4, "material_id": "C30"},
            {"id": "BM", "type": "rectangular", "b": 0.3, "h": 0.5, "material_id": "C30"},
        ],
        "elements": [
            {"id": "C1", "start_node": "1", "end_node": "5", "section_id": "COL"},
            {"id": "C2", "start_node": "2", "end_node": "6", "section_id": "COL"},
            {"id": "C3", "start_node": "3", "end_node": "7", "section_id": "COL"},
            {"id": "C4", "start_node": "4", "end_node": "8", "section_id": "COL"},
            {"id": "B1", "start_node": "5", "end_node": "6", "section_id": "BM"},
            {"id": "B2", "start_node": "6", "end_node": "7", "section_id": "BM"},
            {"id": "B3", "start_node": "7", "end_node": "8", "section_id": "BM"},
            {"id": "B4", "start_node": "8", "end_node": "5", "section_id": "BM"},
        ],
        "supports": [{"node_id": nid, "fixity": "fixed_3d"} for nid in ("1", "2", "3", "4")],
        "diaphragms": [{"id": "D1", "name": "Roof", "node_ids": ["5", "6", "7", "8"], "axis": "z", "rigidity": "rigid"}],
    }
    res = create_project(title="DiaphProj", model=model_dict)
    assert res.ok, res.error
    assert res.data["n_diaphragms"] == 1
    proj = res.data["project"]

    insp = inspect_project(proj)
    assert insp.ok and insp.data["n_diaphragms"] == 1
    assert insp.data["diaphragms"][0]["id"] == "D1"

    val = validate_model(proj)
    assert val.ok and val.data["n_diaphragms"] == 1

    # Refuses semi-rigid diaphragm cleanly
    bad_dict = dict(model_dict)
    bad_dict["diaphragms"] = [{"id": "D1", "node_ids": ["5", "6", "7", "8"], "axis": "z", "rigidity": "semi_rigid"}]
    res_bad = create_project(title="SemiRigid", model=bad_dict)
    assert not res_bad.ok and "rigid" in res_bad.error.message.lower()

    # Schema parameters and scalar normalization roundtrip cleanly
    schema_names = {s["function"]["name"]: s["function"]["parameters"] for s in get_tool_schemas()}
    assert {"rigid_diaphragm", "slab_type", "diaphragm_opening_ratio"} <= set(
        schema_names["create_frame_model"]["properties"]
    )
    assert {"rigid_diaphragm", "slab_type", "diaphragm_opening_ratio"} <= set(
        schema_names["create_model_from_plan_draft"]["properties"]
    )
    assert "diaphragms" in schema_names["create_project"]["properties"]["model"]["properties"]
    norm, prob = normalize_tool_arguments(
        "create_frame_model",
        {"fc": "30000", "rigid_diaphragm": "false", "diaphragm_opening_ratio": "0.1"},
    )
    assert prob is None and norm == {"fc": 30000.0, "rigid_diaphragm": False, "diaphragm_opening_ratio": 0.1}


# ── All agent analysis & CSI verification tools on a 3D rigid-diaphragm model ───────────────────────────────────


def _build_3d_diaphragm_project(*, asymmetric_mass: bool = True):
    res = create_frame_model(
        fc=30000.0,
        bays_x=2,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=4.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
    )
    assert res.ok, res.error
    proj = res.data["project"]
    if asymmetric_mass:
        # Give corner y=4.0 nodes extra lumped mass so COM != centroid and torsion couples with sway
        for n in proj.model.nodes:
            if n.z > 0.1 and abs(n.y - 4.0) < 1e-6:
                n.added_mass = NodalMass(ux=2500.0, uy=2500.0, uz=2500.0)
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="both").ok
    assert generate_load_combinations(proj).ok
    return proj


def test_all_agent_analysis_tools_with_rigid_diaphragms(monkeypatch):
    proj = _build_3d_diaphragm_project(asymmetric_mass=True)

    # 1. Static analysis (gross and cracked + 2nd-order) + inspect_analysis_results
    st_gross = run_analysis(proj, analysis_type="static", pattern_id="EQ_X")
    assert st_gross.ok, st_gross.error
    assert st_gross.data["solver_used"] == "fem3d"
    assert st_gross.data["reactions"]["base_shear_x"] > 0.0
    eqx_res = proj.analysis_results["EQ_X"]
    _assert_floor_rigid_kinematics(proj.model, {nr.node_id: nr.displacement for nr in eqx_res.node_results.values()})

    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    st_pdelta = run_analysis(proj, analysis_type="static")
    assert st_pdelta.ok, st_pdelta.error
    proj.design_preferences.second_order_method = "aci_moment_magnification"
    assert st_pdelta.data.get("frame_checks", {}).get("n_checks", 0) > 0
    insp_st = inspect_analysis_results(proj, "ENV_STRENGTH")
    assert insp_st.ok

    # 2. Modal analysis (uses structure.influence_vector & expand_displacements)
    mod_res = run_analysis(
        proj, mass_source="MS_ASCE7", analysis_case_id="MODAL", analysis_type="modal", num_modes=6
    )
    assert mod_res.ok, mod_res.error
    assert mod_res.data["n_modes"] == 6
    assert mod_res.data["cumulative_mass_participation_x"][-1] > 0.90
    assert mod_res.data["cumulative_mass_participation_y"][-1] > 0.90
    for mode in proj.analysis_results["MODAL"].modal_result.modes:
        _assert_floor_rigid_kinematics(proj.model, mode.displacements)

    # 3. Response spectrum analysis + _rsa_support_reactions + _rsa_story_response + _rsa_drift_checks
    rsa_res = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA",
        direction="both",
    )
    assert rsa_res.ok, rsa_res.error
    vb = rsa_res.data["base_shear_by_direction"]
    assert vb["x"] > 0.0 and vb["y"] > 0.0
    assert rsa_res.data.get("frame_checks", {}).get("n_checks", 0) > 0

    # Independent check: _rsa_story_response Story 1 shear equals structure combined_base_shear
    from fem3d.adapters import model_from_core as fem3d_model_from_core
    from structdyn import MDF
    from struct_load import SeismicParameters
    from struct_agent.tools.dynamics import _rsa_story_response

    st_chk = fem3d_model_from_core(
        proj,
        mass_source="MS_ASCE7",
    )
    st_chk.number_dofs()
    st_chk.apply_boundary_conditions()
    MDF.from_fem(st_chk, zeta=0.05, lumped=True)
    sp = SeismicParameters(sds=0.8, sd1=0.45, s1=0.4, site_class="D", risk_category="II", system_type="rc_smf", r_factor=8.0)
    for d_dir in ("x", "y"):
        sub = st_chk.response_spectrum_analysis(params=sp, direction=d_dir, combination="cqc")
        story_resp = _rsa_story_response(proj, st_chk, sub, "cqc", d_dir)
        # frame_stories uses 0-based index: story_resp[0][2] is Story 1 combined shear == combined_base_shear
        assert story_resp[0][2] == pytest.approx(float(sub["combined_base_shear"][0]), rel=1e-8)

    # 4. Time-history analysis (uses structure.expand_displacements & influence_vector)
    th_res = run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="TH_X",
        ground_motion="elcentro",
        direction="x",
    )
    assert th_res.ok, th_res.error
    assert th_res.data["peak_base_shear"] > 0.0
    assert th_res.data["peak_lateral_displacement"] > 0.0
    th_obj = proj.analysis_results["TH_X"].time_history_result
    mid_step = th_obj.time_steps[len(th_obj.time_steps) // 2]
    _assert_floor_rigid_kinematics(proj.model, mid_step.displacements)

    # 5. Mocked verify_with_csi preserves diaphragms & cracked modifiers across deep-copy dispatch
    import struct_link.compare as cmp_mod
    from struct_core import MassSource, ModalAnalysis
    from struct_link.compare import CaseComparison, ComparisonReport, QuantityComparison

    # CSI couples element and added mass. Select an added-only source for the refusal check.
    blocked = proj.model_copy(deep=True)
    blocked.model.mass_sources.append(
        MassSource(id="ADDED", include_element_mass=False, include_added_mass=True)
    )
    blocked.model.analysis_cases = [ModalAnalysis(id="MODAL", num_modes=6, mass_source_id="ADDED")]
    blocked_res = verify_with_csi(blocked, program="sap2000", include_modal=True)
    assert not blocked_res.ok
    assert blocked_res.error.error_type == "unsupported_model"

    proj_csi = _build_3d_diaphragm_project(asymmetric_mass=True)
    proj_csi.model.mass_sources.append(MassSource(
        id="MS_CSI", include_element_mass=True, include_added_mass=True
    ))
    assert apply_aci_stiffness_modifiers(proj_csi, mode="aci_cracked").ok
    assert run_analysis(
        proj_csi,
        analysis_type="static",
        pattern_id="EQ_X",
    ).ok
    assert run_analysis(
        proj_csi, mass_source="MS_CSI",
        analysis_case_id="MODAL",
        analysis_type="modal",
        num_modes=6,
    ).ok

    for prog_name, avail_attr, verif_attr in (
        ("sap2000", "sap2000_availability", "verify_project_with_sap2000"),
        ("etabs", "etabs_availability", "verify_project_with_etabs"),
    ):
        captured: Dict[str, Any] = {}

        def _fake_avail(program_path=None):
            return True, f"{prog_name} mock"

        def _fake_verify(project, **kwargs):
            captured["n_diaphragms"] = len(project.model.diaphragms)
            captured["stiffness_basis"] = kwargs.get("stiffness_basis")
            captured["modal_cases"] = [
                ac.id for ac in project.model.analysis_cases if getattr(ac, "type", "") == "modal"
            ]
            return ComparisonReport(
                program=prog_name.upper(),
                program_version="mock",
                stiffness_basis=str(kwargs.get("stiffness_basis", "gross")),
                result_source=str(kwargs.get("result_source", "stored")),
                cases=[
                    CaseComparison(
                        case_id="EQ_X",
                        case_type="static",
                        quantities=[
                            QuantityComparison(
                                case_id="EQ_X",
                                group="translation",
                                status="agree",
                                max_abs_diff=1e-12,
                                scale=1e-3,
                                rel_diff=1e-9,
                                rtol=1e-6,
                                atol=1e-12,
                                count=8,
                            )
                        ],
                    )
                ],
            )

        monkeypatch.setattr(cmp_mod, avail_attr, _fake_avail)
        monkeypatch.setattr(cmp_mod, verif_attr, _fake_verify)
        vres = verify_with_csi(proj_csi, program=prog_name, include_modal=True)
        assert vres.ok, vres.error
        assert captured["n_diaphragms"] == 2
        assert captured["stiffness_basis"] == "cracked"
        assert "MODAL" in captured["modal_cases"]


@pytest.mark.live
def test_verify_with_csi_live_sap2000_with_rigid_diaphragms():
    from struct_link.backends.csi.com import program_pids
    from struct_link.compare import sap2000_availability

    ok, reason = sap2000_availability()
    if not ok:
        pytest.skip(f"SAP2000 not available: {reason}")

    pre = program_pids("SAP2000.exe")
    res = create_frame_model(
        fc=30000.0,
        bays_x=1,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=4.0,
        num_stories=1,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
    )
    assert res.ok
    proj = res.data["project"]
    assert len(proj.model.diaphragms) == 1
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=0.8, sd1=0.45, s1=0.4, system_type="rc_smf", redundancy_factor=1.0).ok
    assert apply_seismic_loads(proj, mass_source_id="MS_ASCE7", direction="x").ok
    assert generate_load_combinations(proj).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    assert run_analysis(proj, analysis_type="static").ok
    assert run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="MODAL", analysis_type="modal", num_modes=3).ok

    vres = verify_with_csi(proj, program="sap2000", include_modal=True)
    assert program_pids("SAP2000.exe") - pre == set()
    assert vres.ok, vres.error
    assert vres.data["overall_status"] == "agree", vres.data.get("summary_table", "")
    assert vres.data["all_agreed"] is True
    assert "MODAL" in vres.data["cases_compared"]


def test_system_prompt_requires_asking_or_reporting_unknown_slab_type():
    from struct_agent.llm.prompts import DEFAULT_SYSTEM_PROMPT, build_system_prompt

    for prompt in (
        DEFAULT_SYSTEM_PROMPT,
        build_system_prompt(),
        build_system_prompt(allow_resizing=False),
    ):
        assert "slab_type" in prompt
        assert "ASCE 7-22 §12.3.1.2" in prompt
        assert "rigid_diaphragm=False" in prompt
        low = prompt.lower()
        assert "undetermined" in low
        assert "ask the" in low or "ask the user" in low

    # Without slab_type, auto mode reports undetermined and does not apply rigid diaphragms;
    # with slab_type="concrete_slab", eligible 3D frames receive rigid Z-diaphragms.
    res_no_slab = create_frame_model(
        fc=30000.0,
        bays_x=1,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=4.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
    )
    assert res_no_slab.ok
    da_no_slab = res_no_slab.data["diaphragm_assumption"]
    assert da_no_slab["applied"] is False
    assert "diaphragm_construction" in da_no_slab["undetermined_conditions"]
    assert "undetermined" in da_no_slab["summary"].lower()
    assert res_no_slab.data["project"].model.diaphragms == []

    res_slab = create_frame_model(
        fc=30000.0,
        bays_x=1,
        bays_y=1,
        bay_width_x=5.0,
        bay_width_y=4.0,
        num_stories=2,
        story_height=3.5,
        dimension="3d",
        slab_type="concrete_slab",
    )
    assert res_slab.ok
    da_slab = res_slab.data["diaphragm_assumption"]
    assert da_slab["applied"] is True
    assert len(res_slab.data["project"].model.diaphragms) == 2


def test_torsion_mode_default_is_auto():
    from struct_agent import defaults

    assert defaults.TORSION_MODE.name == "torsion_mode"
    assert defaults.TORSION_MODE.value == "auto"
