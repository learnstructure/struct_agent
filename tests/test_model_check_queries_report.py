"""
Offline unit tests for read-only model queries (queries.py) and Markdown/HTML reports (report.py).
All expected load totals, counts, and properties are computed independently by hand.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from struct_core import (
    UserSpectrumFunction,
    AppliedDefault,
    BeamElement,
    CircularSection,
    ConcreteMaterial,
    Diaphragm,
    DistributedLoad,
    DroppedItem,
    ElementPointLoad,
    LoadPattern,
    CombinationFactor,
    LoadCombination,
    MassSource,
    MassSourceFactor,
    ModelCheckFinding,
    ModelCheckReport,
    ModelReadReport,
    Node,
    PointLoad,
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
    RebarMaterial,
    RectangularSection,
    ResponseSpectrumAnalysis,
    ShellElement,
    ShellLoad,
    ShellSection,
    Story,
    StructuralModel,
    Support,
)
from struct_agent.model_check import (
    STORY_ASSIGNMENT_RULE,
    VALID_TOPICS,
    describe_model_topic,
    query_cases,
    query_combinations,
    query_load_patterns,
    query_mass_source,
    query_materials,
    query_sections,
    query_stories,
    render_html,
    render_markdown,
    run_checks,
    write_report,
)


def _known_two_story_project() -> tuple[Project, ModelReadReport]:
    """
    Two-story 3D frame + slab in kN, m with exact hand-calculable loads and ETABS-style labels:
    - Bay: 6.0 m in X, 4.0 m in Y. Stories: Story1 at Z=3.5 m, Story2 at Z=7.0 m, base_elevation=0.0 m.
    - Concrete C30: unit_weight = 24.0 kN/m^3.
    - Column C40x40 (0.4 x 0.4 m, A=0.16 m^2): 4 cols at Story1 (L=3.5 m), 4 cols at Story2 (L=3.5 m).
      Weight per Story1 column = 24 * 0.16 * 3.5 = 13.44 kN -> 4 cols = 53.76 kN.
      Weight per Story2 column = 13.44 kN -> 4 cols = 53.76 kN.
    - Beam B30x50 (0.3 x 0.5 m, A=0.15 m^2): 4 beams at Story1 (2*6m + 2*4m = 20 m), 4 beams at Story2 (20 m).
      Weight per floor of beams = 24 * 0.15 * 20 = 72.0 kN.
    - Slab S200 (ShellSection thickness 0.20 m): 1 slab 6x4 = 24 m^2 at Story1, 1 slab 24 m^2 at Story2.
      Weight per floor slab = 24 * 0.20 * 24 = 115.2 kN.
    - Total self-weight per story (Story1 = Story2): 53.76 + 72.0 + 115.2 = 240.96 kN -> total FZ = -481.92 kN.
    """
    mat_c = ConcreteMaterial(id="C30", name="Concrete 30", E=25e6, nu=0.2, unit_weight=24.0, fc=30000.0)
    mat_r = RebarMaterial(id="GR60", name="Grade 60", E=2e8, fy=420000.0, fu=620000.0, unit_weight=77.0)
    sec_col = RectangularSection(
        id="C40", name="C40x40", material_id="C30", b=0.40, h=0.40, rebar_material_id="GR60", cover=0.04
    )
    sec_beam = CircularSection(
        id="B_CIRC", name="B_CIRC", material_id="C30", d=0.40, rebar_material_id="GR60", cover=0.04
    )
    # Wait: use rectangular B30x50 for exact hand check 0.30*0.50=0.15 m^2
    sec_beam = RectangularSection(
        id="B30x50", name="B30x50", material_id="C30", b=0.30, h=0.50, rebar_material_id="GR60", cover=0.04
    )
    sec_slab = ShellSection(id="S200", name="Slab 200", material_id="C30", thickness=0.20)

    nodes = [
        Node(id="1", x=0.0, y=0.0, z=0.0),
        Node(id="2", x=6.0, y=0.0, z=0.0),
        Node(id="3", x=6.0, y=4.0, z=0.0),
        Node(id="4", x=0.0, y=4.0, z=0.0),
        Node(id="5", x=0.0, y=0.0, z=3.5),
        Node(id="6", x=6.0, y=0.0, z=3.5),
        Node(id="7", x=6.0, y=4.0, z=3.5),
        Node(id="8", x=0.0, y=4.0, z=3.5),
        Node(id="9", x=0.0, y=0.0, z=7.0),
        Node(id="10", x=6.0, y=0.0, z=7.0),
        Node(id="11", x=6.0, y=4.0, z=7.0),
        Node(id="12", x=0.0, y=4.0, z=7.0),
    ]
    elements = [
        BeamElement(id="101", start_node="1", end_node="5", section_id="C40"),
        BeamElement(id="102", start_node="2", end_node="6", section_id="C40"),
        BeamElement(id="103", start_node="3", end_node="7", section_id="C40"),
        BeamElement(id="104", start_node="4", end_node="8", section_id="C40"),
        BeamElement(id="105", start_node="5", end_node="9", section_id="C40"),
        BeamElement(id="106", start_node="6", end_node="10", section_id="C40"),
        BeamElement(id="107", start_node="7", end_node="11", section_id="C40"),
        BeamElement(id="108", start_node="8", end_node="12", section_id="C40"),
        BeamElement(id="201", start_node="5", end_node="6", section_id="B30x50"),
        BeamElement(id="202", start_node="6", end_node="7", section_id="B30x50"),
        BeamElement(id="203", start_node="7", end_node="8", section_id="B30x50"),
        BeamElement(id="204", start_node="8", end_node="5", section_id="B30x50"),
        BeamElement(id="205", start_node="9", end_node="10", section_id="B30x50"),
        BeamElement(id="206", start_node="10", end_node="11", section_id="B30x50"),
        BeamElement(id="207", start_node="11", end_node="12", section_id="B30x50"),
        BeamElement(id="208", start_node="12", end_node="9", section_id="B30x50"),
    ]
    shells = [
        ShellElement(id="301", node_ids=["5", "6", "7", "8"], section_id="S200"),
        ShellElement(id="302", node_ids=["9", "10", "11", "12"], section_id="S200"),
    ]
    supports = [Support.fixed(nid) for nid in ("1", "2", "3", "4")]
    diaphragms = [
        Diaphragm(id="D1", name="D1", node_ids=["5", "6", "7", "8"], axis="z"),
        Diaphragm(id="D2", name="D2", node_ids=["9", "10", "11", "12"], axis="z"),
    ]

    # Explicit loads for hand verification:
    # - DEAD: self-weight (1.0x) + 1 point load at joint 5 (Story1) Fz=-10 kN
    # - SDL: distributed frame load on beam 201 (L=6m, partial 0.25..0.75 = 3m, wz=-8.0 -> -24.0 kN at Story1)
    #        + trapezoidal frame load on beam 205 (L=6m, full span, wz=-4 to -8 -> avg -6 * 6 = -36.0 kN at Story2)
    #        + shell uniform load -2.5 kN/m2 on slab 301 (24 m2 -> -60.0 kN at Story1)
    #        + frame point load Fz=-12.0 kN on beam 206 at Story2
    # - WINDX: joint loads Fx=+15.0 kN at node 5 (Story1) and Fx=+30.0 kN at node 9 (Story2)
    load_patterns = [
        LoadPattern(
            id="DEAD",
            load_type="dead",
            self_weight_multiplier=1.0,
            point_loads=[PointLoad(node_id="5", fz=-10.0)],
        ),
        LoadPattern(
            id="SDL",
            load_type="super_dead",
            element_loads=[
                DistributedLoad(element_id="201", start=0.25, end=0.75, wz=-8.0),
                DistributedLoad(element_id="205", start=0.0, end=1.0, wz=-4.0, wz_end=-8.0),
            ],
            element_point_loads=[ElementPointLoad(element_id="206", position=0.5, fz=-12.0)],
            shell_loads=[ShellLoad(element_ids=["301"], pressure=-2.5, direction="z")],
        ),
        LoadPattern(
            id="WINDX",
            load_type="wind", direction="x",
            point_loads=[PointLoad(node_id="5", fx=15.0), PointLoad(node_id="9", fx=30.0)],
        ),
    ]
    combos = [
        LoadCombination(
            id="COMB1",
            name="COMB1",
            factors=[CombinationFactor(case_id="DEAD", factor=1.4), CombinationFactor(case_id="SDL", factor=1.4)],
        )
    ]
    ac = ResponseSpectrumAnalysis(
        id="RSX", direction="x", function_id="RSX_FN", spectrum_scale=1.0
    )

    model = StructuralModel(
        response_spectrum_functions=[UserSpectrumFunction(id="RSX_FN", points=[(0.0, 0.8), (2.0, 0.2)],
                                                          damping_ratio=0.05)],
        dimension="3D",
        vertical_axis="z",
        base_elevation=0.0,
        stories=[Story(name="Story1", elevation=3.5), Story(name="Story2", elevation=7.0)],
        nodes=nodes,
        elements=elements,
        materials=[mat_c, mat_r],
        sections=[sec_col, sec_beam],
        shell_elements=shells,
        shell_sections=[sec_slab],
        supports=supports,
        diaphragms=diaphragms,
        load_patterns=load_patterns,
        load_combinations=combos,
        analysis_cases=[ac],
        mass_sources=[MassSource(
            id="MS1",
            include_element_mass=True,
            include_added_mass=True,
            factors=[MassSourceFactor(pattern_id="SDL", factor=1.0)],
        )],
    )
    project = Project(units="kN, m", model=model)

    object_labels = {
        "joint": {str(i): ProgramObjectLabel(label=f"P{i}", story="Base" if i <= 4 else ("Story1" if i <= 8 else "Story2"), unique_name=str(i)) for i in range(1, 13)},
        "frame": {
            **{str(100 + i): ProgramObjectLabel(label=f"C{i}", story="Story1" if i <= 4 else "Story2", unique_name=str(100 + i)) for i in range(1, 9)},
            **{str(200 + i): ProgramObjectLabel(label=f"B{i}", story="Story1" if i <= 4 else "Story2", unique_name=str(200 + i)) for i in range(1, 9)},
        },
        "area": {
            "301": ProgramObjectLabel(label="F1", story="Story1", unique_name="301"),
            "302": ProgramObjectLabel(label="F2", story="Story2", unique_name="302"),
        },
    }
    inventory = ProgramInventory(
        load_patterns=[
            ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0),
            ProgramLoadPattern(name="SDL", program_type="Super Dead", self_weight_multiplier=0.0),
            ProgramLoadPattern(name="WINDX", program_type="Wind", self_weight_multiplier=0.0),
            ProgramLoadPattern(name="EQ16", program_type="Quake", self_weight_multiplier=0.0, auto_load="ASCE 7-16"),
        ],
        analysis_cases=[
            ProgramAnalysisCase(name="RSX", case_type="Response Spectrum", rsa_function="ASCE722", rsa_function_type="ASCE 7-22", sds=0.8),
            ProgramAnalysisCase(name="RS16", case_type="Response Spectrum", rsa_function="ASCE716", rsa_function_type="ASCE716"),
        ],
        combinations=[
            ProgramCombination(
                name="COMB1",
                combo_type="Linear Add",
                terms=[ProgramCombinationTerm(case_name="DEAD", scale_factor=1.4), ProgramCombinationTerm(case_name="SDL", scale_factor=1.4)],
            )
        ],
        mass_sources=[
            ProgramMassSource(
                name="MS1",
                include_elements=False,
                include_added_mass=True,
                include_loads=True,
                is_default=True,
                loads=[ProgramMassSourceLoad(load_pattern="DEAD", multiplier=1.0), ProgramMassSourceLoad(load_pattern="SDL", multiplier=1.0)],
            )
        ],
        diaphragms=[
            ProgramDiaphragm(name="D1", rigidity="rigid", assigned_to="joints", assignment_count=4),
            ProgramDiaphragm(name="D2", rigidity="rigid", assigned_to="joints", assignment_count=4),
        ],
        design_preferences=ProgramDesignPreferences(concrete_code="ACI 318-25", concrete_auto_combinations=False),
    )
    rr = ModelReadReport(
        program="ETABS",
        version="23.3.2",
        model_file="known_two_story.EDB",
        units="kN, m, s, kg, °C",
        read_time="2026-11-29T00:00:00+00:00",
        dropped_items=[
            DroppedItem(
                kind="load",
                label="Auto seismic pattern EQ16",
                object_ids=["EQ16"],
                reason="ASCE 7-16 auto seismic loads are not computed.",
            ),
            DroppedItem(
                kind="analysis_case",
                label="RSA case RS16",
                object_ids=["RS16"],
                reason="ASCE 7-16 RSA function is not supported.",
            ),
        ],
        object_labels=object_labels,
        inventory=inventory,
    )
    return project, rr


def test_query_sections_and_materials_and_stories():
    project, rr = _known_two_story_project()

    sec_res = query_sections(project, rr)
    assert sec_res["story_assignment_rule"] == STORY_ASSIGNMENT_RULE
    by_id = {s["id"]: s for s in sec_res["sections"]}
    assert by_id["C40"]["count_by_story"] == {"Story1": 4, "Story2": 4}
    assert by_id["C40"]["objects_by_story"]["Story1"][0] == "C1 at Story1 (unique name 101)"
    assert by_id["B30x50"]["count_by_story"] == {"Story1": 4, "Story2": 4}
    assert by_id["S200"]["count_by_story"] == {"Story1": 1, "Story2": 1}
    assert by_id["S200"]["objects_by_story"]["Story2"] == ["F2 at Story2 (unique name 302)"]

    mat_res = query_materials(project, rr)
    mats = {m["id"]: m for m in mat_res["materials"]}
    assert mats["C30"]["used_by_frame_sections"] == ["C40", "B30x50"]
    assert mats["C30"]["used_by_shell_sections"] == ["S200"]
    assert mats["C30"]["object_count"] == 18

    st_res = query_stories(project, rr)
    levels = {lvl["name"]: lvl for lvl in st_res["levels"]}
    assert levels["Base"]["elevation"] == pytest.approx(0.0)
    assert levels["Base"]["joint_count"] == 4
    assert levels["Story1"]["height"] == pytest.approx(3.5)
    assert levels["Story1"]["frame_count"] == 8
    assert levels["Story1"]["area_count"] == 1
    assert levels["Story1"]["diaphragms"] == ["D1"]
    assert levels["Story2"]["height"] == pytest.approx(3.5)


def test_query_load_patterns_matches_hand_calculations():
    project, rr = _known_two_story_project()
    lp_res = query_load_patterns(project, rr)
    assert lp_res["force_unit"] == "kN"
    assert lp_res["story_assignment_rule"] == STORY_ASSIGNMENT_RULE

    by_name = {p["name"]: p for p in lp_res["load_patterns"]}

    # DEAD: Story1 SW = -240.96 + point load -10.0 = -250.96; Story2 SW = -240.96; total = -491.92
    dead = by_name["DEAD"]
    assert dead["imported"] is True
    assert dead["totals_by_story"]["Story1"]["FZ"] == pytest.approx(-250.96)
    assert dead["totals_by_story"]["Story2"]["FZ"] == pytest.approx(-240.96)
    assert dead["totals_global"]["FZ"] == pytest.approx(-491.92)
    assert dead["self_weight_totals_global"]["FZ"] == pytest.approx(-481.92)
    assert dead["explicit_totals_global"]["FZ"] == pytest.approx(-10.0)

    # SDL: Story1 = -24.0 (frame dist) - 60.0 (shell) = -84.0; Story2 = -36.0 (trap) - 12.0 (pt) = -48.0; total = -132.0
    sdl = by_name["SDL"]
    assert sdl["imported"] is True
    assert sdl["totals_by_story"]["Story1"]["FZ"] == pytest.approx(-84.0)
    assert sdl["totals_by_story"]["Story2"]["FZ"] == pytest.approx(-48.0)
    assert sdl["totals_global"]["FZ"] == pytest.approx(-132.0)

    # WINDX: Story1 FX = 15.0, Story2 FX = 30.0, total FX = 45.0
    wind = by_name["WINDX"]
    assert wind["totals_by_story"]["Story1"]["FX"] == pytest.approx(15.0)
    assert wind["totals_by_story"]["Story2"]["FX"] == pytest.approx(30.0)
    assert wind["totals_global"]["FX"] == pytest.approx(45.0)

    # EQ16: not imported -> None totals and listed in not_included
    eq16 = by_name["EQ16"]
    assert eq16["imported"] is False
    assert eq16["totals_by_story"] is None
    assert eq16["totals_global"] is None
    assert any("EQ16" in item["item"] for item in lp_res["not_included"])


def test_query_cases_combinations_mass_source_and_dispatcher():
    project, rr = _known_two_story_project()

    cases_res = query_cases(project, rr)
    c_map = {c["name"]: c for c in cases_res["cases"]}
    assert c_map["RSX"]["imported"] is True
    assert c_map["RS16"]["imported"] is False
    assert any("RS16" in x["item"] for x in cases_res["not_included"])

    combo_res = query_combinations(project, rr)
    assert combo_res["combinations"][0]["combo_type"] == "Linear Add"
    assert combo_res["combinations"][0]["expression"] == "1.4*DEAD + 1.4*SDL"
    assert combo_res["design_preferences"]["concrete_auto_combinations"] is False

    ms_res = query_mass_source(project, rr)
    assert ms_res["program_mass_sources"][0]["include_elements"] is False
    assert ms_res["mapped_mass_sources"][0]["include_element_mass"] is True

    for topic in VALID_TOPICS:
        res = describe_model_topic(project, rr, topic)
        assert res["topic"] == topic
    with pytest.raises(ValueError, match="Unknown describe_model topic"):
        describe_model_topic(project, rr, "unknown_topic")


def test_report_markdown_and_self_contained_html(tmp_path: Path):
    project, rr = _known_two_story_project()
    report = ModelCheckReport(
        read_report=rr,
        findings=[
            ModelCheckFinding(
                check_id="MC01",
                severity="error",
                objects=[("frame", "101")],
                clause="Model consistency",
                message="Sample <error> & detail.",
            ),
            ModelCheckFinding(
                check_id="MC09",
                severity="warning",
                objects=[("frame", "201")],
                clause="ASCE 7-22 §12.7.3; ACI 318-25 §6.6.3.1.1",
                message="Concrete beam uses gross stiffness.",
            ),
            ModelCheckFinding(
                check_id="MC08",
                severity="info",
                objects=[],
                clause="ASCE 7-22 §2.3.1",
                message="Advisory note.",
            ),
        ],
        not_checked=run_checks(project, rr).not_checked,
        defaults_applied=[
            AppliedDefault(
                name="coincident_tolerance",
                value=0.001,
                unit="m",
                source="MODEL_CHECK_PLAN.md §8 Q1",
                applies_to="MC02",
            ),
            AppliedDefault(
                name="combination_factor_tolerance",
                value=0.01,
                unit=None,
                source="MODEL_CHECK_PLAN.md §6 M3",
                applies_to="MC08",
            ),
        ],
    )

    md_text = render_markdown(report)
    html_text = render_html(report)

    for text in (md_text, html_text):
        assert "ETABS" in text
        assert "23.3.2" in text
        assert "known_two_story.EDB" in text
        assert "kN, m" in text
        assert "2026-11-29T00:00:00+00:00" in text
        assert "C1 at Story1 (unique name 101)" in text
        assert "B1 at Story1 (unique name 201)" in text
        assert "ASCE 7-22 §12.7.3" in text
        assert "Auto seismic pattern EQ16" in text
        assert "coincident_tolerance" in text
        assert "combination_factor_tolerance" in text
        assert "MC04 (full mechanism check)" in text

    assert html_text.startswith("<!DOCTYPE html>")
    assert "<script" not in html_text.lower()
    assert "http://" not in html_text.lower()
    assert "https://" not in html_text.lower()
    assert "Sample &lt;error&gt; &amp; detail." in html_text

    md_path = write_report(report, tmp_path / "out.md", "markdown")
    html_path = write_report(report, tmp_path / "out.html", "html")
    assert md_path.read_text(encoding="utf-8") == md_text
    assert html_path.read_text(encoding="utf-8") == html_text
    with pytest.raises(ValueError, match="Unsupported report format"):
        write_report(report, tmp_path / "out.pdf", "pdf")


def test_report_states_a_read_of_the_last_save():
    # A live ETABS read of an attached model reads the .$et of the last save; the report header says so. A read of
    # the open model itself (SAP2000, the .e2k file) has no such row.
    _, rr = _known_two_story_project()
    plain = ModelCheckReport(read_report=rr)
    assert all("Saved State" not in text for text in (render_markdown(plain), render_html(plain)))
    saved = rr.model_copy(update={"source_file": r"C:\m\known_two_story.$et",
                                  "source_saved_time": "2026-11-29T09:00:00-08:00"})
    note = ("Read from the model as last saved at 2026-11-29T09:00:00-08:00; changes made after that save are not "
            "included.")
    report = ModelCheckReport(read_report=saved)
    assert f"| Saved State | {note} |" in render_markdown(report)
    assert "Saved State" in render_html(report) and note in render_html(report)


# ── M4b: readability of the report (update_rule.md rule 6) ─────────────────────

_N_FLAGGED = 300


def _flagged_frames_project() -> tuple[Project, ModelReadReport]:
    """ETABS-labeled line of 300 concrete frames with gross stiffness and a wind pattern (MC09 flags all 300), an
    unconnected joint J1 at mid-span of frame B1 and a joint J2 0.5 mm from joint 2 (on the span of frame B2), frame
    auto-meshing dropped (so MC03 lists J1 and J2 as not checked), and ten semi-rigid diaphragms D1-D10 (MC10)."""
    mat = ConcreteMaterial(id="C30", name="C30", E=25e6, nu=0.2, unit_weight=24.0, fc=30000.0)
    sec = RectangularSection(id="B300", name="B300", material_id="C30", b=0.3, h=0.5, cover=0.04)
    nodes = [Node(id=str(i), x=float(i), y=0.0, z=3.0) for i in range(_N_FLAGGED + 1)]
    nodes += [Node(id="J_MID", x=0.5, y=0.0, z=3.0), Node(id="J_DUP", x=1.0005, y=0.0, z=3.0)]
    frames = [
        BeamElement(id=str(1000 + i), start_node=str(i - 1), end_node=str(i), section_id="B300")
        for i in range(1, _N_FLAGGED + 1)
    ]
    model = StructuralModel(
        dimension="3D",
        vertical_axis="z",

        nodes=nodes,
        elements=frames,
        materials=[mat],
        sections=[sec],
        supports=[Support.fixed(str(i)) for i in range(_N_FLAGGED + 1)],
        load_patterns=[LoadPattern(id="WX", load_type="wind", direction="x", point_loads=[PointLoad(node_id="0", fx=1.0)])],
    )
    labels = {
        "joint": {
            **{str(i): ProgramObjectLabel(label=str(i + 1), story="Story1", unique_name=str(i)) for i in range(_N_FLAGGED + 1)},
            "J_MID": ProgramObjectLabel(label="J1", story="Story1", unique_name="J_MID"),
            "J_DUP": ProgramObjectLabel(label="J2", story="Story1", unique_name="J_DUP"),
        },
        "frame": {str(1000 + i): ProgramObjectLabel(label=f"B{i}", story="Story1", unique_name=str(1000 + i)) for i in range(1, _N_FLAGGED + 1)},
    }
    # Inventory order D1, D10, D2, ... D9 (as a program may list them); the report lists them in natural order.
    diaph_names = ["D1", "D10"] + [f"D{i}" for i in range(2, 10)]
    rr = ModelReadReport(
        program="ETABS",
        version="23.3.2",
        model_file="flagged_frames.EDB",
        units="kN, m, s, kg, C",
        read_time="2026-11-29T00:00:00+00:00",
        dropped_items=[
            DroppedItem(
                kind="frame_mesh",
                label="Frame auto-meshing",
                object_ids=[str(1000 + i) for i in range(1, _N_FLAGGED + 1)],
                reason="Frame auto-meshing was not read.",
            )
        ],
        object_labels=labels,
        inventory=ProgramInventory(
            load_patterns=[ProgramLoadPattern(name="WX", program_type="Wind", self_weight_multiplier=0.0)],
            diaphragms=[
                ProgramDiaphragm(name=n, rigidity="semi_rigid", assigned_to="areas", assignment_count=15)
                for n in diaph_names
            ],
        ),
    )
    return Project(units="kN, m", model=model), rr


def _frame_name(i: int) -> str:
    """Hand-written ETABS name of frame B<i> of the fixture (label at story, unique name)."""
    return f"B{i} at Story1 (unique name {1000 + i})"


def _report_messages(report: ModelCheckReport) -> list[str]:
    rr = report.read_report
    texts = [f.message for f in report.findings]
    texts += [t for nc in report.not_checked for t in (nc.item, nc.reason)]
    texts += [t for d in rr.dropped_items for t in (d.label, d.reason)]
    return texts


def test_report_300_flagged_frames_short_lines_and_appendix():
    project, rr = _flagged_frames_project()
    report = run_checks(project, rr)
    mc09 = [f for f in report.findings if f.check_id == "MC09"]
    assert len(mc09) == 1 and len(mc09[0].objects) == _N_FLAGGED

    md_text = render_markdown(report)
    html_text = render_html(report)
    first_ten = ", ".join(_frame_name(i) for i in range(1, 11))
    for text in (md_text, html_text):
        assert max(len(line) for line in text.splitlines()) <= 400
        flat = " ".join(text.split())
        assert f"300 frames: {first_ten} and 290 more" in flat
        assert "Appendix A1" in flat
        # The appendix (after its heading) holds every flagged frame, each name whole on one line
        appendix = text[text.index("Appendix: Full Object Lists"):]
        assert all(_frame_name(i) in appendix for i in range(1, _N_FLAGGED + 1))
    # A cut list names at most OBJECT_LIST_LIMIT (10) objects in the body
    body = md_text[: md_text.index("## Appendix")]
    assert _frame_name(11) not in body


def test_report_messages_use_program_labels_and_no_python_syntax():
    project, rr = _flagged_frames_project()
    report = run_checks(project, rr)
    for text in _report_messages(report):
        assert not any(ch in text for ch in "[]{}"), text
    md_text = render_markdown(report)
    assert not any(ch in md_text for ch in "[]{}")

    # ETABS labels in a finding (MC02) and in not-checked entries (MC03)
    mc02 = [f for f in report.findings if f.check_id == "MC02"]
    assert len(mc02) == 1
    assert mc02[0].message.startswith(
        "Joint 2 at Story1 (unique name 1) and joint J2 at Story1 (unique name J_DUP) are "
    )
    mc03 = {nc.objects[0][1]: nc for nc in report.not_checked if nc.item == "MC03 (joint on a frame span)"}
    assert set(mc03) == {"J_MID", "J_DUP"}
    assert "the span of frame B1 at Story1 (unique name 1001)" in mc03["J_MID"].reason
    flat = " ".join(md_text.split())
    assert "Objects: joint J1 at Story1 (unique name J_MID)" in flat


def test_report_groups_not_checked_entries_with_the_same_reason():
    project, rr = _flagged_frames_project()
    report = run_checks(project, rr)
    semi = [nc for nc in report.not_checked if nc.item == "MC10 (semi-rigid diaphragms)"]
    assert len(semi) == 10  # ten entries in the data ...
    md_text = render_markdown(report)
    html_text = render_html(report)
    d_list = "10 diaphragms: D1, D2, D3, D4, D5, D6, D7, D8, D9, D10"
    for text in (md_text, html_text):
        assert text.count("MC10 (semi-rigid diaphragms)") == 1  # ... one row in the report
        assert d_list in " ".join(text.split())
    assert f"## Not Checked ({len(report.not_checked)} entries in" in md_text


def test_report_findings_order_by_severity_check_and_natural_object_name():
    _project, rr = _known_two_story_project()

    def combo_finding(name: str) -> ModelCheckFinding:
        return ModelCheckFinding(
            check_id="MC08", severity="warning", objects=[("combination", name)], message=f"Combination {name}."
        )

    report = ModelCheckReport(
        read_report=rr,
        findings=[
            ModelCheckFinding(check_id="MC09", severity="warning", objects=[("frame", "201")], message="Gross."),
            combo_finding("UDCON10"),
            ModelCheckFinding(check_id="MC08", severity="info", objects=[], message="Info note."),
            combo_finding("UDCON5"),
            ModelCheckFinding(check_id="MC05", severity="error", objects=[], message="Twice."),
            combo_finding("UDCON9"),
        ],
    )
    expected = ["Twice.", "Combination UDCON5.", "Combination UDCON9.", "Combination UDCON10.", "Gross.", "Info note."]
    for text in (render_markdown(report), render_html(report)):
        positions = [text.index(msg) for msg in expected]
        assert positions == sorted(positions)


def test_report_groups_dropped_items_with_the_same_kind_and_reason():
    _project, rr = _known_two_story_project()
    same = "The combination names an auto seismic pattern that was not imported, so the combination cannot be imported."
    rr = rr.model_copy(
        update={
            "dropped_items": [
                DroppedItem(kind="combination", label=f"Combination {c}", object_ids=[c], reason=same)
                for c in ("UDCON10", "UDCON5", "UDCON9")
            ]
            + [DroppedItem(kind="combination", label="Combination ENV", object_ids=["ENV"], reason="Other reason.")]
        }
    )
    report = ModelCheckReport(read_report=rr)
    for text in (render_markdown(report), render_html(report)):
        flat = " ".join(text.split())
        assert flat.count(same) == 1  # one row for the three combinations ...
        assert "3 dropped combinations" in flat
        assert "3 combinations: UDCON5, UDCON9, UDCON10" in flat  # ... listed in natural order
        assert "Combination ENV" in flat  # a different reason keeps its own row
        assert "Combinations (4 entries in 2 rows)" in flat
