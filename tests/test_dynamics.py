"""
Tests for structdyn dynamic analysis integration in struct_agent.

Covers:
- 2D & 3D modal analysis via structdyn MDF (run_analysis with analysis_type="modal")
- 2D & 3D earthquake time-history analysis (run_time_history with El Centro)
- Dynamic force enveloping across all time steps for downstream ACI 318 design
- Direct run_design execution against dynamic earthquake envelopes
- inspect_dynamic_results reporting
- AgentRunner tool dispatch for dynamics
"""

import numpy as np
import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    RebarMaterial,
    NodalMass,
    Node,
    PointLoad,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
)
from struct_agent.llm.runner import AgentRunner
from struct_agent.tools.analysis import inspect_analysis_results, run_analysis
from struct_agent.tools.design import inspect_design_results, run_design
from struct_agent.tools.dynamics import (
    inspect_dynamic_results,
    run_response_spectrum,
    run_time_history,
)
from struct_agent.tools.model import create_project
from rsa_helpers import asce7_function, run_design_rsa, user_function


def elf_parameters(project):
    """D27 S3a: the seismic parameters of the ELF patterns of each direction, filled from the project criteria by
    the one struct_core mapping (struct_core.seismic_parameters_from_criteria)."""
    from struct_core import SeismicDesignParameters, seismic_parameters_from_criteria

    crit = project.seismic_criteria
    return {d: SeismicDesignParameters(**seismic_parameters_from_criteria(crit, d))
            for d, system in crit.systems.items() if system.has_system}



def _build_2d_frame_project():
    """Build a 2-story 1-bay 2D frame with lumped story mass."""
    # Nodes: Bay width = 5m, Story height = 3m
    nodes = [
        Node(id="N1", x=0.0, y=0.0),
        Node(id="N2", x=5.0, y=0.0),
        Node(id="N3", x=0.0, y=3.0, added_mass=NodalMass(ux=5000.0, uy=5000.0)),
        Node(id="N4", x=5.0, y=3.0, added_mass=NodalMass(ux=5000.0, uy=5000.0)),
        Node(id="N5", x=0.0, y=6.0, added_mass=NodalMass(ux=4000.0, uy=4000.0)),
        Node(id="N6", x=5.0, y=6.0, added_mass=NodalMass(ux=4000.0, uy=4000.0)),
    ]

    supports = [
        Support(node_id="N1", ux=True, uy=True, rz=True),
        Support(node_id="N2", ux=True, uy=True, rz=True),
    ]

    materials = [
        ConcreteMaterial(id="CONC", fc=27580.0, E=2.5e7, nu=0.2, rho=2400.0),
        RebarMaterial(id="GR60", fy=413685.0, E=2.0e8),
    ]

    sections = [
        RectangularSection(id="COL", material_id="CONC", rebar_material_id="GR60", transverse_rebar_material_id="GR60", cover=0.0381, b=0.4, h=0.4),
        RectangularSection(id="BEAM", material_id="CONC", rebar_material_id="GR60", transverse_rebar_material_id="GR60", cover=0.0381, b=0.3, h=0.5),
    ]

    elements = [
        # Columns Story 1
        BeamElement(id="C1", start_node="N1", end_node="N3", section_id="COL"),
        BeamElement(id="C2", start_node="N2", end_node="N4", section_id="COL"),
        # Beams Story 1
        BeamElement(id="B1", start_node="N3", end_node="N4", section_id="BEAM"),
        # Columns Story 2
        BeamElement(id="C3", start_node="N3", end_node="N5", section_id="COL"),
        BeamElement(id="C4", start_node="N4", end_node="N6", section_id="COL"),
        # Beams Story 2
        BeamElement(id="B2", start_node="N5", end_node="N6", section_id="BEAM"),
    ]

    model = StructuralModel(
        nodes=nodes,
        elements=elements,
        materials=materials,
        sections=sections,
        supports=supports,
    )
    return _with_mass_source(create_project(model, title="2D Dynamic Test Frame").data["project"])


def _build_3d_frame_project():
    """Build a 1-story 1-bay 3D space frame with lumped floor mass."""
    nodes = [
        Node(id="N1", x=0.0, y=0.0, z=0.0),
        Node(id="N2", x=5.0, y=0.0, z=0.0),
        Node(id="N3", x=0.0, y=4.0, z=0.0),
        Node(id="N4", x=5.0, y=4.0, z=0.0),
        Node(id="N5", x=0.0, y=0.0, z=3.0, added_mass=NodalMass(ux=2000.0, uy=2000.0, uz=2000.0)),
        Node(id="N6", x=5.0, y=0.0, z=3.0, added_mass=NodalMass(ux=2000.0, uy=2000.0, uz=2000.0)),
        Node(id="N7", x=0.0, y=4.0, z=3.0, added_mass=NodalMass(ux=2000.0, uy=2000.0, uz=2000.0)),
        Node(id="N8", x=5.0, y=4.0, z=3.0, added_mass=NodalMass(ux=2000.0, uy=2000.0, uz=2000.0)),
    ]

    supports = [
        Support(node_id="N1", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True),
        Support(node_id="N2", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True),
        Support(node_id="N3", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True),
        Support(node_id="N4", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True),
    ]

    materials = [
        ConcreteMaterial(id="CONC", fc=27580.0, E=2.5e7, nu=0.2, rho=2400.0),
        RebarMaterial(id="GR60", fy=413685.0, E=2.0e8),
    ]

    sections = [
        RectangularSection(id="COL", material_id="CONC", rebar_material_id="GR60", transverse_rebar_material_id="GR60", cover=0.0381, b=0.4, h=0.4),
        RectangularSection(id="BEAM", material_id="CONC", rebar_material_id="GR60", transverse_rebar_material_id="GR60", cover=0.0381, b=0.3, h=0.5),
    ]

    elements = [
        # Columns
        BeamElement(id="C1", start_node="N1", end_node="N5", section_id="COL"),
        BeamElement(id="C2", start_node="N2", end_node="N6", section_id="COL"),
        BeamElement(id="C3", start_node="N3", end_node="N7", section_id="COL"),
        BeamElement(id="C4", start_node="N4", end_node="N8", section_id="COL"),
        # Beams
        BeamElement(id="B1", start_node="N5", end_node="N6", section_id="BEAM"),
        BeamElement(id="B2", start_node="N7", end_node="N8", section_id="BEAM"),
        BeamElement(id="B3", start_node="N5", end_node="N7", section_id="BEAM"),
        BeamElement(id="B4", start_node="N6", end_node="N8", section_id="BEAM"),
    ]

    model = StructuralModel(
        nodes=nodes,
        elements=elements,
        materials=materials,
        sections=sections,
        supports=supports,
    )
    return _with_mass_source(create_project(model, title="3D Dynamic Test Frame").data["project"])


def _with_mass_source(project):
    """A hand-made model has no mass source (decision D17): define the ASCE 7-22 §12.7.2 source MS_ASCE7, as the
    engineer would, before the dynamic runs."""
    from struct_agent.tools.loads import define_mass_source

    assert define_mass_source(project, asce7_auto=True).data["generated"] is True
    return project

def test_2d_modal_analysis_structdyn():
    """Verify 2D modal analysis solves via structdyn MDF."""
    proj = _build_2d_frame_project()
    res = run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="Modal_2D", analysis_type="modal", solver="auto", num_modes=3)
    assert res.ok, f"Modal analysis failed: {res.error}"
    assert res.data["solver_used"] == "fem2d"
    assert res.data["n_modes"] == 3
    assert res.data["fundamental_period"] > 0.0

    # Inspect modal result
    inspect = inspect_analysis_results(proj, "Modal_2D")
    assert inspect.ok
    assert "modal" in inspect.data
    periods = inspect.data["modal"]["periods"]
    assert len(periods) == 3
    # Fundamental period is highest
    assert periods[0] >= periods[1] >= periods[2]
    assert all(p > 0 for p in periods)


def test_modal_analysis_reports_mass_participation():
    """A03 and B03 ask for the cumulative modal mass participation; with only the periods reported, minimax and
    nemotron invented seismic parameters to read it from a response spectrum analysis."""
    proj = _build_2d_frame_project()
    res = run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="Modal_2D", analysis_type="modal", solver="auto", num_modes=3)
    ratios, cumulative = res.data["mass_participation_x"], res.data["cumulative_mass_participation_x"]
    assert len(ratios) == 3 and "mass_participation_y" not in res.data  # 2D: Y is vertical
    assert cumulative == pytest.approx(np.cumsum(ratios), abs=1e-3) and 0.5 < cumulative[-1] <= 1.0
    assert inspect_dynamic_results(proj, "Modal_2D").data["cumulative_mass_participation_x"] == cumulative
    assert inspect_analysis_results(proj, "Modal_2D").data["modal"]["cumulative_mass_participation_x"] == cumulative
    proj3 = _build_3d_frame_project()
    res3 = run_analysis(proj3, mass_source="MS_ASCE7", analysis_case_id="Modal_3D", analysis_type="modal", solver="auto", num_modes=3)
    assert len(res3.data["cumulative_mass_participation_y"]) == 3


def test_3d_modal_analysis_structdyn():
    """Verify 3D modal analysis solves via structdyn MDF."""
    proj = _build_3d_frame_project()
    res = run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="Modal_3D", analysis_type="modal", solver="auto", num_modes=3)
    assert res.ok, f"Modal analysis failed: {res.error}"
    assert res.data["solver_used"] == "fem3d"
    assert res.data["n_modes"] == 3
    assert res.data["fundamental_period"] > 0.0


def test_2d_time_history_elcentro():
    """Verify 2D transient dynamic response under El Centro ground motion."""
    proj = _build_2d_frame_project()
    res = run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="TH_ElCentro_2D",
        ground_motion="elcentro",
        direction="x",
        damping_ratio=0.05,
        solver="auto",
        envelope_member_forces=True,
    )
    assert res.ok, f"Time-history failed: {res.error}"
    assert res.data["solver_used"] == "fem2d"
    assert res.data["n_steps"] > 1000
    assert res.data["duration"] > 20.0
    assert res.data["peak_lateral_displacement"] > 0.0
    assert res.data["max_moment_envelope"] > 0.0
    assert res.data["n_element_results"] == 6

    # Verify AnalysisResult schema attachments
    ar = proj.analysis_results["TH_ElCentro_2D"]
    assert ar.time_history_result is not None
    assert len(ar.time_history_result.time_steps) > 0
    assert ar.modal_result is not None
    assert len(ar.element_results) == 6

    # Check element forces
    c1_res = ar.element_results["C1"]
    assert c1_res.max_moment > 0.0
    assert c1_res.max_shear > 0.0
    assert c1_res.max_axial >= 0.0


def test_3d_time_history_elcentro():
    """Verify 3D space frame transient dynamic response under El Centro ground motion."""
    proj = _build_3d_frame_project()
    res = run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="TH_ElCentro_3D",
        ground_motion="elcentro",
        direction="x",
        damping_ratio=0.05,
        solver="auto",
        envelope_member_forces=True,
    )
    assert res.ok, f"3D Time-history failed: {res.error}"
    assert res.data["solver_used"] == "fem3d"
    assert res.data["peak_lateral_displacement"] > 0.0
    assert res.data["max_moment_envelope"] > 0.0
    assert res.data["n_element_results"] == 8


def test_time_history_record_file_base_shear_and_asce7_mass():
    """Record files load by path, seismic mass is ASCE 7 dead + partition weight (no live), and THA
    peak base shear agrees with RSA."""
    from structdyn import GroundMotion
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.model import create_frame_model
    from struct_load import calculate_mass_source

    record = GroundMotion._data_dir() / "imperialValley_elCentro_1940" / "RSN6_IMPVALL.I_I-ELC180-hor1.AT2"
    proj = create_frame_model(fc=27580.0, num_bays=2, bay_width=5.0, num_stories=2, story_height=3.2, dimension="2d").data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)

    th = run_time_history(proj, mass_source="MS_ASCE7", analysis_case_id="TH_file", ground_motion=str(record), direction="x")
    assert th.ok, th.error
    rsa = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_file", ground_motion=str(record), direction="x")
    assert rsa.ok, rsa.error

    run_analysis(proj, pattern_id="Dead")
    run_analysis(proj, pattern_id="Superimposed Dead")
    run_analysis(proj, pattern_id="PartitionWeight")
    w_dead = sum(r.fy for r in proj.analysis_results["Dead"].node_reactions)
    w_sdl = sum(r.fy for r in proj.analysis_results["Superimposed Dead"].node_reactions)
    w_partition = sum(r.fy for r in proj.analysis_results["PartitionWeight"].node_reactions)
    # office floors: 10 psf (0.48 kPa) minimum partition weight, ASCE 7-22 §12.7.2 item 2
    assert w_partition == pytest.approx(0.48 * 10.0 * 5.0 * 2, rel=1e-6)
    # Both runs use the active generated source MS_ASCE7 (D17): the self-weight pattern Dead is not listed, its mass is
    # the element mass; the superimposed dead and partition patterns are
    assert th.data["mass_source"] == rsa.data["mass_source"] == "MS_ASCE7"
    ms = proj.model.mass_sources[0]
    assert ms.generated_by == "asce7_mass_source"
    assert [(f.pattern_id, f.factor) for f in ms.factors] == [("Superimposed Dead", 1.0), ("PartitionWeight", 1.0)]
    ms_res = calculate_mass_source(proj.model, units=proj.units, mass_source=ms)
    assert ms_res.total_mass["x"] * ms_res.gravity_accel == pytest.approx(w_dead + w_sdl + w_partition, rel=1e-6)
    assert ms_res.total_seismic_weight["x"] == pytest.approx(
        w_dead + w_sdl + w_partition - ms_res.story_weights["x"][0.0], rel=1e-6
    )

    vb_th = th.data["peak_base_shear"]
    vb_rsa = rsa.data["combined_base_shear"]
    assert vb_th > th.data["max_shear_envelope"]
    assert vb_th == pytest.approx(vb_rsa, rel=0.2)


def test_inspect_dynamic_results():
    """Verify inspect_dynamic_results tool outputs."""
    proj = _build_2d_frame_project()
    run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="TH_Case1",
        ground_motion="elcentro",
        direction="x",
    )

    res = inspect_dynamic_results(proj, "TH_Case1")
    assert res.ok, f"Inspect failed: {res.error}"
    data = res.data
    assert data["has_time_history"] is True
    assert data["n_recorded_steps"] > 0
    assert data["duration"] > 20.0
    assert data["fundamental_period"] > 0.0
    assert data["max_displacement_x"] > 0.0
    assert "C1" in data["elements"]
    assert data["elements"]["C1"]["max_moment"] > 0.0


def test_time_history_pipeline():
    """Verify that downstream RC member design against a raw dynamic time-history result is refused (not factored combinations)."""
    proj = _build_2d_frame_project()

    # 1. Run transient time-history with envelope_member_forces=True
    th_res = run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="Earthquake_Envelope",
        ground_motion="elcentro",
        direction="x",
        envelope_member_forces=True,
    )
    assert th_res.ok

    # 2. Directly running ACI 318 design against a raw earthquake envelope is refused
    design_res = run_design(
        proj,
        design_case_id="ACI318_EQ",
    )
    assert not design_res.ok
    assert "factored load combinations" in design_res.error.message or "combinations" in design_res.error.message


def test_agent_runner_tool_dispatch():
    """Verify AgentRunner tool map contains dynamics tools and executes them."""
    from struct_agent.llm import BaseLLMProvider, LLMResponse

    class _MockProvider(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="mock")
        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="done")
        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield from ()
            return LLMResponse(content="done")

    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_2d_frame_project()
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok
    runner = AgentRunner(provider=_MockProvider())
    runner.project = proj

    # Dispatch run_time_history through runner's execution layer
    res = runner._execute_tool(
        "run_time_history",
        {"mass_source": "MS_ASCE7", "analysis_case_id": "TH_Runner_Test", "ground_motion": "elcentro", "direction": "x"},
    )
    assert res.ok
    assert "TH_Runner_Test" in runner.project.analysis_results

    # Dispatch inspect_dynamic_results
    insp = runner._execute_tool(
        "inspect_dynamic_results",
        {"analysis_case_id": "TH_Runner_Test"},
    )
    assert insp.ok
    assert insp.data["has_time_history"] is True


def test_run_response_spectrum_2d_and_design():
    """Verify run_response_spectrum on 2D frame feeds into ACI 318 run_design (gravity + E envelope)."""
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_2d_frame_project()
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, tl=8.0, system_type="rc_smf", redundancy_factor=1.0).ok

    rsa_res = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_Case_1",
        direction="x",
        modal_combination="CQC",
    )
    assert rsa_res.ok, f"RSA failed: {rsa_res.error}"
    assert "combined_base_shear" in rsa_res.data
    assert rsa_res.data["combined_base_shear"] > 0.0
    assert "cumulative_mass_participation" in rsa_res.data

    raw = run_design(proj, design_case_id="ACI318_RSA")
    assert not raw.ok and "generate_load_combinations" in raw.error.message


def test_run_response_spectrum_3d():
    """Verify run_response_spectrum on 3D frame."""
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_3d_frame_project()
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok

    rsa_res = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_3D_Case",
        direction="x",
        modal_combination="CQC",
    )
    assert rsa_res.ok, f"RSA 3D failed: {rsa_res.error}"
    assert rsa_res.data["combined_base_shear"] > 0.0
    assert "RSA_3D_Case" in proj.analysis_results


def test_runner_response_spectrum_dispatch():
    """Verify AgentRunner dispatches run_response_spectrum."""
    from struct_agent.llm import BaseLLMProvider, LLMResponse

    class _MockProvider(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="mock")
        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="done")
        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield from ()
            return LLMResponse(content="done")

    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_2d_frame_project()
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok
    runner = AgentRunner(provider=_MockProvider())
    runner.project = proj

    res = runner._execute_tool(
        "run_response_spectrum",
        {"mass_source": "MS_ASCE7", "analysis_case_id": "RSA_Runner", "spectrum_curve": [[0.0, 1.0], [2.0, 0.5]],
         "direction": "x"},
    )
    assert res.ok
    assert "RSA_Runner" in runner.project.analysis_results


def test_peer_earthquakes_integration():
    """Verify built-in PEER earthquake records (e.g. Northridge) in struct_agent tools."""
    proj = _build_2d_frame_project()

    # 1. run_time_history with Northridge record
    th_res = run_time_history(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="TH_Northridge",
        ground_motion="northridge",
        direction="x",
    )
    assert th_res.ok
    assert "TH_Northridge" in proj.analysis_results

    # 2. run_response_spectrum with Northridge record
    rsa_res = run_response_spectrum(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_Northridge",
        ground_motion="northridge",
        direction="x",
    )
    assert rsa_res.ok
    assert "RSA_Northridge" in proj.analysis_results
    assert rsa_res.data["combined_base_shear"] > 0.0


def test_run_response_spectrum_refuses_a_record_and_a_design_spectrum():
    """qwen B06 passed the Loma Prieta record with design spectrum; one analysis takes one spectrum. D27 S3a: a design
    spectrum is a stored case's function, and a stored case takes no record."""
    from struct_agent import define_response_spectrum_analysis
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_2d_frame_project()
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, system_type="rc_smf", redundancy_factor=1.0).ok
    assert define_response_spectrum_analysis(proj, "RSA_Both", "x", asce7_function(proj)).ok
    res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_Both", ground_motion="northridge")
    assert not res.ok
    assert res.error.error_type == "invalid_input" and "ad hoc argument ground_motion" in res.error.message
    assert "RSA_Both" not in proj.analysis_results
    user_empty = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_Empty", direction="x")
    assert not user_empty.ok and user_empty.error.error_type == "missing_input"
    none = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_None", direction="x")
    assert not none.ok and none.error.error_type == "missing_input"


def test_run_response_spectrum_asce7_params():
    """Verify run_response_spectrum reads site/system from Project.seismic_criteria and rejects removed params."""
    from struct_agent.tools.seismic_criteria import set_seismic_criteria
    proj = _build_3d_frame_project()
    assert set_seismic_criteria(
        proj, sds=1.00, sd1=0.40, tl=8.0, site_class="D", risk_category="II",
        system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    rsa_res = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_ASCE_Params",
        direction="x",
        modal_combination="CQC",
    )
    assert rsa_res.ok, f"RSA with criteria failed: {rsa_res.error}"
    assert rsa_res.data["combined_base_shear"] > 0.0
    with pytest.raises(TypeError):
        run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_BAD_ARG", params={})


def test_run_response_spectrum_multi_dir_and_r_factor():
    """Verify multi-directional RSA (direction='both') and R factor scaling from criteria."""
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_3d_frame_project()
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, r_factor=5.0, system_type="rc_imf", redundancy_factor=1.0,
    ).ok
    rsa_res = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_MultiDir",
        direction="both",
        modal_combination="CQC",
    )
    assert rsa_res.ok, f"Multi-directional RSA failed: {rsa_res.error}"
    assert {"RSA_MultiDir_X", "RSA_MultiDir_Y"} <= set(proj.analysis_results)
    assert rsa_res.data["combined_base_shear"] > 0.0


def test_response_spectrum_design_envelope_combines_gravity():
    """RSA design demand is evaluated from gravity case results and the sign-less spectral response."""
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.model import create_frame_model
    from struct_agent.tools.seismic_criteria import set_seismic_criteria
    from struct_agent import evaluate_combination

    proj = create_frame_model(fc=27580.0, num_bays=2, bay_width=5.0, num_stories=2, story_height=3.2, dimension="2d").data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0).ok
    from rsa_fixture import visible_rsa
    visible_rsa(proj, "RSA")
    assert run_analysis(proj).ok
    res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA")
    assert res.ok, res.error

    assert "RSA_design" not in proj.analysis_results
    assert "RSA_Dead" not in proj.analysis_results
    eid = next(iter(proj.analysis_results["RSA"].element_results))
    e_only = proj.analysis_results["RSA"].element_results[eid]
    dead = proj.analysis_results["Dead"].element_results[eid]
    env_combo = next(c for c in proj.model.load_combinations if c.id == "ENV_STRENGTH")
    env_res, needs = evaluate_combination(proj, env_combo)
    assert not needs, needs
    design = env_res.element_results[eid]
    assert abs(design.max_moment) >= abs(e_only.max_moment)
    assert abs(design.max_moment) >= 1.4 * max(abs(s.M3) for s in dead.forces) - 1e-9

    des = run_design(proj, design_case_id="aci")
    assert des.ok, des.error
    assert des.data["governing_member_type"] in ("beam", "column", "frame")
    assert des.data["governing_limit_state"]
    assert des.data["governing_dcr"] >= max(des.data["dcr_flexure"], des.data["dcr_shear"])
    assert des.data["foundation_governing_dcr"] is not None


def test_response_spectrum_bidirectional_reports_both_base_shears():
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.model import create_frame_model
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = create_frame_model(
        fc=27580.0,
        num_stories=2, story_height=3.2, dimension="3d", bay_widths_x=[5.0, 6.0], bay_widths_y=[4.0]
    ).data["project"]
    apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0).ok
    res = run_design_rsa(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA2", direction="both"
    )
    assert res.ok, res.error
    vb = res.data["base_shear_by_direction"]
    assert set(vb) == {"x", "y"} and vb["x"] > 0.0 and vb["y"] > 0.0
    assert res.data["combined_base_shear"] == max(vb.values())


def test_response_spectrum_scaled_to_elf_base_shear():
    """ASCE 7-22 §12.9.1.4.1: design-spectrum RSA forces are scaled up to the ELF base shear V = Cs W."""
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.model import create_frame_model
    from struct_load import (
        SeismicParameters,
        approximate_fundamental_period,
        calculate_mass_source,
        calculate_seismic_response_coefficient,
    )

    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = create_frame_model(fc=27580.0, num_bays=3, bay_width=6.0, num_stories=4, story_height=3.5, dimension="2d").data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0).ok
    res = run_design_rsa(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA", direction="x"
    )
    assert res.ok, res.error
    scaling = res.data["elf_scaling"]
    assert scaling["applied"]
    info = scaling["directions"]["x"]

    # Independent ELF base shear with T = min(T_modal, Cu * Ta)
    w = calculate_mass_source(proj, mass_source=proj.model.mass_sources[0]).total_seismic_weight["x"]
    ta = approximate_fundamental_period(14.0, system_type="rc_smf", units="kN, m")
    t_used = min(info["modal_period"], 1.4 * ta)
    cs = calculate_seismic_response_coefficient(
        SeismicParameters(sds=1.0, sd1=0.6, site_class="D", risk_category="II", r_factor=8.0, system_type="rc_smf"), t_used
    )
    # The ELF code rounds each story weight to 0.01 and V to 0.001 (struct_load.calculate_seismic_elf)
    assert info["elf_base_shear"] == pytest.approx(cs * w, rel=1e-5)
    # The design base shear is never below the ELF base shear
    assert res.data["base_shear_by_direction"]["x"] == pytest.approx(
        max(info["modal_base_shear"], info["elf_base_shear"]), rel=1e-9
    )


def test_response_spectrum_scaling_w_excludes_restrained_base_and_matches_elf():
    """ASCE 7-22 §12.7.2 & §12.9.1.4.1: run_response_spectrum's scaling weight W excludes
    mass lumped at the restrained base, matches the sum of ELF story weights, and ignores
    mass added at the base supports."""
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.model import create_frame_model
    from struct_load import LoadGenerator, SeismicParameters, calculate_mass_source

    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = create_frame_model(
        fc=27580.0, num_bays=3, bay_width=6.0, num_stories=4, story_height=3.5, dimension="2d"
    ).data["project"]
    apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0).ok

    res = run_design_rsa(
        proj, mass_source="MS_ASCE7", analysis_case_id="RSA", direction="x"
    )
    assert res.ok, res.error
    scaling = res.data["elf_scaling"]
    assert scaling["applied"]

    # Hand-compute lower half of ground-story columns lumped at restrained base y=0
    sec_map = {s.id: s for s in proj.model.sections}
    mat_map = {m.id: m for m in proj.model.materials}
    col = next(e for e in proj.model.elements if abs(
        next(n.x for n in proj.model.nodes if n.id == e.start_node)
        - next(n.x for n in proj.model.nodes if n.id == e.end_node)
    ) < 1e-6)
    col_sec = sec_map[col.section_id]
    col_mat = mat_map[col_sec.material_id]
    n_cols = 4  # 3 bays -> 4 column lines
    w_base_hand = n_cols * (3.5 / 2.0) * (col_sec.b * col_sec.h) * col_mat.unit_weight

    ms = calculate_mass_source(proj, mass_source=proj.model.mass_sources[0])
    assert ms.story_weights["x"][0.0] == pytest.approx(w_base_hand, rel=1e-6)
    n_stories = len(proj.model.stories)
    # The ELF code rounds each story weight to 0.01 (struct_load.calculate_elf_story_forces)
    assert abs(scaling["seismic_weight"]["x"] - ms.total_seismic_weight["x"]) <= 0.005 * n_stories + 1e-6
    assert abs(scaling["seismic_weight"]["x"] - (ms.total_mass["x"] * ms.gravity_accel - w_base_hand)) <= (
        0.005 * n_stories + 1e-6
    )

    # Compare against LoadGenerator ELF W (sum of above-base rounded story weights)
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj_elf = proj.model_copy(deep=True)
    assert set_seismic_criteria(
        proj_elf, sds=1.0, sd1=0.6, site_class="D", risk_category="II", r_factor=8.0,
        system_type="rc_smf", redundancy_factor=1.0,
    ).ok
    _, elf_res = LoadGenerator(units="kN, m").apply_lateral_seismic(proj_elf, parameters=elf_parameters(proj_elf), direction="x")
    assert scaling["seismic_weight"]["x"] == elf_res.total_weight  # one code: the ELF's own W
    assert scaling["directions"]["x"]["elf_base_shear"] == pytest.approx(
        scaling["directions"]["x"]["cs"] * scaling["seismic_weight"]["x"], rel=1e-12
    )

    # Mass added directly to a restrained base support node changes total_mass["x"] but not W or RSA scaling
    proj_extra_base = proj.model_copy(deep=True)
    base_node = min(proj_extra_base.model.nodes, key=lambda n: n.y)
    base_node.added_mass = NodalMass(ux=50_000.0, uy=50_000.0)
    ms_extra = calculate_mass_source(proj_extra_base, mass_source=proj_extra_base.model.mass_sources[0])
    assert ms_extra.total_mass["x"] == pytest.approx(ms.total_mass["x"] + 50.0, rel=1e-9)
    assert ms_extra.total_seismic_weight["x"] == pytest.approx(ms.total_seismic_weight["x"], rel=1e-12)

    res_extra = run_design_rsa(
        proj_extra_base, mass_source="MS_ASCE7", analysis_case_id="RSA_BASE", direction="x"
    )
    assert res_extra.ok, res_extra.error
    assert res_extra.data["elf_scaling"]["seismic_weight"] == {"x": pytest.approx(scaling["seismic_weight"]["x"], rel=1e-12)}
    assert res_extra.data["elf_scaling"]["directions"]["x"]["elf_base_shear"] == pytest.approx(
        scaling["directions"]["x"]["elf_base_shear"], rel=1e-12
    )
    assert res_extra.data["base_shear_by_direction"]["x"] == pytest.approx(
        res.data["base_shear_by_direction"]["x"], rel=1e-12
    )


def test_elf_base_shear_scaling_refuses_single_elevation_model():
    """ASCE 7-22 §12.7.2 & §12.9.1.4.1: a single-elevation horizontal model has no mass above
    the base, so _elf_base_shear_scaling and run_response_spectrum (with R) refuse it."""
    from struct_agent.tools.dynamics import _elf_base_shear_scaling

    model = StructuralModel(
        dimension="2D",
        vertical_axis="y",

        nodes=[
            Node(id="N1", x=0.0, y=0.0),
            Node(id="N2", x=4.0, y=0.0, added_mass=NodalMass(ux=5000.0, uy=5000.0)),
        ],
        supports=[Support.fixed("N1")],
        materials=[ConcreteMaterial(id="CONC", fc=27580.0, E=2.5e7, nu=0.2, rho=2400.0)],
        sections=[RectangularSection(id="BEAM", material_id="CONC", b=0.3, h=0.5)],
        elements=[BeamElement(id="B1", start_node="N1", end_node="N2", section_id="BEAM")],
    )
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _with_mass_source(Project(model=model, units="kN, m"))
    assert set_seismic_criteria(
        proj, sds=1.0, sd1=0.6, tl=8.0, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0,
    ).ok

    rsa_dummy = {"x": {"periods": [0.2], "mass_participation_ratio": [1.0]}}
    from struct_core import SeismicDesignParameters, seismic_parameters_from_criteria

    design = {"x": SeismicDesignParameters(**seismic_parameters_from_criteria(proj.seismic_criteria, "x"))}
    with pytest.raises(ValueError, match="above the base"):
        _elf_base_shear_scaling(
            proj,
            rsa_dummy,
            {"x": 10.0},
            design_by_dir=design,
            mass_source=None, # no load patterns: element and added mass only
            mass_source_desc="element and added mass",
        )

    res = run_design_rsa(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="RSA_FLAT",
        direction="x",
    )
    assert not res.ok
    assert res.error.error_type == "elf_scaling_failed"
    assert "above the base" in res.error.message


def test_response_spectrum_design_spectrum_with_r_requires_system_type():
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    from struct_agent import define_response_spectrum_analysis, define_response_spectrum_function

    proj = _build_3d_frame_project()
    res = define_response_spectrum_function(proj, "ASCE7", "asce7_22_two_period")
    assert not res.ok
    assert "set_seismic_criteria" in res.error.message
    assert set_seismic_criteria(proj, redundancy_factor=1.0, vertical_seismic_effect="omit").ok
    fid = user_function(proj, [(0.0, 1.0), (2.0, 0.5)])
    res2 = define_response_spectrum_analysis(proj, "RSA2", "x", fid, design={"sds": 1.0, "sd1": 0.6})
    assert not res2.ok and "system" in res2.error.message.lower()


def test_response_spectrum_refuses_too_few_modes():
    """ASCE 7-22 Section 12.9.1.1: the modes of a response spectrum analysis carry at least 90 % of the mass in the
    direction of response. A given n_modes that does not is refused; all modes (the default) pass."""
    from struct_agent.tools.dynamics import MIN_MASS_PARTICIPATION
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.seismic_criteria import set_seismic_criteria

    proj = _build_2d_frame_project()
    assert apply_gravity_loads(proj, occupancy="office", tributary_width=5.0, superimposed_dead=1.5).ok
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, tl=8.0, system_type="rc_smf", redundancy_factor=1.0).ok
    spectrum = dict(spectrum_curve=[[0.0, 1.0], [0.5, 1.0], [2.0, 0.3]], direction="x")
    full = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA_all", **spectrum)
    assert full.ok, full.error
    assert full.data["cumulative_mass_participation"] >= MIN_MASS_PARTICIPATION

    # The fewest modes that reach 90 % pass, one mode fewer is refused
    passing = None
    for n in range(1, 40):
        res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id=f"RSA_{n}", n_modes=n, **spectrum)
        if res.ok:
            passing = n
            assert res.data["cumulative_mass_participation"] >= MIN_MASS_PARTICIPATION
            break
        assert res.error.error_type == "insufficient_modes"
        assert "12.9.1.1" in res.error.message
    assert passing is not None


def test_time_history_damps_every_mode_by_default():
    """A stated modal damping ratio applies to every mode: the default leaves no mode undamped, and damping only
    the lowest modes (n_modes_damping) changes the response of a frame with many modes."""
    import inspect

    assert inspect.signature(run_time_history).parameters["n_modes_damping"].default is None
    from struct_agent.llm.schemas import get_tool_schemas

    schema = next(t["function"] for t in get_tool_schemas() if t["function"]["name"] == "run_time_history")
    assert "default" not in schema["parameters"]["properties"]["n_modes_damping"]


def test_response_spectrum_scaling_weight_always_reports_fixed_directional_shape():
    """M5 fixed output shape: elf_scaling['seismic_weight'] always returns {'X': ..., 'Y': ...} in 3D both
    even when W_X == W_Y, and reflects distinct W_X != W_Y when roof nodal masses differ by direction."""
    from struct_agent.tools.loads import apply_gravity_loads
    from struct_agent.tools.model import create_frame_model
    from struct_agent.tools.seismic_criteria import set_seismic_criteria
    from struct_load import calculate_mass_source

    proj_eq = create_frame_model(
        fc=27580.0, bays_x=1, bays_y=1, bay_width=5.0, num_stories=2, story_height=3.5, dimension="3d"
    ).data["project"]
    apply_gravity_loads(proj_eq, occupancy="office", superimposed_dead=1.5, two_way=True)
    assert set_seismic_criteria(proj_eq, sds=1.0, sd1=0.6, r_factor=8.0, system_type="rc_smf", redundancy_factor=1.0).ok
    res_eq = run_design_rsa(
        proj_eq, mass_source="MS_ASCE7", analysis_case_id="RSA_EQ", direction="both"
    )
    assert res_eq.ok, res_eq.error
    sw_eq = res_eq.data["elf_scaling"]["seismic_weight"]
    ms_eq = calculate_mass_source(proj_eq, mass_source=proj_eq.model.mass_sources[0])
    assert set(sw_eq) == {"x", "y"}
    n_eq = len(res_eq.data["story_results"]["x"]["stories"])  # the ELF rounds each story weight to 0.01
    assert abs(sw_eq["x"] - ms_eq.total_seismic_weight["x"]) <= 0.005 * n_eq + 1e-6
    assert abs(sw_eq["y"] - ms_eq.total_seismic_weight["y"]) <= 0.005 * n_eq + 1e-6
    assert sw_eq["x"] == pytest.approx(sw_eq["y"], rel=1e-12)

    proj_uneq = proj_eq.model_copy(deep=True)
    for n in proj_uneq.model.nodes:
        if n.z > 0.1:
            n.added_mass = NodalMass(ux=4000.0, uy=1000.0, uz=500.0)
    res_uneq = run_design_rsa(
        proj_uneq, mass_source="MS_ASCE7", analysis_case_id="RSA_UNEQ", direction="both"
    )
    assert res_uneq.ok, res_uneq.error
    sw_uneq = res_uneq.data["elf_scaling"]["seismic_weight"]
    ms_uneq = calculate_mass_source(proj_uneq, mass_source=proj_uneq.model.mass_sources[0])
    assert set(sw_uneq) == {"x", "y"}
    assert abs(sw_uneq["x"] - ms_uneq.total_seismic_weight["x"]) <= 0.005 * n_eq + 1e-6
    assert abs(sw_uneq["y"] - ms_uneq.total_seismic_weight["y"]) <= 0.005 * n_eq + 1e-6
    assert sw_uneq["x"] > sw_uneq["y"]
