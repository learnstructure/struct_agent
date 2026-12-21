"""
Tests for Phase 3 C7a modal analysis case: single default, define/delete tools, stored-case execution,
closed-form kN-m & kip-in verification, vertical_axis participation, and schemas/MCP exposure.
"""

from __future__ import annotations

import math

import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    ElasticMaterial,
    LoadCase,
    MassSource,
    NodalMass,
    Node,
    Project,
    RebarMaterial,
    RectangularSection,
    ResponseSpectrumAnalysis,
    StructuralModel,
    Support,
)
from struct_agent import (
    apply_gravity_loads,
    apply_seismic_loads,
    create_frame_model,
    define_mass_source,
    define_modal_analysis,
    delete_analysis_case,
    preliminary_sizing,
    run_analysis,
    set_seismic_criteria,
)
from struct_agent.defaults import MODAL_NUM_MODES
from struct_agent.llm.prompts import DEFAULT_SYSTEM_PROMPT
from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.mcp_server.toolsets import CHANGES_PROJECT, TOOLSETS, TOOL_CLASSES
from struct_agent.tools.analysis import modal_participation
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history


def _build_3d_agent_project(*, stories: int = 2, bays_x: int = 1, bays_y: int = 1) -> Project:
    """Create a 3D RC building via agent tools so gravity, mass source, ELF, modal, and RSA compose."""
    res = create_frame_model(
        bays_x=bays_x,
        bays_y=bays_y,
        bay_width_x=5.0,
        bay_width_y=5.0,
        num_stories=stories,
        story_height=3.5,
        dimension="3d",
        units="kN, m",
        fc=28000.0,
        title="C7a_Building",
    )
    assert res.ok, res.error
    proj = res.data["project"]
    assert preliminary_sizing(proj).ok
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    assert set_seismic_criteria(
        proj,
        sds=1.0,
        sd1=0.4,
        s1=0.35,
        tl=8.0,
        r_factor=8.0,
        importance_factor=1.0,
        system_type="rc_smf",
        site_class="D",
        risk_category="II",
        redundancy_factor=1.0,
    ).ok
    return proj


def _build_2d_frame_project(*, stories: int = 2) -> Project:
    """2D X-Y frame with lumped translational mass at every story node."""
    nodes = [Node(id="N0_0", x=0.0, y=0.0), Node(id="N1_0", x=5.0, y=0.0)]
    elements = []
    for st in range(1, stories + 1):
        y = 3.0 * st
        n_l = f"N0_{st}"
        n_r = f"N1_{st}"
        nodes.append(Node(id=n_l, x=0.0, y=y, added_mass=NodalMass(ux=4000.0, uy=4000.0)))
        nodes.append(Node(id=n_r, x=5.0, y=y, added_mass=NodalMass(ux=4000.0, uy=4000.0)))
        elements.append(BeamElement(id=f"CL_{st}", start_node=f"N0_{st - 1}", end_node=n_l, section_id="COL"))
        elements.append(BeamElement(id=f"CR_{st}", start_node=f"N1_{st - 1}", end_node=n_r, section_id="COL"))
        elements.append(BeamElement(id=f"BM_{st}", start_node=n_l, end_node=n_r, section_id="BEAM"))
    model = StructuralModel(
        dimension="2D",
        vertical_axis="Y",
        units="kN, m",
        nodes=nodes,
        supports=[Support.fixed("N0_0"), Support.fixed("N1_0")],
        materials=[
            ConcreteMaterial(id="C28", fc=28000.0, E=2.5e7, nu=0.2, rho=2400.0),
            RebarMaterial(id="GR60", fy=420000.0, E=2.0e8),
        ],
        sections=[
            RectangularSection(id="COL", material_id="C28", b=0.4, h=0.4),
            RectangularSection(id="BEAM", material_id="C28", b=0.3, h=0.5),
        ],
        elements=elements,
        load_cases=[LoadCase(id="DEAD", load_type="dead", self_weight_multiplier=1.0)],
    )
    project = Project(model=model, units="kN, m")
    # A hand-made model has no mass source (D17): the modeler defines the ASCE 7-22 §12.7.2 source. DEAD holds the
    # self-weight alone, so it is not listed: its mass is the element mass
    res = define_mass_source(project, asce7_auto=True)
    assert res.data["generated"] is True and res.data["factors"] == {}
    return project


def _cantilever_project(
    *,
    units: str,
    dimension: str,
    mass_mode: str,  # "tip" or "rho"
    n_elements: int = 1,
) -> Project:
    """Euler-Bernoulli cantilever column for closed-form kN-m vs kip-in modal verification.

    Target physical column (exact unit conversion):
    - L = 4.0 m = 157.4803149606299 in
    - E = 25.0e6 kN/m^2 = 3625.943448801077 ksi (kip/in^2)
    - Section: b = 0.4 m, h = 0.4 m (I = b*h^3/12 = 0.0021333333333333335 m^4)
    - Tip mass m = 10000.0 kg = 685.217658568 slug (with massless material rho=0)
    - Or uniform mass rho = 2400.0 kg/m^3 = 4.6568222179 slug/ft^3 (rho*A = 384.0 kg/m)
    """
    m_to_in = 1.0 / 0.0254
    kpa_to_ksi = 0.14503773773020923 / 1000.0
    kg_to_slug = 1.0 / 14.593902937206364
    kgm3_to_slugin3 = kg_to_slug * (0.0254 ** 3)

    if units == "kN, m":
        L = 4.0
        b = 0.4
        h = 0.4
        E = 25.0e6
        m_tip = 10000.0 if mass_mode == "tip" else 0.0
        rho = 2400.0 if mass_mode == "rho" else 0.0
    elif units == "kip, in":
        L = 4.0 * m_to_in
        b = 0.4 * m_to_in
        h = 0.4 * m_to_in
        E = 25.0e6 * kpa_to_ksi
        m_tip = (10000.0 * kg_to_slug) if mass_mode == "tip" else 0.0
        rho = (2400.0 * kgm3_to_slugin3) if mass_mode == "rho" else 0.0
    else:
        raise ValueError(units)

    nodes = []
    elements = []
    for i in range(n_elements + 1):
        coord = L * (i / n_elements)
        is_tip = i == n_elements
        added = (
            NodalMass(ux=m_tip, uy=m_tip, uz=0.0 if dimension == "2D" else m_tip)
            if is_tip and m_tip > 0.0
            else NodalMass()
        )
        if dimension == "2D":
            nodes.append(Node(id=f"N{i}", x=0.0, y=coord, added_mass=added))
        else:
            nodes.append(Node(id=f"N{i}", x=0.0, y=0.0, z=coord, added_mass=added))
        if i > 0:
            elements.append(
                BeamElement(
                    id=f"E{i}",
                    start_node=f"N{i - 1}",
                    end_node=f"N{i}",
                    section_id="COL",
                    include_shear_deformation=False,
                )
            )
    support = Support.fixed("N0") if dimension == "2D" else Support.fixed_3d("N0")
    v_axis = "Y" if dimension == "2D" else "Z"
    model = StructuralModel(
        dimension=dimension,
        vertical_axis=v_axis,
        units=units,
        nodes=nodes,
        supports=[support],
        materials=[ElasticMaterial(id="MAT", E=E, nu=0.2, rho=rho)],
        sections=[RectangularSection(id="COL", material_id="MAT", b=b, h=h)],
        elements=elements,
        load_cases=[LoadCase(id="DEAD", load_type="dead")],
        mass_source=MassSource(id="MS1", include_element_mass=(mass_mode == "rho"), include_added_mass=True),
        mass_sources=[MassSource(id="MS1", include_element_mass=(mass_mode == "rho"), include_added_mass=True)],
    )
    return Project(model=model, units=units)


def test_run_analysis_modal_default_12_and_cap():
    # 5-story 2D frame has 10 free nodes x 2 translational DOFs = 20 dynamic DOFs (> 12)
    proj_big = _build_2d_frame_project(stories=5)
    res_def = run_analysis(proj_big, analysis_case_id="MODAL_BIG", analysis_type="modal")
    assert res_def.ok, res_def.error
    assert res_def.data["n_modes"] == MODAL_NUM_MODES.value == 12
    assert len(res_def.data["periods"]) == 12
    assert any(d["name"] == "num_modes" and d["value"] == 12 for d in res_def.data["defaults_applied"])

    # 1-story 2D frame has 2 free nodes x 2 translational DOFs = 4 dynamic DOFs (< 20)
    proj_small = _build_2d_frame_project(stories=1)
    res_cap = run_analysis(proj_small, analysis_case_id="MODAL_SMALL", analysis_type="modal", num_modes=20)
    assert res_cap.ok, res_cap.error
    assert res_cap.data["n_modes"] == 4
    assert len(res_cap.data["periods"]) == 4
    assert any("capped" in m.lower() and "4" in m for m in res_cap.data["notes"])


def test_run_time_history_uses_modal_default_12():
    # 4-story 2D frame has 8 free nodes x 2 translational DOFs = 16 dynamic DOFs (> 12, and far above old min(3, ndof))
    proj = _build_2d_frame_project(stories=4)
    dt = 0.02
    acc = [0.05 * math.sin(2.0 * math.pi * i * dt) for i in range(50)]
    res = run_time_history(proj, ground_motion=acc, dt=dt, direction="x", analysis_case_id="TH1")
    assert res.ok, res.error
    th_res = proj.analysis_results["TH1"]
    assert len(th_res.modal_result.modes) == 12
    assert any(d["name"] == "num_modes" and d["value"] == 12 for d in res.data["defaults_applied"])


def test_define_and_delete_modal_analysis_case():
    proj = _build_3d_agent_project(stories=2)

    # 1. create_frame_model made MS_ASCE7 the active source (D17): the case names it. Without an active source the
    # case stores None, the active source at run time, and says that it cannot run yet
    assert proj.model.mass_source.id == "MS_ASCE7"
    bare = proj.model_copy(deep=True)
    bare.model.mass_source, bare.model.mass_sources = None, []
    res_auto = define_modal_analysis(proj, "MOD_AUTO")
    assert res_auto.ok, res_auto.error
    assert res_auto.data["action"] == "created"
    assert res_auto.data["num_modes"] == 12
    assert res_auto.data["mass_source_id"] == "MS_ASCE7"
    assert any(d["name"] == "num_modes" and d["value"] == 12 for d in res_auto.data["defaults_applied"])
    res_none = define_modal_analysis(bare, "MOD_NONE")
    assert res_none.ok and res_none.data["mass_source_id"] is None
    assert any("cannot run until one is defined" in m for m in res_none.data["messages"])
    refused = run_analysis(bare, analysis_case_id="MOD_NONE", analysis_type="modal")
    assert not refused.ok and "define_mass_source(asce7_auto=True)" in refused.error.message

    # 2. Define active mass source MS1 and second mass source MS2
    assert define_mass_source(proj, name="MS1", include_element_mass=True).ok
    # define_mass_source sets model.mass_source = MS1; define another custom one without changing active
    proj.model.mass_sources.append(MassSource(id="MS2", name="MS2", include_element_mass=True))
    res_active = define_modal_analysis(proj, "MODAL")
    assert res_active.ok, res_active.error
    assert res_active.data["mass_source_id"] == "MS1"
    assert "modal case MODAL uses the active mass source MS1" in res_active.data["messages"]

    # 3. Replacing an existing modal case updates num_modes and mass_source_id
    res_rep = define_modal_analysis(proj, "MODAL", num_modes=15, mass_source_id="MS2", name="Modal Case 2")
    assert res_rep.ok, res_rep.error
    assert res_rep.data["action"] == "replaced"
    modal_obj = next(ac for ac in proj.model.analysis_cases if ac.id == "MODAL")
    assert modal_obj.num_modes == 15
    assert modal_obj.mass_source_id == "MS2"
    assert modal_obj.name == "Modal Case 2"

    # 4. Unknown mass source refused
    res_bad_ms = define_modal_analysis(proj, "MOD_BAD", mass_source_id="NO_SUCH_MS")
    assert not res_bad_ms.ok

    # 5. delete_analysis_case refused while referenced by ELF period_modal_case_id or RSA modal_case_id
    res_elf = apply_seismic_loads(proj, direction="x", period_modal_case_id="MODAL", seismic_case_id="EQ_X")
    assert res_elf.ok, res_elf.error
    proj.model.analysis_cases.append(
        ResponseSpectrumAnalysis(
            id="RSA_X", direction="X", combination="CQC", damping_ratio=0.05,
            modal_case_id="MODAL", spectrum="design", spectrum_scale=1.0,
        )
    )
    res_del_ref = delete_analysis_case(proj, "MODAL")
    assert not res_del_ref.ok
    assert "RSA_X" in res_del_ref.error.message
    assert "EQ_X" in res_del_ref.error.message

    # Remove references, then delete succeeds
    proj.model.load_cases = [lc for lc in proj.model.load_cases if lc.id != "EQ_X"]
    proj.model.analysis_cases = [ac for ac in proj.model.analysis_cases if ac.id != "RSA_X"]
    res_del_ok = delete_analysis_case(proj, "MODAL")
    assert res_del_ok.ok, res_del_ok.error
    assert all(ac.id != "MODAL" for ac in proj.model.analysis_cases)


def test_run_stored_modal_case_and_downstream_seismic_tools():
    proj = _build_3d_agent_project(stories=2)

    # Active mass source MS_ACTIVE includes element mass + Dead; MS_NODAL adds Partition-only
    assert define_mass_source(proj, name="MS_ACTIVE", factors={"Dead": 1.0}, include_element_mass=True).ok
    # Define an alternate mass source MS_ALT (Dead * 0.5 + elements) and keep MS_ACTIVE active
    res_alt = define_mass_source(proj, name="MS_ALT", factors={"Dead": 0.5}, include_element_mass=True)
    assert res_alt.ok
    active_ms = next(ms for ms in proj.model.mass_sources if ms.id == "MS_ACTIVE")
    proj.model.mass_source = active_ms

    # Define stored modal case using MS_ALT (non-active) and 9 modes
    assert define_modal_analysis(proj, "MOD_ALT", num_modes=9, mass_source_id="MS_ALT").ok

    res_modal = run_analysis(proj, analysis_type="modal", analysis_case_id="MOD_ALT")
    assert res_modal.ok, res_modal.error
    assert res_modal.data["analysis_case_id"] == "MOD_ALT"
    assert res_modal.data["n_modes"] == 9
    assert res_modal.data["mass_source"] == "MS_ALT"
    assert "MOD_ALT" in proj.analysis_results
    stored = proj.analysis_results["MOD_ALT"]
    assert stored.result_type == "modal"
    assert stored.analysis_case_id == "MOD_ALT"
    assert len(stored.modal_result.modes) == 9

    # Running modal analysis must NOT change project.model.mass_source
    assert proj.model.mass_source is not None and proj.model.mass_source.id == "MS_ACTIVE"

    # An ad-hoc modal run uses the active source (MS_ASCE7 of create_frame_model) and leaves it as it is; with no
    # active source the run is refused and nothing is built (D17)
    proj_no_ms = _build_3d_agent_project(stories=2)
    generated = proj_no_ms.model.mass_source
    res_adhoc = run_analysis(proj_no_ms, analysis_case_id="MOD_ADHOC", analysis_type="modal")
    assert res_adhoc.ok, res_adhoc.error
    assert res_adhoc.data["mass_source"] == "MS_ASCE7" and proj_no_ms.model.mass_source == generated
    assert res_adhoc.data["n_modes"] == 12
    proj_no_ms.model.mass_source, proj_no_ms.model.mass_sources = None, []
    res_refused = run_analysis(proj_no_ms, analysis_case_id="MOD_ADHOC2", analysis_type="modal")
    assert not res_refused.ok and proj_no_ms.model.mass_source is None

    # apply_seismic_loads(period_modal_case_id=...) and run_response_spectrum(modal_case_id=...)
    res_elf = apply_seismic_loads(proj, direction="x", period_modal_case_id="MOD_ALT", seismic_case_id="EQ_X")
    assert res_elf.ok, res_elf.error
    res_rsa = run_response_spectrum(
        proj, direction="x", spectrum="design", modal_case_id="MOD_ALT", analysis_case_id="RSA_X"
    )
    assert res_rsa.ok, res_rsa.error
    assert proj.analysis_results["RSA_X"].analysis_case_id == "RSA_X"


def test_modal_closed_form_cantilever_kn_m_and_kip_in():
    # Closed form for 1-element tip-mass Euler-Bernoulli cantilever:
    # T1 = 2*pi * sqrt(m * L^3 / (3 * E * I))
    L_m = 4.0
    E_kpa = 25.0e6
    I_m4 = 0.4 ** 4 / 12.0
    m_kg = 10000.0
    t1_tip_hand = 2.0 * math.pi * math.sqrt(m_kg * (L_m ** 3) / (3.0 * (E_kpa * 1000.0) * I_m4))

    for dim in ("2D", "3D"):
        p_si = _cantilever_project(units="kN, m", dimension=dim, mass_mode="tip", n_elements=1)
        p_us = _cantilever_project(units="kip, in", dimension=dim, mass_mode="tip", n_elements=1)
        r_si = run_analysis(p_si, analysis_case_id="MOD_SI", analysis_type="modal", num_modes=2, include_shear_deformation=False)
        r_us = run_analysis(p_us, analysis_case_id="MOD_US", analysis_type="modal", num_modes=2, include_shear_deformation=False)
        assert r_si.ok and r_us.ok
        t1_si = p_si.analysis_results["MOD_SI"].modal_result.modes[0].period
        t1_us = p_us.analysis_results["MOD_US"].modal_result.modes[0].period
        assert t1_si == pytest.approx(t1_tip_hand, rel=1e-10)
        assert t1_us == pytest.approx(t1_tip_hand, rel=1e-10)

    # Uniform self-mass cantilever with 16 elements vs continuous Euler-Bernoulli closed form:
    # beta_1 * L = 1.8751040687119612, T1 = 2*pi * L^2 / (beta_1*L)^2 * sqrt(rho*A / (E*I))
    beta1_L = 1.8751040687119612
    rho_A = 2400.0 * (0.4 * 0.4)
    t1_unif_hand = (2.0 * math.pi * (L_m ** 2) / (beta1_L ** 2)) * math.sqrt(rho_A / ((E_kpa * 1000.0) * I_m4))
    p_rho_si = _cantilever_project(units="kN, m", dimension="2D", mass_mode="rho", n_elements=16)
    p_rho_us = _cantilever_project(units="kip, in", dimension="2D", mass_mode="rho", n_elements=16)
    r_rho_si = run_analysis(p_rho_si, analysis_case_id="MOD_RHO_SI", analysis_type="modal", num_modes=2, include_shear_deformation=False)
    r_rho_us = run_analysis(p_rho_us, analysis_case_id="MOD_RHO_US", analysis_type="modal", num_modes=2, include_shear_deformation=False)
    assert r_rho_si.ok and r_rho_us.ok
    t1_rho_si = p_rho_si.analysis_results["MOD_RHO_SI"].modal_result.modes[0].period
    t1_rho_us = p_rho_us.analysis_results["MOD_RHO_US"].modal_result.modes[0].period
    assert t1_rho_si == pytest.approx(t1_unif_hand, rel=2e-3)
    assert t1_rho_us == pytest.approx(t1_rho_si, rel=1e-10)


def test_modal_participation_vertical_axis_2d_y_and_3d_z():
    proj_2d = _build_2d_frame_project(stories=2)
    res_2d = run_analysis(proj_2d, analysis_case_id="MOD2D", analysis_type="modal", num_modes=4)
    assert res_2d.ok, res_2d.error
    modes_2d = proj_2d.analysis_results["MOD2D"].modal_result.modes
    part_2d = modal_participation(proj_2d, modes_2d)
    assert set(part_2d) == {"mass_participation_x", "cumulative_mass_participation_x", "asce7_12_9_1_1"}
    assert part_2d["cumulative_mass_participation_x"][-1] > 0.90
    assert part_2d["asce7_12_9_1_1"]["all_directions_met"] is True

    proj_3d = _build_3d_agent_project(stories=2)
    res_3d = run_analysis(proj_3d, analysis_case_id="MOD3D", analysis_type="modal", num_modes=6)
    assert res_3d.ok, res_3d.error
    modes_3d = proj_3d.analysis_results["MOD3D"].modal_result.modes
    part_3d = modal_participation(proj_3d, modes_3d)
    assert set(part_3d) == {
        "mass_participation_x",
        "cumulative_mass_participation_x",
        "mass_participation_y",
        "cumulative_mass_participation_y",
        "asce7_12_9_1_1",
    }
    assert part_3d["cumulative_mass_participation_x"][-1] > 0.85
    assert part_3d["cumulative_mass_participation_y"][-1] > 0.85


def test_schemas_toolset_and_counts():
    class _Idle(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="contract")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    tool_map = AgentRunner(provider=_Idle())._tool_map
    schemas = get_tool_schemas()
    schema_names = {s["function"]["name"] for s in schemas}
    for name in (
        "define_mass_source",
        "define_modal_analysis",
        "define_response_spectrum_analysis",
        "delete_analysis_case",
    ):
        assert name in schema_names
        assert name in tool_map
        assert TOOL_CLASSES[name] == CHANGES_PROJECT
        assert name in TOOLSETS["design"]
    assert len(TOOL_CLASSES) == 57  # C28 adds ACI overwrite; C29 select_design_combinations; C32 set_second_order_method.
    assert "define_modal_analysis" in DEFAULT_SYSTEM_PROMPT
    assert "delete_analysis_case" in DEFAULT_SYSTEM_PROMPT
