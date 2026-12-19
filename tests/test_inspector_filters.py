"""Filters of the result inspectors (MCP_PLAN.md §2.6 and M2a; tools/result_filters.py).

The frame is the one of §2.6: 3D, 4 x 4 bays, 8 stories, so 5 x 5 x 9 = 225 joints, 25 x 8 = 200 columns,
2 x 4 x 5 x 8 = 320 beams (520 members), and 25 footings under the supports (545 designed members). Before M2a, the
unfiltered results were 64 081 (analysis), 49 900 (design), and 419 570 (detailing) characters of JSON.
"""

from __future__ import annotations

import json

import pytest

from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse
from struct_agent.mcp_server.output import encode_tool_result

LIMIT = 40_000  # characters of serialized JSON per result, MCP_PLAN.md §2.6


class _Idle(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="filters")

    def generate(self, messages, tools=None, temperature=0.0):
        return LLMResponse(content="")

    def generate_stream(self, messages, tools=None, temperature=0.0):
        yield self.generate(messages)


@pytest.fixture(scope="module")
def runner() -> AgentRunner:
    r = AgentRunner(provider=_Idle())
    created = r.apply_tool_call("create_frame_model", {
        "dimension": "3d", "bays_x": 4, "bays_y": 4, "bay_width": 6.0, "num_stories": 8, "story_height": 3.5,
        "fc": 27580.0, "slab_type": "concrete_slab"})
    r.project = created.data["project"]
    for name, args in (("apply_gravity_loads", {"occupancy": "office", "superimposed_dead": 1.5}),
                       ("generate_load_combinations", {}),
                       ("apply_aci_stiffness_modifiers", {"mode": "aci_cracked"}),
                       ("run_analysis", {"analysis_case_id": "Static"}),
                       ("run_design", {"design_case_id": "D", "analysis_case_id": "Static"})):
        assert r.apply_tool_call(name, args).ok, name
    return r


def _call(runner: AgentRunner, name: str, **args):
    result = runner.apply_tool_call(name, args)
    data, text = encode_tool_result(result, [])  # no pending host notes
    return result, data["data"], len(text)


def test_default_results_fit_the_size_limit_and_count_what_they_leave_out(runner):
    for name, args, n_members in (("inspect_analysis_results", {"analysis_case_id": "Static"}, 520),
                                  ("inspect_design_results", {"design_case_id": "D"}, 545),
                                  ("inspect_detailing_results", {"design_case_id": "D"}, 545)):
        result, data, size = _call(runner, name, **args)
        assert result.ok and size < LIMIT, (name, size)
        f = data["filter"]
        assert (f["n_members"], f["n_matching"], f["n_returned"], f["n_left_out"]) == (n_members, n_members, 50,
                                                                                         n_members - 50)
        assert len(data["elements"]) == 50 and f["max_items_is_default"] is True
        assert sum(f["left_out_by_member_type"].values()) == f["n_left_out"]
        assert "max_items=" + str(n_members) in f["how_to_see_more"]


def test_element_ids_filter(runner):
    _r, data, _s = _call(runner, "inspect_design_results", design_case_id="D", element_ids=["C_1_1_1", "BX_1_1_1"])
    assert set(data["elements"]) == {"C_1_1_1", "BX_1_1_1"}
    assert data["filter"]["n_matching"] == 2 and data["filter"]["n_left_out"] == 0
    assert "how_to_see_more" not in data["filter"]


def test_stories_filter_follows_the_story_of_the_top_end(runner):
    # Story1: the 25 columns from the base to level 1 and the 40 beams at level 1
    _r, data, _s = _call(runner, "inspect_analysis_results", analysis_case_id="Static", stories=["Story1"],
                         max_items=100)
    assert data["filter"]["n_matching"] == 65
    by_type = {}
    for e in data["elements"].values():
        assert e["story"] == "Story1"
        by_type[e["member_type"]] = by_type.get(e["member_type"], 0) + 1
    assert by_type == {"column": 25, "beam": 40}
    assert {eid for eid in data["elements"] if eid.startswith("C_")} == {f"C_{i}_{j}_1" for i in range(1, 6)
                                                                         for j in range(1, 6)}
    # the footings are at the base level
    _r, design, _s = _call(runner, "inspect_design_results", design_case_id="D", stories=["Base"])
    assert design["filter"]["n_matching"] == 25
    assert {e["member_type"] for e in design["elements"].values()} == {"footing"}


def test_member_types_filter_and_max_items(runner):
    _r, data, _s = _call(runner, "inspect_design_results", design_case_id="D", member_types=["footing"],
                         max_items=3)
    f = data["filter"]
    assert (f["n_matching"], f["n_returned"], f["n_left_out"]) == (25, 3, 22)
    assert f["left_out_by_member_type"] == {"footing": 22}
    assert all(set(e) >= {"length", "width", "thickness"} for e in data["elements"].values())


def test_governing_members_come_first(runner):
    project = runner.project
    _r, design, _s = _call(runner, "inspect_design_results", design_case_id="D", max_items=5)
    dcrs = sorted((r.governing_dcr for r in project.design_results["D"].element_results.values()), reverse=True)
    assert [e["governing_dcr"] for e in design["elements"].values()] == pytest.approx(dcrs[:5])
    # Under gravity alone the most loaded columns are interior first-story columns (largest tributary area, all
    # eight floors above): grid lines 2 to 4 in both directions
    _r, axial, _s = _call(runner, "inspect_analysis_results", analysis_case_id="Static", sort_by="axial",
                          max_items=9)
    assert set(axial["elements"]) == {f"C_{i}_{j}_1" for i in range(2, 5) for j in range(2, 5)}
    values = [abs(e["max_axial"]) for e in axial["elements"].values()]
    assert values == sorted(values, reverse=True)
    assert axial["filter"]["order"] == "largest |max_axial| first"


def test_left_out_failing_members_are_counted(runner):
    project = runner.project
    _r, data, _s = _call(runner, "inspect_design_results", design_case_id="D", max_items=10)
    listed = set(data["elements"])
    failing = sum(1 for eid, r in project.design_results["D"].element_results.items()
                  if str(eid) not in listed and not r.passed)
    assert data["filter"]["n_left_out_failing"] == failing


def test_detailing_members_carry_the_whole_project_schedule(runner):
    project = runner.project
    _r, data, _s = _call(runner, "inspect_detailing_results", design_case_id="D", max_items=545)
    assert "schedule" not in data
    marks = sorted(i["mark"] for e in data["elements"].values() for i in e["items"])
    aggregate = project.detailing_results["D"].aggregate_schedule
    assert marks == sorted(i.mark for i in aggregate.items)
    assert data["n_schedule_items"] == len(aggregate.items)
    assert sum(data["weight_by_bar_size"].values()) == pytest.approx(sum(i.weight for i in aggregate.items),
                                                                     abs=0.05)


@pytest.mark.parametrize("args, words", [
    ({"element_ids": ["NOPE"]}, "no member(s) ['NOPE']"),
    ({"stories": ["Roof"]}, "no member in the stories ['Roof']"),
    ({"max_items": 0}, "max_items must be an integer of at least 1"),
])
def test_filters_the_result_cannot_apply_are_refused(runner, args, words):
    result, _d, _s = _call(runner, "inspect_design_results", design_case_id="D", **args)
    assert not result.ok and result.error.error_type == "invalid_input" and words in result.error.message


def test_unknown_sort_quantity_is_refused(runner):
    result, _d, _s = _call(runner, "inspect_analysis_results", analysis_case_id="Static", sort_by="torsion")
    assert not result.ok and result.error.error_type == "invalid_input"


def test_filter_record_is_valid_json(runner):
    _r, data, _s = _call(runner, "inspect_analysis_results", analysis_case_id="Static", member_types=["column"])
    json.dumps(data["filter"])
    assert data["filter"]["n_matching"] == 200
