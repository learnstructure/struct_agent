"""
Verify that struct_agent's analysis (including ACI 318 §6.6.4 second-order moment
magnification) and ACI 318 member design give the same results when 2D columns have
roll_angle = 180 degrees.
"""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    DistributedLoad,
    LoadCase,
    LoadCaseFactor,
    LoadCombination,
    Node,
    PointLoad,
    Project,
    RebarMaterial,
    RectangularSection,
    StructuralModel,
    Support,
)
from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.design import run_design


def _portal_project(col_roll: float) -> Project:
    model = StructuralModel(
        dimension="2D",
        vertical_axis="Y",
        nodes=[
            Node(id="1", x=0.0, y=0.0),
            Node(id="2", x=0.0, y=4.0),
            Node(id="3", x=6.0, y=4.0),
            Node(id="4", x=6.0, y=0.0),
        ],
        materials=[
            ConcreteMaterial(id="C30", E=25.7e6, nu=0.2, fc=30.0e3, unit_weight=24.0),
            RebarMaterial(id="R420", E=200.0e6, fy=420.0e3, fu=550.0e3),
        ],
        sections=[
            RectangularSection(
                id="COL", material_id="C30", b=0.45, h=0.45,
                rebar_material_id="R420", transverse_rebar_material_id="R420", cover=0.04,
            ),
            RectangularSection(
                id="BM", material_id="C30", b=0.35, h=0.55,
                rebar_material_id="R420", transverse_rebar_material_id="R420", cover=0.04,
            ),
        ],
        elements=[
            BeamElement(id="C1", start_node="1", end_node="2", section_id="COL", roll_angle=col_roll),
            BeamElement(id="B1", start_node="2", end_node="3", section_id="BM"),
            BeamElement(id="C2", start_node="4", end_node="3", section_id="COL", roll_angle=col_roll),
        ],
        supports=[Support.fixed("1"), Support.fixed("4")],
        load_cases=[
            LoadCase(id="DEAD", load_type="dead", self_weight_multiplier=1.0,
                     element_loads=[DistributedLoad(element_id="B1", wy=-18.0)]),
            LoadCase(id="LIVE", load_type="live",
                     element_loads=[DistributedLoad(element_id="B1", wy=-10.0)]),
            LoadCase(id="WIND", load_type="wind", direction="x",
                     point_loads=[PointLoad(node_id="2", fx=25.0)]),
        ],
        load_combinations=[
            LoadCombination(id="1.2D+1.6L", factors=[
                LoadCaseFactor(load_case_id="DEAD", factor=1.2),
                LoadCaseFactor(load_case_id="LIVE", factor=1.6),
            ]),
            LoadCombination(id="1.2D+1.0W+0.5L", factors=[
                LoadCaseFactor(load_case_id="DEAD", factor=1.2),
                LoadCaseFactor(load_case_id="WIND", factor=1.0),
                LoadCaseFactor(load_case_id="LIVE", factor=0.5),
            ]),
        ],
    )
    return Project(model=model, units="kN, m")


def test_agent_second_order_analysis_and_design_invariant_for_180_degree_columns():
    from struct_agent import evaluate_combination

    p0 = _portal_project(0.0)
    p180 = _portal_project(180.0)

    assert apply_aci_stiffness_modifiers(p0, mode="aci_cracked").ok
    a0 = run_analysis(p0, analysis_case_id="ENV")
    assert apply_aci_stiffness_modifiers(p180, mode="aci_cracked").ok
    a180 = run_analysis(p180, analysis_case_id="ENV")
    assert a0.ok and a180.ok
    p0.second_order_method = "aci_moment_magnification"
    p180.second_order_method = "aci_moment_magnification"

    # Magnified combination moments on columns are negated, with identical stability checks
    c0_def = next(c for c in p0.model.load_combinations if c.id == "1.2D+1.0W+0.5L")
    c180_def = next(c for c in p180.model.load_combinations if c.id == "1.2D+1.0W+0.5L")
    res0, n0 = evaluate_combination(p0, c0_def)
    res180, n180 = evaluate_combination(p180, c180_def)
    assert not n0 and not n180
    for cid in ("C1", "C2"):
        for sf0, sf180 in zip(res0.element_results[cid].forces, res180.element_results[cid].forces):
            assert sf180.P == pytest.approx(sf0.P, abs=1e-9)
            assert sf180.V2 == pytest.approx(-sf0.V2, abs=1e-9)
            assert sf180.M3 == pytest.approx(-sf0.M3, abs=1e-9)

    assert len(res0.code_checks) == len(res180.code_checks)
    assert len(res0.code_checks) > 0
    for c0, c180 in zip(res0.code_checks, res180.code_checks):
        assert c180.clause == c0.clause
        assert c180.dcr == pytest.approx(c0.dcr, rel=1e-9)

    d0 = run_design(p0, design_case_id="DES")
    d180 = run_design(p180, design_case_id="DES")
    assert d0.ok and d180.ok
    dr0 = p0.design_results["DES"]
    dr180 = p180.design_results["DES"]
    assert dr180.passed == dr0.passed
    for eid in ("C1", "B1", "C2"):
        r0 = dr0.element_results[eid]
        r180 = dr180.element_results[eid]
        assert r180.governing_dcr == pytest.approx(r0.governing_dcr, rel=1e-9)
        assert r180.flexure.required_steel_area == pytest.approx(r0.flexure.required_steel_area, rel=1e-9)
