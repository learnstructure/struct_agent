"""
Unit tests for deterministic model checks MC01–MC10 and CHECK_REGISTRY (MODEL_CHECK_PLAN.md §4, M2–M3).
"""

from __future__ import annotations

import pytest

from struct_core import (
    UserSpectrumFunction,
    AppliedDefault,
    BeamElement,
    ConcreteMaterial,
    Diaphragm,
    DistributedLoad,
    DroppedItem,
    ElasticMaterial,
    LoadPattern,
    CombinationFactor,
    LoadCombination,
    MassSource,
    MassSourceFactor,
    ModelReadReport,
    NodalMass,
    Node,
    ProgramAnalysisCase,
    ProgramCombination,
    ProgramCombinationTerm,
    ProgramDesignPreferences,
    ProgramDiaphragm,
    ProgramInventory,
    ProgramLoadPattern,
    ProgramMassSource,
    ProgramMassSourceLoad,
    ProgramObjectLabel,
    Project,
    RectangularSection,
    ResponseSpectrumAnalysis,
    SeismicCriteria,
    SeismicSite,
    SeismicSystem,
    SeismicValueSource,
    ShellElement,
    ShellLoad,
    ShellSection,
    StructuralModel,
    Support,
)
from struct_agent import defaults
from struct_agent.model_check import (
    CHECK_REGISTRY,
    check_mc01,
    check_mc02,
    check_mc03,
    check_mc04,
    check_mc05,
    check_mc06,
    check_mc07,
    check_mc08,
    check_mc09,
    check_mc10,
    run_checks,
)


def _clean_3d_project(*, units: str = "kN, m") -> tuple[Project, ModelReadReport]:
    """Minimal clean 3D portal frame with one story, one slab, supports, self-weight pattern, and mass source."""
    mat = ConcreteMaterial(id="C30", name="C30", E=25e6, nu=0.2, unit_weight=24.0, fc=30000.0)
    sec = RectangularSection(id="COL", name="COL", material_id="C30", b=0.4, h=0.4)
    sh_sec = ShellSection(id="SLAB", name="SLAB", material_id="C30", thickness=0.2)
    nodes = [
        Node(id="1", x=0.0, y=0.0, z=0.0),
        Node(id="2", x=5.0, y=0.0, z=0.0),
        Node(id="3", x=5.0, y=4.0, z=0.0),
        Node(id="4", x=0.0, y=4.0, z=0.0),
        Node(id="5", x=0.0, y=0.0, z=3.5),
        Node(id="6", x=5.0, y=0.0, z=3.5),
        Node(id="7", x=5.0, y=4.0, z=3.5),
        Node(id="8", x=0.0, y=4.0, z=3.5),
    ]
    elements = [
        BeamElement(id="C1", start_node="1", end_node="5", section_id="COL"),
        BeamElement(id="C2", start_node="2", end_node="6", section_id="COL"),
        BeamElement(id="C3", start_node="3", end_node="7", section_id="COL"),
        BeamElement(id="C4", start_node="4", end_node="8", section_id="COL"),
        BeamElement(id="B1", start_node="5", end_node="6", section_id="COL"),
        BeamElement(id="B2", start_node="6", end_node="7", section_id="COL"),
        BeamElement(id="B3", start_node="7", end_node="8", section_id="COL"),
        BeamElement(id="B4", start_node="8", end_node="5", section_id="COL"),
    ]
    shells = [
        ShellElement(id="S1", node_ids=["5", "6", "7", "8"], section_id="SLAB"),
    ]
    supports = [
        Support.pinned_3d("1"),
        Support.pinned_3d("2"),
        Support.pinned_3d("3"),
        Support.pinned_3d("4"),
    ]
    load_patterns = [
        LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0),
        LoadPattern(
            id="SDL",
            load_type="super_dead",
            shell_loads=[ShellLoad(element_ids=["S1"], pressure=-2.0, direction="z")],
        ),
        LoadPattern(
            id="LIVE",
            load_type="live",
            shell_loads=[ShellLoad(element_ids=["S1"], pressure=-3.0, direction="z")],
        ),
    ]
    combos = [
        LoadCombination(
            id="C_1.4D",
            name="1.4D",
            factors=[
                CombinationFactor(case_id="DEAD", factor=1.4),
                CombinationFactor(case_id="SDL", factor=1.4),
            ],
        ),
        LoadCombination(
            id="C_1.2D_1.6L",
            name="1.2D+1.6L",
            factors=[
                CombinationFactor(case_id="DEAD", factor=1.2),
                CombinationFactor(case_id="SDL", factor=1.2),
                CombinationFactor(case_id="LIVE", factor=1.6),
            ],
        ),
    ]
    model = StructuralModel(
        dimension="3D",
        vertical_axis="Z",

        nodes=nodes,
        elements=elements,
        materials=[mat],
        sections=[sec],
        shell_elements=shells,
        shell_sections=[sh_sec],
        supports=supports,
        load_patterns=load_patterns,
        load_combinations=combos,
        mass_sources=[MassSource(
            id="MS1",
            include_element_mass=True,
            include_added_mass=True,
            factors=[MassSourceFactor(pattern_id="SDL", factor=1.0)],
        )],
    )
    project = Project(units=units, model=model)
    inventory = ProgramInventory(
        load_patterns=[
            ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0),
            ProgramLoadPattern(name="SDL", program_type="Super Dead", self_weight_multiplier=0.0),
            ProgramLoadPattern(name="LIVE", program_type="Live", self_weight_multiplier=0.0),
        ],
        combinations=[
            ProgramCombination(
                name="C_1.4D",
                combo_type="Linear Add",
                terms=[
                    ProgramCombinationTerm(case_name="DEAD", scale_factor=1.4),
                    ProgramCombinationTerm(case_name="SDL", scale_factor=1.4),
                ],
            ),
            ProgramCombination(
                name="C_1.2D_1.6L",
                combo_type="Linear Add",
                terms=[
                    ProgramCombinationTerm(case_name="DEAD", scale_factor=1.2),
                    ProgramCombinationTerm(case_name="SDL", scale_factor=1.2),
                    ProgramCombinationTerm(case_name="LIVE", scale_factor=1.6),
                ],
            ),
        ],
        mass_sources=[
            ProgramMassSource(
                name="MS1",
                include_elements=True,
                include_added_mass=True,
                include_loads=True,
                is_default=True,
                loads=[ProgramMassSourceLoad(load_pattern="SDL", multiplier=1.0)],
            )
        ],
    )
    read_report = ModelReadReport(program="SAP2000", units=units, inventory=inventory)
    return project, read_report


def test_registry_and_run_checks():
    assert list(CHECK_REGISTRY.keys()) == [
        "MC01", "MC02", "MC03", "MC04", "MC05", "MC06", "MC07", "MC08", "MC09", "MC10", "MC11",
    ]
    for cid, spec in CHECK_REGISTRY.items():
        assert spec.check_id == cid
        assert spec.title.strip()
        assert spec.basis.strip()
        assert callable(spec.func)

    project, rr = _clean_3d_project()
    applied: list[AppliedDefault] = []
    report = run_checks(project, rr, defaults_applied=applied)
    assert report.findings == []
    assert any(nc.item == "MC04 (full mechanism check)" for nc in report.not_checked)
    assert len(applied) == 2
    assert report.defaults_applied == applied
    assert applied[0].name == "coincident_tolerance"
    assert applied[0].value == pytest.approx(0.001)
    assert applied[0].unit == "m"
    assert applied[1].name == "combination_factor_tolerance"
    assert applied[1].value == pytest.approx(0.01)

    with pytest.raises(ValueError, match="Unknown model check"):
        run_checks(project, rr, check_ids=["MC99"])


# ── MC01 ─────────────────────────────────────────────────────────────────────

def test_mc01_detects_model_integrity_errors_and_clean_passes():
    clean_proj, clean_rr = _clean_3d_project()
    findings, not_checked = check_mc01(clean_proj, clean_rr)
    assert findings == []
    assert not_checked == []

    # Build errors: zero-length element + missing section + duplicate node
    proj, rr = _clean_3d_project()
    proj.model.nodes.append(Node(id="9", x=0.0, y=0.0, z=0.0))
    proj.model.nodes.append(Node(id="1", x=0.0, y=0.0, z=0.0))  # duplicate ID
    proj.model.elements.append(BeamElement(id="B_ZERO", start_node="1", end_node="9", section_id="MISSING_SEC"))
    findings, _ = check_mc01(proj, rr)
    assert len(findings) == 3
    assert all(f.check_id == "MC01" and f.severity == "error" for f in findings)
    all_objs = [obj for f in findings for obj in f.objects]
    assert ("joint", "1") in all_objs
    assert ("frame", "B_ZERO") in all_objs
    assert ("section", "MISSING_SEC") in all_objs


def test_mc01_handles_rsa_in_combinations_and_dropped_items():
    proj, rr = _clean_3d_project()
    proj.model.response_spectrum_functions.append(
        UserSpectrumFunction(id="RSx_FN", points=[(0.0, 0.8), (2.0, 0.2)], damping_ratio=0.05))
    proj.model.analysis_cases.append(
        ResponseSpectrumAnalysis(
            id="RSx", direction="x", function_id="RSx_FN", spectrum_scale=1.0
        )
    )
    proj.model.load_combinations.append(
        LoadCombination(
            id="C_RSA",
            factors=[CombinationFactor(case_id="DEAD", factor=1.2), CombinationFactor(case_id="RSx", factor=1.0)],
        )
    )
    # Combination referencing a dropped RSA case that still exists in inventory
    rr.inventory.analysis_cases.append(ProgramAnalysisCase(name="RSy", case_type="LinRespSpec"))
    rr.dropped_items.append(
        DroppedItem(kind="analysis_case", label="RSA case RSy", object_ids=["RSy"], reason="RSA case RSy dropped")
    )
    proj.model.load_combinations.append(
        LoadCombination(
            id="C_DROPPED",
            factors=[CombinationFactor(case_id="DEAD", factor=1.2), CombinationFactor(case_id="RSy", factor=1.0)],
        )
    )
    findings, not_checked = check_mc01(proj, rr)
    assert findings == []
    assert any("RSy" in nc.reason for nc in not_checked)
    assert any("dropped item" in nc.reason.lower() for nc in not_checked)

    # All joints dropped -> not checked
    empty_proj = Project(units="kN, m", model=StructuralModel(dimension="3D", vertical_axis="Z", ))
    empty_rr = ModelReadReport(
        program="SAP2000",
        units="kN, m",
        dropped_items=[
            DroppedItem(kind="joint", label="JOINT COORDINATES", object_ids=[], reason="JOINT COORDINATES unreadable")
        ],
    )
    f_empty, nc_empty = check_mc01(empty_proj, empty_rr)
    assert f_empty == []
    assert len(nc_empty) == 1 and nc_empty[0].item == "MC01"


# ── MC02 ─────────────────────────────────────────────────────────────────────

def test_mc02_coincident_joints_and_inches_conversion():
    clean_proj, clean_rr = _clean_3d_project()
    findings, not_checked = check_mc02(clean_proj, clean_rr)
    assert findings == []
    assert not_checked == []

    # Add joint 9 within 0.0005 m of joint 5, unconnected
    proj, rr = _clean_3d_project()
    proj.model.nodes.append(Node(id="9", x=0.0005, y=0.0, z=3.5))
    proj.model.supports.append(Support.pinned_3d("9"))  # supported so MC02 isolates connectivity
    applied: list[AppliedDefault] = []
    findings, not_checked = check_mc02(proj, rr, defaults_applied=applied)
    assert len(findings) == 1
    assert findings[0].check_id == "MC02"
    assert findings[0].severity == "warning"
    assert findings[0].objects == [("joint", "5"), ("joint", "9")]
    assert "0.001 m" in findings[0].message
    assert len(applied) == 1 and applied[0].value == pytest.approx(0.001)
    assert len(proj.defaults_applied) == 1

    # Connected by a frame -> no finding
    proj.model.elements.append(BeamElement(id="LINK", start_node="5", end_node="9", section_id="COL"))
    findings_conn, _ = check_mc02(proj, rr)
    assert findings_conn == []

    # Model in inches: default 0.001 m = 0.03937008 in
    in_proj, in_rr = _clean_3d_project(units="kip, in")
    # 0.02 in < 0.03937 in -> flagged; 0.05 in > 0.03937 in -> not flagged
    in_proj.model.nodes.append(Node(id="N_CLOSE", x=0.02, y=0.0, z=3.5))
    in_proj.model.nodes.append(Node(id="N_FAR", x=5.05, y=0.0, z=3.5))
    in_applied: list[AppliedDefault] = []
    in_findings, _ = check_mc02(in_proj, in_rr, defaults_applied=in_applied)
    assert len(in_findings) == 1
    assert set(in_findings[0].objects) == {("joint", "5"), ("joint", "N_CLOSE")}
    assert "0.0393701 in" in in_findings[0].message
    assert in_applied[0].unit == "in"
    assert in_applied[0].value == pytest.approx(defaults.COINCIDENT_TOLERANCE.in_units("kip, in"), rel=1e-5)

    # The message names the joints by their program labels (MODEL_CHECK_PLAN.md §3.2)
    in_rr.object_labels["joint"] = {"5": ProgramObjectLabel(label="J5_LABEL", story="Story1", unique_name="5")}
    in_findings_lbl, _ = check_mc02(in_proj, in_rr)
    assert in_findings_lbl[0].message.startswith("Joint J5_LABEL at Story1 (unique name 5) and joint N_CLOSE are ")

    # Rule 8: dropped frames/areas -> NotChecked, no finding
    in_rr_drop = in_rr.model_copy(
        update={
            "dropped_items": [
                DroppedItem(kind="area", label="Area S1", object_ids=["S1"], reason="Area S1 dropped")
            ]
        }
    )
    f_drop, nc_drop = check_mc02(in_proj, in_rr_drop)
    assert f_drop == []
    assert len(nc_drop) == 1 and nc_drop[0].item == "MC02"


# ── MC03 ─────────────────────────────────────────────────────────────────────

def test_mc03_orphan_joints_auto_mesh_and_dropped_items():
    clean_proj, clean_rr = _clean_3d_project()
    findings, not_checked = check_mc03(clean_proj, clean_rr)
    assert findings == []
    assert not_checked == []

    # True orphan joint
    proj, rr = _clean_3d_project()
    proj.model.nodes.append(Node(id="99", x=2.5, y=2.0, z=1.0))
    findings, not_checked = check_mc03(proj, rr)
    assert len(findings) == 1
    assert findings[0].check_id == "MC03"
    assert findings[0].severity == "warning"
    assert findings[0].objects == [("joint", "99")]

    # Joint with added mass is not orphan
    proj_mass, rr_mass = _clean_3d_project()
    proj_mass.model.nodes.append(Node(id="99", x=2.5, y=2.0, z=1.0, added_mass=NodalMass(ux=1.0, uy=1.0)))
    assert check_mc03(proj_mass, rr_mass) == ([], [])

    # Joint lying strictly on a frame span when frame auto-meshing was dropped -> NotChecked, NOT a finding
    mesh_proj, mesh_rr = _clean_3d_project()
    mesh_proj.model.nodes.append(Node(id="MID", x=2.5, y=0.0, z=3.5))  # midpoint of B1 (5 -> 6)
    mesh_rr.dropped_items.append(
        DroppedItem(kind="frame_mesh", label="Frame auto-meshing", object_ids=["B1"], reason="Frame auto-meshing dropped")
    )
    f_mesh, nc_mesh = check_mc03(mesh_proj, mesh_rr)
    assert f_mesh == []
    assert len(nc_mesh) == 1
    assert nc_mesh[0].item == "MC03 (joint on a frame span)"
    assert nc_mesh[0].objects == [("joint", "MID")]
    assert "frame B1" in nc_mesh[0].reason

    # A message naming AtJoints(MID) is not read back (rule 13) ...
    mesh_rr.messages.append("ETABS auto-meshing subdivides 1 frame(s) (B1 (AtJoints(MID))).")
    assert len(check_mc03(mesh_proj, mesh_rr)[1]) == 1
    # ... the readers' structured record is: the joint is connected by auto-meshing (0 findings, 0 NotChecked)
    mesh_rr.frame_mesh_joints = {"B1": ["MID"]}
    f_at, nc_at = check_mc03(mesh_proj, mesh_rr)
    assert f_at == []
    assert nc_at == []

    # Joint on auto-meshed shell interior when area auto-meshing was dropped -> NotChecked, NOT a finding
    sh_proj, sh_rr = _clean_3d_project()
    sh_proj.model.nodes.append(Node(id="SLAB_MID", x=2.5, y=2.0, z=3.5))
    sh_rr.dropped_items.append(
        DroppedItem(kind="area_mesh", label="Area auto-meshing", object_ids=["S1"], reason="Area auto-meshing dropped")
    )
    f_sh, nc_sh = check_mc03(sh_proj, sh_rr)
    assert f_sh == []
    assert len(nc_sh) == 1
    assert nc_sh[0].item == "MC03 (joint on an area)"
    assert nc_sh[0].objects == [("joint", "SLAB_MID")]
    assert "area S1" in nc_sh[0].reason

    # Without auto-mesh dropped, a mid-span joint with no element/support/mass IS flagged
    no_mesh_proj, no_mesh_rr = _clean_3d_project()
    no_mesh_proj.model.nodes.append(Node(id="MID", x=2.5, y=0.0, z=3.5))
    f_plain, _ = check_mc03(no_mesh_proj, no_mesh_rr)
    assert len(f_plain) == 1 and f_plain[0].objects == [("joint", "MID")]

    # Dropped point restraint or frame -> whole MC03 NotChecked
    drop_rr = rr.model_copy(
        update={
            "dropped_items": [
                DroppedItem(kind="restraint", label="Restraint 99", object_ids=["99"], reason="Restraint 99 dropped")
            ]
        }
    )
    f_drop, nc_drop = check_mc03(proj, drop_rr)
    assert f_drop == []
    assert len(nc_drop) == 1 and nc_drop[0].item == "MC03"


# ── MC04 ─────────────────────────────────────────────────────────────────────

def test_mc04_restraints_diaphragms_and_dropped_items():
    clean_proj, clean_rr = _clean_3d_project()
    findings, not_checked = check_mc04(clean_proj, clean_rr)
    assert findings == []
    assert len(not_checked) == 1 and "mechanism" in not_checked[0].reason.lower()

    # No supports even with a rigid diaphragm -> error
    no_sup_proj, no_sup_rr = _clean_3d_project()
    no_sup_proj.model.supports = []
    no_sup_proj.model.diaphragms = [Diaphragm(id="D1", node_ids=["5", "6", "7", "8"], axis="Z")]
    findings, not_checked = check_mc04(no_sup_proj, no_sup_rr)
    assert len(findings) == 1
    assert findings[0].check_id == "MC04"
    assert findings[0].severity == "error"
    assert "rigid diaphragm" in findings[0].message.lower()
    assert any("mechanism" in nc.reason.lower() for nc in not_checked)

    # Free in UX (supports restrain UY and UZ only) -> error naming UX
    ux_proj, ux_rr = _clean_3d_project()
    ux_proj.model.supports = [Support(node_id=str(i), ux=False, uy=True, uz=True) for i in range(1, 5)]
    findings_ux, _ = check_mc04(ux_proj, ux_rr)
    assert len(findings_ux) == 1
    assert findings_ux[0].severity == "error"
    assert "UX" in findings_ux[0].message
    assert findings_ux[0].objects == [("joint", "1"), ("joint", "2"), ("joint", "3"), ("joint", "4")]

    # Elastic spring kx > 0 restrains UX
    ux_proj.model.supports[0].kx = 1000.0
    findings_sp, _ = check_mc04(ux_proj, ux_rr)
    assert findings_sp == []

    # Rule 8: dropped restraint when UX is missing -> NotChecked, no finding
    ux_proj.model.supports[0].kx = 0.0
    ux_rr.dropped_items.append(
        DroppedItem(kind="restraint", label="Restraint 1", object_ids=["1"], reason="Restraint 1 dropped")
    )
    f_drop, nc_drop = check_mc04(ux_proj, ux_rr)
    assert f_drop == []
    assert any(nc.item == "MC04" for nc in nc_drop)


# ── MC05 ─────────────────────────────────────────────────────────────────────

def test_mc05_self_weight_patterns():
    clean_proj, clean_rr = _clean_3d_project()
    assert check_mc05(clean_proj, clean_rr) == ([], [])

    # No pattern carries self-weight -> warning
    none_proj, none_rr = _clean_3d_project()
    none_rr.inventory.load_patterns[0].self_weight_multiplier = 0.0
    findings, not_checked = check_mc05(none_proj, none_rr)
    assert len(findings) == 1
    assert findings[0].check_id == "MC05"
    assert findings[0].severity == "warning"
    assert findings[0].clause == "ASCE 7-22 §2.3, §3.1.1"
    assert not_checked == []

    # Two patterns carry self-weight -> error with both load_pattern objects
    two_proj, two_rr = _clean_3d_project()
    two_rr.inventory.load_patterns[1].self_weight_multiplier = 1.0
    findings_two, _ = check_mc05(two_proj, two_rr)
    assert len(findings_two) == 1
    assert findings_two[0].severity == "error"
    assert findings_two[0].objects == [("load_pattern", "DEAD"), ("load_pattern", "SDL")]

    # Rule 8: dropped load pattern when 0/1 patterns carry self-weight -> NotChecked, no finding
    none_rr.dropped_items.append(
        DroppedItem(kind="load_pattern", label="Load pattern DEAD2", object_ids=["DEAD2"], reason="Load pattern DEAD2 dropped")
    )
    f_drop, nc_drop = check_mc05(none_proj, none_rr)
    assert f_drop == []
    assert len(nc_drop) == 1 and nc_drop[0].item == "MC05"


# ── MC06 ─────────────────────────────────────────────────────────────────────

def test_mc06_mass_source_inventory_and_asce_7_22_rules():
    clean_proj, clean_rr = _clean_3d_project()
    assert check_mc06(clean_proj, clean_rr) == ([], [])

    # 1. Double-counted self-mass: inventory include_elements=True + DEAD (sw=1) in loads -> error
    #    (even though mapped model.mass_sources[0] might not list DEAD)
    dbl_proj, dbl_rr = _clean_3d_project()
    dbl_rr.inventory.mass_sources[0].loads.append(ProgramMassSourceLoad(load_pattern="DEAD", multiplier=1.0))
    f_dbl, nc_dbl = check_mc06(dbl_proj, dbl_rr)
    assert len(f_dbl) == 1
    assert f_dbl[0].check_id == "MC06"
    assert f_dbl[0].severity == "error"
    assert f_dbl[0].objects == [("mass_source", "MS1"), ("load_pattern", "DEAD")]
    assert f_dbl[0].clause == "ASCE 7-22 §12.7.2"
    assert nc_dbl == []

    # 2. Superimposed dead pattern carrying loads omitted from mass source -> warning
    omit_proj, omit_rr = _clean_3d_project()
    omit_rr.inventory.mass_sources[0].loads = []
    f_omit, _ = check_mc06(omit_proj, omit_rr)
    assert len(f_omit) == 1
    assert f_omit[0].severity == "warning"
    assert f_omit[0].objects == [("mass_source", "MS1"), ("load_pattern", "SDL")]

    # 3. Element self-mass OFF and self-weight pattern omitted -> warning
    no_el_proj, no_el_rr = _clean_3d_project()
    no_el_rr.inventory.mass_sources[0].include_elements = False
    f_no_el, _ = check_mc06(no_el_proj, no_el_rr)
    assert len(f_no_el) == 1
    assert f_no_el[0].severity == "warning"
    assert f_no_el[0].objects == [("mass_source", "MS1"), ("load_pattern", "DEAD")]

    # 4. Ordinary floor Live load included at 0.25 without storage live patterns -> info (Part B)
    live_proj, live_rr = _clean_3d_project()
    live_rr.inventory.mass_sources[0].loads.append(ProgramMassSourceLoad(load_pattern="LIVE", multiplier=0.25))
    f_live, _ = check_mc06(live_proj, live_rr)
    assert len(f_live) == 1
    assert f_live[0].severity == "info"
    assert f_live[0].clause == "ASCE 7-22 §12.7.2 Item 1"
    assert f_live[0].objects == [("mass_source", "MS1"), ("load_pattern", "LIVE")]
    assert "W" in f_live[0].message and "base shear" in f_live[0].message and "confirm it is intended" in f_live[0].message

    # 5. Storage Live load carrying loads: omitted -> warning; included at 0.25 -> clean;
    #    and ordinary floor Live in the same mass source alongside storage_live -> warning
    st_proj, st_rr = _clean_3d_project()
    st_proj.model.load_patterns.append(
        LoadPattern(
            id="STORAGE",
            load_type="storage_live",
            shell_loads=[ShellLoad(element_ids=["S1"], pressure=-6.0, direction="z")],
        )
    )
    st_rr.inventory.load_patterns.append(ProgramLoadPattern(name="STORAGE", program_type="Live", self_weight_multiplier=0.0))
    f_st_omit, _ = check_mc06(st_proj, st_rr)
    assert len(f_st_omit) == 1 and f_st_omit[0].objects == [("mass_source", "MS1"), ("load_pattern", "STORAGE")]

    st_rr.inventory.mass_sources[0].loads.append(ProgramMassSourceLoad(load_pattern="STORAGE", multiplier=0.25))
    assert check_mc06(st_proj, st_rr) == ([], [])

    st_rr.inventory.mass_sources[0].loads.append(ProgramMassSourceLoad(load_pattern="LIVE", multiplier=0.25))
    f_live_with_st, _ = check_mc06(st_proj, st_rr)
    assert len(f_live_with_st) == 1
    assert f_live_with_st[0].severity == "warning"
    assert f_live_with_st[0].objects == [("mass_source", "MS1"), ("load_pattern", "LIVE")]

    # 6. Multiple mass sources: checks default and lists others in NotChecked
    multi_proj, multi_rr = _clean_3d_project()
    multi_rr.inventory.mass_sources.append(
        ProgramMassSource(
            name="MS_ALT",
            include_elements=True,
            include_added_mass=True,
            include_loads=True,
            is_default=False,
            loads=[ProgramMassSourceLoad(load_pattern="DEAD", multiplier=1.0)],
        )
    )
    f_multi, nc_multi = check_mc06(multi_proj, multi_rr)
    assert f_multi == []
    assert len(nc_multi) == 1 and "MS_ALT" in nc_multi[0].reason

    # 7. Rule 8: dropped mass source or dropped area loads -> NotChecked, no false finding
    drop_ms_proj, drop_ms_rr = _clean_3d_project()
    drop_ms_rr.inventory.mass_sources = []
    drop_ms_rr.dropped_items.append(
        DroppedItem(kind="mass_source", label="Mass source MS1", object_ids=["MS1"], reason="Mass source MS1 dropped")
    )
    f_dms, nc_dms = check_mc06(drop_ms_proj, drop_ms_rr)
    assert f_dms == []
    assert len(nc_dms) == 1 and nc_dms[0].item == "MC06"

    # Empty dead pattern when area loads were dropped -> NotChecked for that pattern, not a finding
    drop_ld_proj, drop_ld_rr = _clean_3d_project()
    drop_ld_proj.model.load_patterns[1].shell_loads = []
    drop_ld_rr.inventory.mass_sources[0].loads = []
    drop_ld_rr.dropped_items.append(
        DroppedItem(kind="load", label="1 area load(s) on unimported areas", object_ids=[], reason="Area loads dropped")
    )
    f_dld, nc_dld = check_mc06(drop_ld_proj, drop_ld_rr)
    assert f_dld == []
    assert any("SDL" in nc.item for nc in nc_dld)


def test_mc06_still_reports_a_double_counted_self_mass_that_the_reader_dropped():
    """Core step C15b: the readers drop (partial import) a mass source whose element self-mass the ecosystem cannot
    count as the program does (element self-mass and a self-weight pattern: counted twice, CSI Analysis Reference
    Manual §17.21.1). MC06 reads the program inventory, so it still reports the double count instead of 'not
    checked'; any other drop of the source still makes it not checked."""
    proj, rr = _clean_3d_project()
    rr.inventory.mass_sources[0].loads.append(ProgramMassSourceLoad(load_pattern="DEAD", multiplier=1.0))
    rr.dropped_items.append(DroppedItem(kind="mass_source", label="Mass source MS1 (self-weight of the listed patterns)",
                                        object_ids=["MS1"], reason="counts the element self-mass 2 times"))
    findings, not_checked = check_mc06(proj, rr)
    assert [(f.severity, f.objects) for f in findings] == [
        ("error", [("mass_source", "MS1"), ("load_pattern", "DEAD")])]
    assert not_checked == []
    # A source dropped for another reason, with a self-mass the ecosystem can count: not checked, no finding
    other_proj, other_rr = _clean_3d_project()
    other_rr.dropped_items.append(DroppedItem(kind="mass_source", label="Mass source MS1", object_ids=["MS1"],
                                              reason="unparsable multiplier"))
    f_other, nc_other = check_mc06(other_proj, other_rr)
    assert f_other == [] and [nc.item for nc in nc_other] == ["MC06"]


# ── MC07 ─────────────────────────────────────────────────────────────────────

def test_mc07_unrecognized_load_pattern_types_and_rule8():
    clean_proj, clean_rr = _clean_3d_project()
    assert check_mc07(clean_proj, clean_rr) == ([], [])

    # Unrecognized program_type and blank/missing program_type -> warnings naming load_pattern objects
    bad_proj, bad_rr = _clean_3d_project()
    bad_rr.inventory.load_patterns.extend([
        ProgramLoadPattern(name="MYSTERY", program_type="TemperatureGradient", self_weight_multiplier=0.0),
        ProgramLoadPattern(name="BLANK", program_type=None, self_weight_multiplier=0.0),
    ])
    findings, not_checked = check_mc07(bad_proj, bad_rr)
    assert not_checked == []
    assert len(findings) == 2
    assert all(f.check_id == "MC07" and f.severity == "warning" and f.clause == "ASCE 7-22 §2.3.1" for f in findings)
    assert [f.objects[0] for f in findings] == [("load_pattern", "MYSTERY"), ("load_pattern", "BLANK")]

    # Rule 8: dropped load_pattern -> NotChecked
    drop_proj, drop_rr = _clean_3d_project()
    drop_rr.inventory.load_patterns = []
    drop_rr.dropped_items.append(
        DroppedItem(kind="load_pattern", label="LOAD PATTERN DEFINITIONS", object_ids=[], reason="Unreadable")
    )
    f_d, nc_d = check_mc07(drop_proj, drop_rr)
    assert f_d == []
    assert len(nc_d) == 1 and nc_d[0].item == "MC07"


# ── MC08 ─────────────────────────────────────────────────────────────────────

def test_mc08_combinations_complete_missing_tolerance_sds_rho_and_design_prefs():
    # 1. Model with all ASCE 7-22 §2.3.1 combinations gives no finding
    clean_proj, clean_rr = _clean_3d_project()
    applied: list[AppliedDefault] = []
    f_ok, nc_ok = check_mc08(clean_proj, clean_rr, defaults_applied=applied)
    assert f_ok == []
    assert nc_ok == []
    assert len(applied) == 1 and applied[0].name == "combination_factor_tolerance"
    assert applied[0].value == pytest.approx(0.01)

    # 2. Removing one §2.3.1 combination gives a finding for that combination
    miss_proj, miss_rr = _clean_3d_project()
    miss_rr.inventory.combinations = miss_rr.inventory.combinations[1:]  # remove 1.4D
    f_miss, _ = check_mc08(miss_proj, miss_rr)
    assert len(f_miss) == 1
    assert f_miss[0].check_id == "MC08"
    assert f_miss[0].severity == "warning"
    assert "1.4D" in f_miss[0].message

    # 3. Factors differing by less than COMBINATION_FACTOR_TOLERANCE (0.01) match; > 0.01 flagged
    tol_proj, tol_rr = _clean_3d_project()
    for term in tol_rr.inventory.combinations[0].terms:
        term.scale_factor = 1.405
    assert check_mc08(tol_proj, tol_rr) == ([], [])

    bad_tol_proj, bad_tol_rr = _clean_3d_project()
    for term in bad_tol_rr.inventory.combinations[0].terms:
        term.scale_factor = 1.35
    f_bt, _ = check_mc08(bad_tol_proj, bad_tol_rr)
    assert len(f_bt) == 1
    assert f_bt[0].severity == "warning"
    assert f_bt[0].objects == [("combination", "C_1.4D")]

    # 4. Seismic combinations with stated S_DS & rho vs unstated S_DS & rho
    seis_proj, seis_rr = _clean_3d_project()
    _sys = SeismicSystem(system_type="rc_smf", r_factor=8.0, omega_0=3.0, cd=5.5, redundancy_factor=1.3)
    seis_proj.seismic_criteria = SeismicCriteria(
        site=SeismicSite(sds=1.0, sd1=0.6, s1=0.5),
        risk_category="II",
        importance_factor=1.0,
        systems={"x": _sys, "y": _sys.model_copy()},
        sources={
            p: SeismicValueSource(kind="user", reference="test")
            for p in (
                "site.sds", "site.sd1", "site.s1", "risk_category", "importance_factor",
                "systems.x.system_type", "systems.x.r_factor", "systems.x.omega_0", "systems.x.cd",
                "systems.x.redundancy_factor",
                "systems.y.system_type", "systems.y.r_factor", "systems.y.omega_0", "systems.y.cd",
                "systems.y.redundancy_factor",
            )
        },
    )
    seis_rr.inventory.load_patterns.append(
        ProgramLoadPattern(name="EQX", program_type="Quake", self_weight_multiplier=0.0, sds=1.0, rho=1.3)
    )
    # 1.2 + 0.2*1.0 = 1.4D + 1.3EQX + 1.0L, and 0.9 - 0.2*1.0 = 0.7D +/- 1.3EQX
    for cname, d_f, l_f, e_f in (
        ("S_ADD_POS", 1.4, 1.0, 1.3),
        ("S_ADD_NEG", 1.4, 1.0, -1.3),
        ("S_SUB_POS", 0.7, 0.0, 1.3),
        ("S_SUB_NEG", 0.7, 0.0, -1.3),
    ):
        terms = [
            ProgramCombinationTerm(case_name="DEAD", scale_factor=d_f),
            ProgramCombinationTerm(case_name="SDL", scale_factor=d_f),
            ProgramCombinationTerm(case_name="EQX", scale_factor=e_f),
        ]
        if l_f:
            terms.append(ProgramCombinationTerm(case_name="LIVE", scale_factor=l_f))
        seis_rr.inventory.combinations.append(
            ProgramCombination(name=cname, combo_type="Linear Add", terms=terms)
        )
    f_s_ok, nc_s_ok = check_mc08(seis_proj, seis_rr)
    assert f_s_ok == []
    assert nc_s_ok == []

    # Unstated S_DS and rho -> structure and signs checked, factors in NotChecked (never assumed)
    unst_proj, unst_rr = _clean_3d_project()
    unst_rr.inventory.load_patterns.append(
        ProgramLoadPattern(name="EQX", program_type="Quake", self_weight_multiplier=0.0)
    )
    for cname, d_f, l_f, e_f in (
        ("S_ADD_POS", 1.2, 1.0, 1.0),
        ("S_ADD_NEG", 1.2, 1.0, -1.0),
        ("S_SUB_POS", 0.9, 0.0, 1.0),
        ("S_SUB_NEG", 0.9, 0.0, -1.0),
    ):
        terms = [
            ProgramCombinationTerm(case_name="DEAD", scale_factor=d_f),
            ProgramCombinationTerm(case_name="SDL", scale_factor=d_f),
            ProgramCombinationTerm(case_name="EQX", scale_factor=e_f),
        ]
        if l_f:
            terms.append(ProgramCombinationTerm(case_name="LIVE", scale_factor=l_f))
        unst_rr.inventory.combinations.append(
            ProgramCombination(name=cname, combo_type="Linear Add", terms=terms)
        )
    f_unst, nc_unst = check_mc08(unst_proj, unst_rr)
    assert f_unst == []
    assert len(nc_unst) == 2
    assert any("S_DS" in nc.item for nc in nc_unst)
    assert any("rho" in nc.item for nc in nc_unst)

    # 5. No combinations at all: info ONLY when automatic design combinations is explicitly ON;
    # warning when explicitly OFF, absent, or unstated (never assumed)
    nocombo_proj, nocombo_rr = _clean_3d_project()
    nocombo_rr.inventory.combinations = []
    nocombo_proj.model.load_combinations = []
    nocombo_rr.inventory.design_preferences = ProgramDesignPreferences(
        concrete_code="ACI 318-25",
        concrete_auto_combinations=True,
    )
    f_nc_on, _ = check_mc08(nocombo_proj, nocombo_rr)
    assert len(f_nc_on) == 1
    assert f_nc_on[0].severity == "info"
    assert "design time" in f_nc_on[0].message.lower()

    nocombo_rr.inventory.design_preferences = ProgramDesignPreferences(
        concrete_code="ACI 318-25",
        concrete_auto_combinations=False,
    )
    f_nc_off, _ = check_mc08(nocombo_proj, nocombo_rr)
    assert len(f_nc_off) == 1
    assert f_nc_off[0].severity == "warning"

    nocombo_rr.inventory.design_preferences = ProgramDesignPreferences(
        concrete_code="ACI 318-25",
        concrete_auto_combinations=None,
    )
    f_nc_unstated, _ = check_mc08(nocombo_proj, nocombo_rr)
    assert len(f_nc_unstated) == 1
    assert f_nc_unstated[0].severity == "warning"
    assert "does not state whether that option is on" in f_nc_unstated[0].message

    nocombo_rr.inventory.design_preferences = None
    f_nc_none, _ = check_mc08(nocombo_proj, nocombo_rr)
    assert len(f_nc_none) == 1
    assert f_nc_none[0].severity == "warning"

    # 6. rho from concrete design preferences + conflicting S_DS warning (using seismic pattern's S_DS for factors)
    pref_proj, pref_rr = _clean_3d_project()
    pref_rr.inventory.load_patterns.append(
        ProgramLoadPattern(name="EQX", program_type="Quake", self_weight_multiplier=0.0, sds=1.06)
    )
    pref_rr.inventory.design_preferences = ProgramDesignPreferences(
        concrete_code="ACI 318-25",
        concrete_sds=0.5,
        concrete_rho=1.0,
    )
    # 1.2 + 0.2*1.06 = 1.412, 0.9 - 0.2*1.06 = 0.688; wrong Dead factors trigger factor findings using S_DS=1.06
    for cname, d_f, l_f, e_f in (
        ("S_ADD_POS", 1.2, 1.0, 1.0),
        ("S_ADD_NEG", 1.2, 1.0, -1.0),
        ("S_SUB_POS", 0.9, 0.0, 1.0),
        ("S_SUB_NEG", 0.9, 0.0, -1.0),
    ):
        terms = [
            ProgramCombinationTerm(case_name="DEAD", scale_factor=d_f),
            ProgramCombinationTerm(case_name="SDL", scale_factor=d_f),
            ProgramCombinationTerm(case_name="EQX", scale_factor=e_f),
        ]
        if l_f:
            terms.append(ProgramCombinationTerm(case_name="LIVE", scale_factor=l_f))
        pref_rr.inventory.combinations.append(
            ProgramCombination(name=cname, combo_type="Linear Add", terms=terms)
        )
    f_pref, nc_pref = check_mc08(pref_proj, pref_rr)
    assert not any("rho" in nc.item for nc in nc_pref)
    assert any(
        f.severity == "info"
        and "concrete design preferences (ACI 318-25)" in f.message
        and "rho = 1" in f.message
        for f in f_pref
    )
    assert any(
        f.severity == "warning"
        and "1.06" in f.message
        and "0.5" in f.message
        and "concrete design preferences (ACI 318-25)" in f.message
        for f in f_pref
    )
    factor_warnings = [f for f in f_pref if f.objects]
    assert len(factor_warnings) == 4
    assert any("1.412" in f.message for f in factor_warnings)
    assert any("0.688" in f.message for f in factor_warnings)


# ── MC09 ─────────────────────────────────────────────────────────────────────

def test_mc09_concrete_frames_gross_stiffness_with_lateral_loads():
    # Gravity-only model with gross stiffness -> clean (no finding)
    grav_proj, grav_rr = _clean_3d_project()
    assert check_mc09(grav_proj, grav_rr) == ([], [])

    # Model with lateral load pattern (even if loads were dropped) + gross concrete frames -> warning grouped by section
    lat_proj, lat_rr = _clean_3d_project()
    lat_rr.inventory.load_patterns.append(
        ProgramLoadPattern(name="EQ16", program_type="Quake", self_weight_multiplier=0.0, auto_load="ASCE 7-16")
    )
    lat_rr.dropped_items.append(
        DroppedItem(kind="load", label="Auto seismic pattern EQ16", object_ids=["EQ16"], reason="ASCE 7-16 not imported")
    )
    f_gross, nc_gross = check_mc09(lat_proj, lat_rr)
    assert nc_gross == []
    assert len(f_gross) == 1
    assert f_gross[0].check_id == "MC09"
    assert f_gross[0].severity == "warning"
    assert f_gross[0].clause == "ASCE 7-22 §12.7.3; ACI 318-25 §6.6.3.1.1"
    assert len(f_gross[0].objects) == 8  # all 8 COL frames
    assert all(k == "frame" for k, _ in f_gross[0].objects)

    # Cracked stiffness modifiers applied -> clean
    cracked_proj, cracked_rr = _clean_3d_project()
    cracked_rr.inventory.load_patterns.append(
        ProgramLoadPattern(name="WIND", program_type="Wind", self_weight_multiplier=0.0)
    )
    for el in cracked_proj.model.elements:
        el.stiffness_modifiers = {"I2": 0.7, "I3": 0.7}
    assert check_mc09(cracked_proj, cracked_rr) == ([], [])

    # Non-concrete elastic steel frames -> clean
    steel_proj, steel_rr = _clean_3d_project()
    steel_proj.model.materials = [ElasticMaterial(id="A992", name="Steel", E=200e6, nu=0.3)]
    steel_proj.model.sections[0].material_id = "A992"
    steel_proj.model.shell_sections[0].material_id = "A992"
    steel_rr.inventory.load_patterns.append(
        ProgramLoadPattern(name="WIND", program_type="Wind", self_weight_multiplier=0.0)
    )
    assert check_mc09(steel_proj, steel_rr) == ([], [])


# ── MC10 ─────────────────────────────────────────────────────────────────────

def test_mc10_rigid_diaphragm_eligibility_and_semi_rigid_inventory():
    # 1. Rigid diaphragm on regular 5m x 4m concrete slab (span/depth = 1.25 <= 3) -> clean
    proj, rr = _clean_3d_project()
    proj.model.diaphragms = [Diaphragm(id="D1", node_ids=["5", "6", "7", "8"], axis="Z", rigidity="rigid")]
    rr.inventory.diaphragms = [
        ProgramDiaphragm(name="D1", rigidity="rigid", assigned_to="joints", assignment_count=4)
    ]
    assert check_mc10(proj, rr) == ([], [])

    # 2. Elongated rigid diaphragm (20m x 4m, L/W = 5.0 > 3.0) -> warning
    elong_proj, elong_rr = _clean_3d_project()
    for n in elong_proj.model.nodes:
        if n.x > 1.0:
            n.x = 20.0
    elong_proj.model.diaphragms = [Diaphragm(id="D1", node_ids=["5", "6", "7", "8"], axis="Z", rigidity="rigid")]
    elong_rr.inventory.diaphragms = [
        ProgramDiaphragm(name="D1", rigidity="rigid", assigned_to="joints", assignment_count=4)
    ]
    f_elong, _ = check_mc10(elong_proj, elong_rr)
    assert len(f_elong) == 1
    assert f_elong[0].check_id == "MC10"
    assert f_elong[0].severity == "warning"
    assert f_elong[0].objects == [("diaphragm", "D1")]
    assert "3.0" in f_elong[0].message

    # 3. Semi-rigid diaphragms in inventory only -> 0 findings + NotChecked (check does not apply)
    semi_proj, semi_rr = _clean_3d_project()
    semi_rr.inventory.diaphragms = [
        ProgramDiaphragm(name="D_SEMI", rigidity="semi_rigid", assigned_to="areas", assignment_count=1)
    ]
    f_semi, nc_semi = check_mc10(semi_proj, semi_rr)
    assert f_semi == []
    assert len(nc_semi) == 1
    assert nc_semi[0].item == "MC10 (semi-rigid diaphragms)"
    assert nc_semi[0].objects == [("diaphragm", "D_SEMI")]
    assert "assigned to areas" in nc_semi[0].reason
    assert "does not apply" in nc_semi[0].reason.lower()

    # 4. Rule 8: dropped frame/area with rigid diaphragm -> NotChecked, no false finding
    drop_proj, drop_rr = _clean_3d_project()
    drop_proj.model.diaphragms = [Diaphragm(id="D1", node_ids=["5", "6", "7", "8"], axis="Z", rigidity="rigid")]
    drop_rr.inventory.diaphragms = [
        ProgramDiaphragm(name="D1", rigidity="rigid", assigned_to="joints", assignment_count=4)
    ]
    drop_rr.dropped_items.append(DroppedItem(kind="frame", label="Frame B1", object_ids=["B1"], reason="dropped"))
    f_drp, nc_drp = check_mc10(drop_proj, drop_rr)
    assert f_drp == []
    assert len(nc_drp) == 1 and nc_drp[0].item == "MC10"


def test_mc01_uses_structured_validation_issues_without_parsing():
    from struct_core import ObjectGroup

    proj, rr = _clean_3d_project()
    proj.model.shell_elements.append(
        ShellElement(id="S_BAD", node_ids=["5", "6", "MISSING_NODE"], section_id="SLAB")
    )
    proj.model.groups.append(ObjectGroup(id="G_BAD", element_ids=["C1", "MISSING_EL"]))
    findings, _ = check_mc01(proj, rr)
    assert any(
        f.check_id == "MC01" and ("area", "S_BAD") in f.objects and ("joint", "MISSING_NODE") in f.objects
        for f in findings
    )
    assert any(
        f.check_id == "MC01" and ("group", "G_BAD") in f.objects and ("frame", "MISSING_EL") in f.objects
        for f in findings
    )


def test_run_checks_reports_unclassified_dropped_table():
    proj, rr = _clean_3d_project()
    clean_nc = run_checks(proj, rr).not_checked
    assert not any("unclassified" in nc.item.lower() or "not classified" in nc.reason.lower() for nc in clean_nc)

    rr.dropped_items.append(
        DroppedItem(
            kind="unclassified",
            label="CUSTOM MYSTERY TABLE",
            object_ids=[],
            reason="TABLE CUSTOM MYSTERY TABLE (3 rows) was not imported",
        )
    )
    report = run_checks(proj, rr)
    unclassified_nc = [nc for nc in report.not_checked if "CUSTOM MYSTERY TABLE" in nc.item]
    assert len(unclassified_nc) == 1
    assert "not read and is not classified" in unclassified_nc[0].reason
    assert "may miss data it holds" in unclassified_nc[0].reason
