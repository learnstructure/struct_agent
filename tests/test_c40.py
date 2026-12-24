"""C40 (D26): ``split_section``, the design summary per section, and one governing item in every summary."""

import json

import pytest

from struct_agent import (
    apply_gravity_loads, create_frame_model, generate_load_combinations, inspect_design_results, modify_project, run_analysis,
    run_design, split_section,
)
from struct_agent.llm.prompts import build_system_prompt
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.mcp_server.output import OUTPUT_LIMIT, encode_tool_result, summarize
from struct_agent.tools.design import SECTION_COLUMNS, governing_frame_summary, section_rows
from struct_agent.tools.model_state import is_current
from struct_agent.tools.section_split import SPLIT_WAYS, plan_section_split
from struct_core import (
    AppliedDefault, BeamElement, CodeCheckResult, DesignResult, ElementDesignResult, Remedy, SectionDesignResult,
)
from struct_link import read_project, write_model


def _ok(result):
    assert result.ok, result.error
    return result


@pytest.fixture(scope="module")
def frame():
    """Two bays of 6 m along x, one of 5 m along y, two stories: 12 columns COL and 14 beams BEAM."""
    project = _ok(create_frame_model(fc=30000, bays_x=2, bays_y=1, bay_width_x=6, bay_width_y=5, num_stories=2, story_height=3.5,
                                     dimension="3d", slab_type="concrete_slab")).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=4.0))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    return project


@pytest.fixture
def project(frame):
    return frame.model_copy(deep=True)


def _sections(project):
    used = {}
    for element in project.model.elements:
        used.setdefault(str(element.section_id), []).append(str(element.id))
    return used


# --- Part A: the split -------------------------------------------------------------------------------------------------

def test_a_split_by_story_copies_the_section_with_every_property(project):
    column = next(s for s in project.model.sections if s.id == "COL")
    column.stiffness_modifiers = {"I2": 0.55, "I3": 0.6}
    column.cover = 0.05
    before = {str(e.id): e.model_dump(exclude={"section_id"}) for e in project.model.elements}
    records = [d for d in project.defaults_applied if (d.applies_to or "").split(".")[0] == "COL"]
    assert records
    data = _ok(split_section(project, section_id="COL", by="story")).data
    assert [(s["section_id"], len(s["element_ids"])) for s in data["new_sections"]] == [("COL_Story1", 6), ("COL_Story2", 6)]
    assert data["old_section"] == {"removed": True, "element_ids": []}
    used = _sections(project)
    for new in data["new_sections"]:
        copy = next(s for s in project.model.sections if s.id == new["section_id"])
        assert copy.model_dump(exclude={"id"}) == column.model_dump(exclude={"id"})
        assert used[new["section_id"]] == new["element_ids"]
        of_copy = [d for d in project.defaults_applied if (d.applies_to or "").split(".")[0] == new["section_id"]]
        assert [d.model_dump(exclude={"applies_to"}) for d in of_copy] == [d.model_dump(exclude={"applies_to"}) for d in records]
    assert "COL" not in {s.id for s in project.model.sections}
    assert not [d for d in project.defaults_applied if (d.applies_to or "").split(".")[0] == "COL"]
    assert before == {str(e.id): e.model_dump(exclude={"section_id"}) for e in project.model.elements}


def test_the_records_of_the_dimensions_of_a_section_are_copied(project):
    project.defaults_applied = [AppliedDefault(name=n, value=0.45, unit="m", source="x", applies_to=to)
                                for n, to in (("a", "COL"), ("b", "COL.col_b"), ("c", "COLUMN"), ("d", None))]
    _ok(split_section(project, section_id="COL", by="members", element_ids=["C_1_1_1"], new_section_id="CORNER"))
    assert [d.applies_to for d in project.defaults_applied] == ["COL", "COL.col_b", "COLUMN", None, "CORNER", "CORNER.col_b"]


@pytest.mark.parametrize("stories, names, kept", [
    ([["Story1", "Story2"], ["Story3"]], ["COL_Story1-Story2", "COL_Story3"], 0),
    ([["Story3", "Story2"]], ["COL_Story2-Story3"], 2),      # in order of height; Story1 keeps the old section
])
def test_a_split_by_groups_of_stories(stories, names, kept):
    project = _ok(create_frame_model(fc=30000, bays_x=1, bay_width_x=6, num_stories=3, story_height=3.5,
                                     dimension="2d")).data["project"]
    data = _ok(split_section(project, section_id="COL", by="story", stories=stories)).data
    assert [s["section_id"] for s in data["new_sections"]] == names
    assert len(data["old_section"]["element_ids"]) == kept and data["old_section"]["removed"] is (kept == 0)
    assert {s.id for s in project.model.sections} == {"BEAM", *names, *(["COL"] if kept else [])}


def test_a_split_by_beam_line_gives_no_line_a_step(project):
    data = _ok(split_section(project, section_id="BEAM", by="beam_line")).data
    lines = data["new_sections"]
    assert [s["section_id"] for s in lines] == [f"BEAM_L{n}" for n in range(1, 11)]
    assert sorted(len(s["element_ids"]) for s in lines) == [1] * 6 + [2] * 4
    nodes = {n.id: n for n in project.model.nodes}
    beams = {str(e.id): e for e in project.model.elements}
    for line in lines:   # both beams of a line along x share y and z
        ends = [nodes[n] for i in line["element_ids"] for n in (beams[i].start_node, beams[i].end_node)]
        assert len({n.z for n in ends}) == 1 and 1 in (len({n.x for n in ends}), len({n.y for n in ends}))
    assert data["beam_lines_with_several_sections"] == []


def test_a_split_by_members_names_the_beam_lines_that_get_two_sections(project):
    data = _ok(split_section(project, section_id="BEAM", by="members", element_ids=["BX_1_1_1", "BY_1_1_1"],
                             new_section_id="EDGE")).data
    assert data["new_sections"] == [{"section_id": "EDGE", "element_ids": ["BX_1_1_1", "BY_1_1_1"]}]
    assert len(data["old_section"]["element_ids"]) == 12 and not data["old_section"]["removed"]
    assert data["beam_lines_with_several_sections"] == [{"element_ids": ["BX_1_1_1", "BX_2_1_1"], "section_ids": ["EDGE", "BEAM"]}]
    assert "step in depth" in data["note"]


REFUSALS = [
    (dict(section_id="X", by="story"), "no section 'X'"),
    (dict(section_id="COL", by="story", stories=[["Story1"], ["Story9"]]), "no story"),
    (dict(section_id="COL", by="story", stories=[["Story1"], ["Story1", "Story2"]]), "in two lists"),
    (dict(section_id="COL", by="story", stories=[["Story1", "Story2"]]), "only one group"),
    (dict(section_id="COL", by="story", stories=[["Base"], ["Story1"]]), "No member of section 'COL'"),
    (dict(section_id="COL", by="story", stories=[]), "only one group"),
    (dict(section_id="COL", by="beam_line"), "not beams"),
    (dict(section_id="COL", by="members", element_ids=["C_1_1_1", "NOPE"], new_section_id="N"), "no member"),
    (dict(section_id="COL", by="members", element_ids=["BX_1_1_1"], new_section_id="N"), "do not use section"),
    (dict(section_id="COL", by="members", element_ids=["C_1_1_1"], new_section_id="BEAM"), "already has section"),
    (dict(section_id="COL", by="members", element_ids=["C_1_1_1"]), "new_section_id"),
    (dict(section_id="COL", by="members", element_ids=[], new_section_id="N"), "element_ids"),
    (dict(section_id="COL", by="story", element_ids=["C_1_1_1"]), "belong to by='members'"),
    (dict(section_id="COL", by="beam_line", stories=[["Story1"]]), "belongs to by='story'"),
    (dict(section_id="COL", by="floor"), "by must be one of"),
]


@pytest.mark.parametrize("arguments, message", REFUSALS)
def test_a_refused_split_changes_nothing(project, arguments, message):
    before = project.model_dump_json()
    result = split_section(project, **arguments)
    assert not result.ok and message in result.error.message
    assert project.model_dump_json() == before


def test_a_split_into_one_group_or_onto_an_existing_name_or_without_a_story_is_refused(project):
    everyone = _sections(project)["COL"]
    _ok(split_section(project, section_id="COL", by="members", element_ids=everyone[:1], new_section_id="COL_Story2"))
    frame = project.model_copy(deep=True)
    for arguments, message in ((dict(by="members", element_ids=everyone[1:], new_section_id="N"), "only one group"),
                               (dict(by="story"), "already has section(s) ['COL_Story2']")):
        before = project.model_dump_json()
        result = split_section(project, section_id="COL", **arguments)
        assert not result.ok and message in result.error.message and project.model_dump_json() == before
    from struct_agent.tools import section_split
    original = section_split.member_index
    section_split.member_index = lambda p, ids: {i: ("column", "Unassigned" if i == ids[0] else "Story1") for i in ids}
    try:
        before = frame.model_dump_json()
        result = split_section(frame, section_id="COL", by="story")
    finally:
        section_split.member_index = original
    assert not result.ok and "belong to no story" in result.error.message and frame.model_dump_json() == before


def test_the_plan_is_what_the_tool_does_and_changes_nothing(project):
    before = project.model_dump_json()
    plan = plan_section_split(project, section_id="COL", by="story")
    assert project.model_dump_json() == before
    data = _ok(split_section(project, section_id="COL", by="story")).data
    assert data["new_sections"] == [{"section_id": g.section_id, "element_ids": list(g.element_ids)} for g in plan.new_sections]


def test_a_split_makes_the_results_stale_and_changes_no_ratio(project):
    _ok(run_analysis(project))
    _ok(run_design(project, design_case_id="D"))
    before = {i: r.governing_dcr for i, r in project.design_results["D"].element_results.items()}
    _ok(split_section(project, section_id="COL", by="story"))
    assert not any(is_current(project, r) for r in project.analysis_results.values())
    _ok(run_analysis(project))
    _ok(run_design(project, design_case_id="D"))
    assert {i: r.governing_dcr for i, r in project.design_results["D"].element_results.items()} == pytest.approx(before, rel=1e-12)
    # A resize of one section leaves the other
    size = next(s for s in project.model.sections if s.id == "COL_Story2").h
    _ok(modify_project(project, sections=[{"id": "COL_Story1", "b": 0.6, "h": 0.6}]))
    assert {s.id: s.h for s in project.model.sections if s.id != "BEAM"} == {"COL_Story1": 0.6, "COL_Story2": size}


@pytest.mark.parametrize("suffix", [".s2k", ".e2k"])
def test_a_split_model_is_the_same_after_a_text_exchange(project, tmp_path, suffix):
    _ok(split_section(project, section_id="COL", by="story"))
    _ok(split_section(project, section_id="BEAM", by="beam_line"))
    path = tmp_path / f"split{suffix}"
    write_model(project, str(path))
    back = read_project(str(path))
    assert _sections(back) == _sections(project)
    for section in project.model.sections:
        other = next(s for s in back.model.sections if s.id == section.id)
        assert (other.b, other.h) == pytest.approx((section.b, section.h))


# --- Part B: the summary per section ---------------------------------------------------------------------------------------

REMEDY = Remedy(action="a", target="column", direction="increase", clause="ACI 318-25 §22.4",
                summary="Increase column section or increase longitudinal reinforcement.")


def _member(name, dcr, kind="column", state="axial_flexure"):
    return ElementDesignResult(element_id=name, member_type=kind, governing_dcr=dcr, governing_limit_state=state,
                               passed=dcr <= 1.0, remedy=None if dcr <= 1.0 else REMEDY)


def test_the_rows_put_failing_sections_first(project):
    results = {n: _member(n, d) for n, d in (("A1", 0.99), ("A2", 0.2), ("B1", 0.5), ("B2", 1.3), ("B3", 1.1), ("C1", 0.4))}
    design = DesignResult(element_results=results)
    design.section_results = [SectionDesignResult.of(s, {i: r for i, r in results.items() if i[0] == s}) for s in "CAB"]
    rows = [dict(zip(SECTION_COLUMNS, r)) for r in section_rows(design)]
    assert [(r["section_id"], r["n_members"], r["n_failing"], r["passed"]) for r in rows] == [
        ("B", 3, 2, False), ("A", 2, 0, True), ("C", 1, 0, True)]
    assert (rows[0]["failing_members"], rows[0]["governing_member_id"], rows[0]["remedy"]) == (["B2", "B3"], "B2", REMEDY.summary)
    assert rows[1]["remedy"] is None


def test_both_design_tools_return_the_rows_of_the_result(project):
    _ok(run_analysis(project))
    run = _ok(run_design(project, design_case_id="D")).data
    inspected = _ok(inspect_design_results(project, "D")).data
    design = project.design_results["D"]
    assert run["section_results"] == inspected["section_results"] == section_rows(design)
    assert run["section_columns"] == list(SECTION_COLUMNS)
    assert {s.section_id: len(s.element_ids) for s in design.section_results} == {"COL": 12, "BEAM": 14}
    assert not {m for s in design.section_results for m in s.element_ids} & {
        i for i, r in design.element_results.items() if r.member_type == "footing"}


def test_fifty_members_in_twenty_sections_stay_within_the_limit_of_a_tool_result():
    """62 members in 20 sections: the summary is less than a tenth of the limit, also where every member fails."""
    project = _ok(create_frame_model(fc=30000, bays_x=4, bay_width_x=6, num_stories=7, story_height=3.5, dimension="2d",
                                     beam_b=0.3, beam_h=0.5, col_b=0.6, col_h=0.6)).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=4.0, tributary_width=5.0))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    _ok(split_section(project, section_id="COL", by="story"))
    _ok(split_section(project, section_id="BEAM", by="story"))
    for story in (1, 2, 3, 4, 5, 6):
        _ok(split_section(project, section_id=f"COL_Story{story}", by="members", element_ids=[f"C_1_{story}"],
                          new_section_id=f"EDGE_Story{story}"))
    assert len(project.model.sections) == 20 and len(project.model.elements) == 63
    _ok(run_analysis(project))
    result = _ok(run_design(project, design_case_id="D"))
    design = project.design_results["D"]
    text = encode_tool_result(result, [])[1]
    assert len(text) < OUTPUT_LIMIT
    # The members make the inspection larger than the limit: the summary that replaces it keeps the rows of the sections
    inspected, text = encode_tool_result(_ok(inspect_design_results(project, "D")), [])
    summary = summarize("inspect_design_results", inspected, len(text), "full.json")
    assert json.dumps(section_rows(design)) in json.dumps(summary)
    for member in design.element_results.values():
        member.passed, member.remedy = False, REMEDY
    design.section_results = [SectionDesignResult.of(s.section_id, {i: design.element_results[i] for i in s.element_ids})
                              for s in design.section_results]
    assert len(design.section_results) == 20
    assert len(json.dumps(section_rows(design))) < OUTPUT_LIMIT / 5


# --- One governing item ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("members, expected", [
    ([_member("C", 0.95), _member("F1", 0.99, "footing", "footing_bearing")], ("C", "column", 0.95, "axial_flexure", True)),
    ([_member("C", 0.95), _member("F1", 1.04, "footing", "footing_bearing")], ("F1", "footing", 1.04, "footing_bearing", False)),
    ([_member("F1", 0.99, "footing", "footing_bearing")], ("F1", "footing", 0.99, "footing_bearing", True)),
])
def test_the_summary_of_the_tools_is_the_governing_item_of_the_result(members, expected):
    design = DesignResult(element_results={m.element_id: m for m in members})
    summary = governing_frame_summary(design)
    assert tuple(summary[k] for k in ("governing_member_id", "governing_member_type", "governing_dcr", "governing_limit_state",
                                      "passed")) == expected
    assert (design.governing_dcr, design.governing_limit_state, design.passed) == expected[2:]


def test_a_failing_check_without_a_ratio_names_its_own_limit_state():
    check = CodeCheckResult(clause="ASCE 7-22 §12.2.1", limit_state="system_not_permitted", demand=0, capacity=0, dcr=None,
                            passed=False, remedy=REMEDY)
    design = DesignResult(element_results={"C": _member("C", 0.9)}, system_checks=[check])
    summary = governing_frame_summary(design)
    assert (summary["governing_member_type"], summary["governing_limit_state"], summary["passed"]) == (
        "frame", "system_not_permitted", False)
    assert summary["governing_remedy"] == REMEDY.model_dump() and design.governing_limit_state == "system_not_permitted"


# --- Schemas and prompt -----------------------------------------------------------------------------------------------------------

def test_the_tool_and_the_prompt_leave_the_split_to_the_user():
    schema = next(s["function"] for s in ENGINEERING_TOOL_SCHEMAS if s["function"]["name"] == "split_section")
    assert schema["parameters"]["properties"]["by"]["enum"] == list(SPLIT_WAYS)
    assert "asked for the split or agreed" in schema["description"]
    prompt = build_system_prompt()
    assert "propose `split_section`" in prompt and "not every section" in prompt and "`section_results`" in prompt
    assert "split_section" not in build_system_prompt(allow_resizing=False)
