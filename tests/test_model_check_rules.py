"""
Unit tests for deterministic model checks MC01–MC06 and CHECK_REGISTRY (MODEL_CHECK_PLAN.md §4, M2).
"""

from __future__ import annotations

import pytest

from struct_core import (
    AppliedDefault,
    BeamElement,
    ConcreteMaterial,
    Diaphragm,
    DistributedLoad,
    LoadCase,
    LoadCaseFactor,
    LoadCombination,
    MassSource,
    MassSourceFactor,
    ModelReadReport,
    NodalMass,
    Node,
    ProgramAnalysisCase,
    ProgramInventory,
    ProgramLoadPattern,
    ProgramMassSource,
    ProgramMassSourceLoad,
    ProgramObjectLabel,
    Project,
    RectangularSection,
    ResponseSpectrumAnalysis,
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
    load_cases = [
        LoadCase(id="DEAD", load_type="dead", include_self_weight=True),
        LoadCase(
            id="SDL",
            load_type="super_dead",
            shell_loads=[ShellLoad(element_ids=["S1"], pressure=-2.0, direction="z")],
        ),
        LoadCase(
            id="LIVE",
            load_type="live",
            shell_loads=[ShellLoad(element_ids=["S1"], pressure=-3.0, direction="z")],
        ),
    ]
    model = StructuralModel(
        dimension="3D",
        vertical_axis="Z",
        units=units,
        nodes=nodes,
        elements=elements,
        materials=[mat],
        sections=[sec],
        shell_elements=shells,
        shell_sections=[sh_sec],
        supports=supports,
        load_cases=load_cases,
        mass_source=MassSource(
            id="MS1",
            include_element_mass=True,
            include_added_mass=True,
            factors=[MassSourceFactor(load_case_id="SDL", factor=1.0)],
        ),
    )
    project = Project(units=units, model=model)
    inventory = ProgramInventory(
        load_patterns=[
            ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0),
            ProgramLoadPattern(name="SDL", program_type="Super Dead", self_weight_multiplier=0.0),
            ProgramLoadPattern(name="LIVE", program_type="Live", self_weight_multiplier=0.0),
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
    assert list(CHECK_REGISTRY.keys()) == ["MC01", "MC02", "MC03", "MC04", "MC05", "MC06"]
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
    assert len(applied) == 1
    assert applied[0].name == "coincident_tolerance"
    assert applied[0].value == pytest.approx(0.001)
    assert applied[0].unit == "m"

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
    proj.model.analysis_cases.append(
        ResponseSpectrumAnalysis(id="RSx", direction="X", sds=0.8, sd1=0.4, scale_factor=9.81)
    )
    proj.model.load_combinations.append(
        LoadCombination(
            id="C_RSA",
            factors=[LoadCaseFactor(load_case_id="DEAD", factor=1.2), LoadCaseFactor(load_case_id="RSx", factor=1.0)],
        )
    )
    # Combination referencing a dropped RSA case that still exists in inventory
    rr.inventory.analysis_cases.append(ProgramAnalysisCase(name="RSy", case_type="LinRespSpec"))
    rr.dropped_items.append("RSA case RSy")
    proj.model.load_combinations.append(
        LoadCombination(
            id="C_DROPPED",
            factors=[LoadCaseFactor(load_case_id="DEAD", factor=1.2), LoadCaseFactor(load_case_id="RSy", factor=1.0)],
        )
    )
    findings, not_checked = check_mc01(proj, rr)
    assert findings == []
    assert any("RSy" in nc.reason for nc in not_checked)
    assert any("dropped item" in nc.reason.lower() for nc in not_checked)

    # All joints dropped -> not checked
    empty_proj = Project(units="kN, m", model=StructuralModel(dimension="3D", vertical_axis="Z", units="kN, m"))
    empty_rr = ModelReadReport(program="SAP2000", units="kN, m", dropped_items=["JOINT COORDINATES"])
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

    # Labels are NOT formatted into the finding message
    in_rr.object_labels["joint"] = {"5": ProgramObjectLabel(label="J5_LABEL", story="Story1")}
    in_findings_lbl, _ = check_mc02(in_proj, in_rr)
    assert "J5_LABEL" not in in_findings_lbl[0].message

    # Rule 8: dropped frames/areas -> NotChecked, no finding
    in_rr_drop = in_rr.model_copy(update={"dropped_items": ["Area S1"]})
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
    mesh_rr.dropped_items.append("Frame auto-meshing")
    f_mesh, nc_mesh = check_mc03(mesh_proj, mesh_rr)
    assert f_mesh == []
    assert len(nc_mesh) == 1
    assert nc_mesh[0].item == "MC03 (joint MID)"
    assert "B1" in nc_mesh[0].reason

    # Same joint when AtJoints(MID) is reported in messages -> treated as connected (0 findings, 0 NotChecked)
    mesh_rr.messages.append("ETABS auto-meshing subdivides 1 frame(s) (B1 (AtJoints(MID))).")
    f_at, nc_at = check_mc03(mesh_proj, mesh_rr)
    assert f_at == []
    assert nc_at == []

    # Joint on auto-meshed shell interior when area auto-meshing was dropped -> NotChecked, NOT a finding
    sh_proj, sh_rr = _clean_3d_project()
    sh_proj.model.nodes.append(Node(id="SLAB_MID", x=2.5, y=2.0, z=3.5))
    sh_rr.dropped_items.append("Area auto-meshing")
    f_sh, nc_sh = check_mc03(sh_proj, sh_rr)
    assert f_sh == []
    assert len(nc_sh) == 1
    assert nc_sh[0].item == "MC03 (joint SLAB_MID)"
    assert "S1" in nc_sh[0].reason

    # Without auto-mesh dropped, a mid-span joint with no element/support/mass IS flagged
    no_mesh_proj, no_mesh_rr = _clean_3d_project()
    no_mesh_proj.model.nodes.append(Node(id="MID", x=2.5, y=0.0, z=3.5))
    f_plain, _ = check_mc03(no_mesh_proj, no_mesh_rr)
    assert len(f_plain) == 1 and f_plain[0].objects == [("joint", "MID")]

    # Dropped point restraint or frame -> whole MC03 NotChecked
    drop_rr = rr.model_copy(update={"dropped_items": ["Restraint 99"]})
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
    ux_rr.dropped_items.append("Restraint 1")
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
    none_rr.dropped_items.append("Load pattern DEAD2")
    f_drop, nc_drop = check_mc05(none_proj, none_rr)
    assert f_drop == []
    assert len(nc_drop) == 1 and nc_drop[0].item == "MC05"


# ── MC06 ─────────────────────────────────────────────────────────────────────

def test_mc06_mass_source_inventory_and_asce_7_22_rules():
    clean_proj, clean_rr = _clean_3d_project()
    assert check_mc06(clean_proj, clean_rr) == ([], [])

    # 1. Double-counted self-mass: inventory include_elements=True + DEAD (sw=1) in loads -> error
    #    (even though mapped model.mass_source might not list DEAD)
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

    # 4. Ordinary floor Live load included at 0.25 -> warning (ASCE 7-22 §12.7.2 Item 1)
    live_proj, live_rr = _clean_3d_project()
    live_rr.inventory.mass_sources[0].loads.append(ProgramMassSourceLoad(load_pattern="LIVE", multiplier=0.25))
    f_live, _ = check_mc06(live_proj, live_rr)
    assert len(f_live) == 1
    assert f_live[0].severity == "warning"
    assert f_live[0].clause == "ASCE 7-22 §12.7.2 Item 1"
    assert f_live[0].objects == [("mass_source", "MS1"), ("load_pattern", "LIVE")]

    # 5. Storage Live load carrying loads: omitted -> warning; included at 0.25 -> clean
    st_proj, st_rr = _clean_3d_project()
    st_proj.model.load_cases.append(
        LoadCase(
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
    drop_ms_rr.dropped_items.append("Mass source MS1")
    f_dms, nc_dms = check_mc06(drop_ms_proj, drop_ms_rr)
    assert f_dms == []
    assert len(nc_dms) == 1 and nc_dms[0].item == "MC06"

    # Empty dead pattern when area loads were dropped -> NotChecked for that pattern, not a finding
    drop_ld_proj, drop_ld_rr = _clean_3d_project()
    drop_ld_proj.model.load_cases[1].shell_loads = []
    drop_ld_rr.inventory.mass_sources[0].loads = []
    drop_ld_rr.dropped_items.append("1 area load(s) on unimported areas")
    f_dld, nc_dld = check_mc06(drop_ld_proj, drop_ld_rr)
    assert f_dld == []
    assert any("SDL" in nc.item for nc in nc_dld)
