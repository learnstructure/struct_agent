"""
End-to-End Ecosystem Integration Pipeline Demonstration.

This example demonstrates the complete data flow across the Structural Engineering Ecosystem:

1. struct_core : Define StructuralModel & Project (nodes, elements, materials, sections, loads)
2. fem2d       : Convert to fem2d.Structure, solve, and convert output back to struct_core.AnalysisResult
3. aci318      : Consume AnalysisResult, run ACI 318 design & detailing, producing DesignResult & DetailingResult
4. struct_draw : Consume DetailingResult & DesignResult, render DXF drawings for members
5. struct_core : Save & reload complete Project container with full schema validation
"""

import os
import sys

from struct_core import (
    AnalysisResult,
    BeamElement,
    DistributedLoad,
    ConcreteMaterial,
    RebarMaterial,
    LoadPattern,
    Node,
    PointLoad,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
    load_json,
    save_json,
    validate_structural_model,
)

# 1. fem2d adapter
from fem2d.adapters import model_from_core, result_to_core

# 2. aci318 adapter
from aci318.adapters import design_from_core

# 3. struct_draw adapter
from struct_draw.adapters import draw_from_core


def run_pipeline():
    print("=" * 70)
    print("      STRUCTURAL ENGINEERING ECOSYSTEM END-TO-END PIPELINE       ")
    print("=" * 70)

    # -------------------------------------------------------------------------
    # STEP 1: Build StructuralModel in struct_core
    # -------------------------------------------------------------------------
    print("\n[1/5] Building StructuralModel (RC Portal Frame)...")

    # Nodes: 1 (0,0), 2 (0, 3.6m), 3 (6.0m, 3.6m), 4 (6.0m, 0.0)
    nodes = [
        Node(id=1, x=0.0, y=0.0),
        Node(id=2, x=0.0, y=3.6),
        Node(id=3, x=6.0, y=3.6),
        Node(id=4, x=6.0, y=0.0),
    ]

    # Materials
    mat_conc = ConcreteMaterial(id="Concrete_4ksi", fc=27580.0, E=24800000.0, rho=2400.0)  # kPa (4 ksi)
    mat_rebar = RebarMaterial(id="Grade60", fy=413700.0, E=199950000.0)  # kPa (60 ksi)

    # Sections (Beam: 0.3m x 0.5m [12x20 in], Column: 0.4m x 0.4m [16x16 in]) own their concrete, bars and cover
    rc = dict(material_id="Concrete_4ksi", rebar_material_id="Grade60", transverse_rebar_material_id="Grade60",
              cover=0.0381)  # 1.5 in clear cover
    sec_beam = RectangularSection(id="Beam_12x20", b=0.30, h=0.50, **rc)
    sec_col = RectangularSection(id="Col_16x16", b=0.40, h=0.40, **rc)

    # Elements: 1 (Left Col), 2 (Beam), 3 (Right Col)
    elements = [
        BeamElement(id=1, start_node=1, end_node=2, section_id="Col_16x16"),
        BeamElement(id=2, start_node=2, end_node=3, section_id="Beam_12x20"),
        BeamElement(id=3, start_node=4, end_node=3, section_id="Col_16x16"),
    ]

    # Supports: Fixed at bases (nodes 1 and 4)
    supports = [Support.fixed(node_id=1), Support.fixed(node_id=4)]

    # Loads: Gravity load on beam (wy = -25 kN/m)
    loads = LoadPattern(
        id="Gravity", load_type="dead",
        element_loads=[DistributedLoad(element_id=2, wy=-25.0)],
    )


    model = StructuralModel(
        nodes=nodes,
        materials=[mat_conc, mat_rebar],
        sections=[sec_beam, sec_col],
        elements=elements,
        supports=supports,
        load_patterns=[loads],

    )

    validate_structural_model(model)

    project = Project(model=model, units="kN, m")  # stresses in kPa, lengths in m
    project.metadata.title = "RC Portal Frame Ecosystem Demonstration"
    project.metadata.author = "Structural Engineering AI Agent"

    print("      Model validated successfully with 4 nodes, 3 elements.")

    # -------------------------------------------------------------------------
    # STEP 2: Solve with fem2d
    # -------------------------------------------------------------------------
    print("\n[2/5] Running Finite Element Analysis via fem2d...")

    # Convert struct_core model -> fem2d.Structure
    structure = model_from_core(project, pattern_id="Gravity")

    # Execute matrix analysis (mutates structure in-place; returns None)
    structure.solve()

    # Convert fem2d output -> struct_core.AnalysisResult
    analysis_result = result_to_core(structure, analysis_case_id="Gravity")

    project.analysis_results["Gravity"] = analysis_result
    print(f"      Analysis complete. AnalysisResult attached for case 'Gravity'.")

    # -------------------------------------------------------------------------
    # STEP 3: Perform RC Design & Detailing via aci318
    # -------------------------------------------------------------------------
    print("\n[3/5] Performing ACI 318 RC Design & Detailing via aci318...")

    # Strength design for the factored gravity load (1.4D, ASCE 7-22 §2.3.1); the isolated footings are sized for the
    # allowable soil bearing pressure under the service load D (ACI 318-25 R13.2.6.1)
    from struct_core.analysis_result import superpose_results

    factored = superpose_results({"Gravity": analysis_result}, {"Gravity": 1.4}, output_case_id="1.4D", vertical_axis="y")
    design_res, detail_res = design_from_core(
        project,
        analysis_result=factored,
        design_code="ACI 318-19",
        allowable_bearing_pressure=150.0,      # kPa
        footing_cover=0.075,                   # m (3 in, cast against earth)
        service_analysis_results=[analysis_result],
        beam_support_moment="joint_center", bar_coating="uncoated",
    )

    project.design_results["ACI318_19"] = design_res
    project.detailing_results["ACI318_19"] = detail_res

    print(f"      Design Status     : {'PASSED' if design_res.passed else 'FAILED'}")
    print(f"      Governing DCR     : {design_res.governing_dcr:.3f}")
    aggregate = detail_res.aggregate_schedule
    total_weight = aggregate.total_weight if aggregate is not None else 0.0
    print(f"      Total Rebar Weight: {total_weight:.1f} lbs")

    for elem_id, elem_des in design_res.element_results.items():
        print(f"      - Element {elem_id} ({elem_des.member_type}): DCR = {elem_des.governing_dcr:.3f}")

    print(f"\n      PROJECT BAR BENDING SCHEDULE (BBS) [Derived dynamically from ACI 318 design]:")
    print(f"      {'Mark':<8} {'Bar':<6} {'Qty':<6} {'Cut L (in)':<12} {'Tot L (ft)':<12} {'Weight (lbs)':<14} {'Shape':<12} {'Location'}")
    print(f"      {'-'*8} {'-'*6} {'-'*6} {'-'*12} {'-'*12} {'-'*14} {'-'*12} {'-'*24}")
    if aggregate and aggregate.items:
        for it in aggregate.items:
            tot_l_ft = it.total_length / 12.0
            print(f"      {it.mark:<8} #{it.bar_size:<5} {it.quantity:<6} {it.cut_length:<12.1f} {tot_l_ft:<12.1f} {it.weight:<14.1f} {it.shape_code:<12} {it.location or ''}")
        print(f"      {'-'*8} {'-'*6} {'-'*6} {'-'*12} {'-'*12} {'-'*14} {'-'*12} {'-'*24}")
        print(f"      TOTAL REBAR WEIGHT: {aggregate.total_weight:.1f} lbs ({aggregate.total_weight / 2000.0:.3f} US tons)")
    else:
        print("      No schedule items generated.")

    # -------------------------------------------------------------------------
    # STEP 4: Render DXF Drawings via struct_draw
    # -------------------------------------------------------------------------
    print("\n[4/5] Rendering Structural Drawings via struct_draw...")

    draw_output = draw_from_core(detail_res, design_result=design_res, model_or_project=project)
    dxf_doc = draw_output["drawing"]

    output_dxf_path = os.path.join(os.path.dirname(__file__), "portal_frame_detailing.dxf")
    dxf_doc.saveas(output_dxf_path)

    print(f"      DXF Drawing saved to: {output_dxf_path}")
    print(f"      Elements rendered : {draw_output['elements_drawn']}")

    # -------------------------------------------------------------------------
    # STEP 5: Serialize & Persist Project Container
    # -------------------------------------------------------------------------
    print("\n[5/5] Serializing and Reloading Project Container...")

    output_json_path = os.path.join(os.path.dirname(__file__), "portal_frame_project.json")
    save_json(project, output_json_path, indent=2)

    reloaded_project = load_json(Project, output_json_path)

    print(f"      Project JSON saved to: {output_json_path}")
    print(f"      Reloaded Project Title: {reloaded_project.metadata.title}")
    assert reloaded_project.design_results is not None
    assert reloaded_project.detailing_results is not None
    reloaded_det = reloaded_project.detailing_results["ACI318_19"]
    assert reloaded_det.aggregate_schedule is not None
    assert len(reloaded_det.aggregate_schedule.items) > 0
    assert reloaded_det.aggregate_schedule.total_weight > 0.0

    print("\n" + "=" * 70)
    print("    PIPELINE EXECUTION COMPLETED SUCCESSFULLY WITH ALL CHECKS PASSED! ")
    print("=" * 70)


if __name__ == "__main__":
    run_pipeline()
