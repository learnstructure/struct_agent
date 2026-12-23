"""C39 (D26): the coating of the bars as a project setting with a reported default, and the development and splice lengths
in the inspectors."""

import json
from typing import get_args

import pytest

from struct_agent import (
    apply_gravity_loads, create_frame_model, defaults, generate_load_combinations, inspect_design_results,
    inspect_detailing_results, run_analysis, run_design, set_bar_coating,
)
from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.mcp_server.output import encode_tool_result
from struct_agent.tools.model_state import design_fingerprint, is_current
from struct_core import BarCoating


def _ok(result):
    assert result.ok, result.error
    return result


@pytest.fixture(scope="module")
def analysed():
    project = _ok(create_frame_model(fc=30000, bays_x=2, bay_width_x=7.0, num_stories=1, story_height=4.0, dimension="2d",
                                     beam_b=0.35, beam_h=0.55, col_b=0.6, col_h=0.6)).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=4.0, tributary_width=5.0))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    _ok(run_analysis(project))
    return project


@pytest.fixture
def project(analysed):
    return analysed.model_copy(deep=True)


def _design(project):
    result = _ok(run_design(project, design_case_id="D"))
    return result, project.design_results["D"]


def test_the_default_is_reported_and_never_stored(project):
    result, design = _design(project)
    default = defaults.BAR_COATING
    assert default.value == "uncoated" and project.design_preferences.bar_coating is None
    reported = result.data["bar_coating"]
    assert reported["option"] == "uncoated" and [d["name"] for d in reported["defaults_applied"]] == ["bar_coating"]
    assert design.inputs.bar_coating == "uncoated" and "bar_coating" in {d.name for d in design.inputs.defaults_applied}
    _ok(set_bar_coating(project, "uncoated"))
    result, design = _design(project)
    assert result.data["bar_coating"] == {"option": "uncoated", "defaults_applied": []}
    assert "bar_coating" not in {d.name for d in design.inputs.defaults_applied}


def test_a_change_makes_the_design_stale_and_not_the_analysis(project):
    _, design = _design(project)
    before = design_fingerprint(project)
    assert design.model_fingerprint == before
    assert _ok(set_bar_coating(project, "epoxy")).data == {"bar_coating": "epoxy", "previous": None}
    assert design_fingerprint(project) != before and all(is_current(project, r) for r in project.analysis_results.values())
    _ok(set_bar_coating(project, None))
    assert design_fingerprint(project) == before


def test_epoxy_coated_bars_need_longer_hooks_and_splices(project):
    lengths = {}
    for coating in ("uncoated", "epoxy"):
        _ok(set_bar_coating(project, coating))
        _, design = _design(project)
        assert design.inputs.bar_coating == coating
        for member in project.detailing_results["D"].element_results.values():
            for entry in member.anchorage:
                if entry.location != "foundation" or entry.kind == "hook":
                    size = next(b.size for r in project.detailing_results["D"].element_results.values()
                                for layers in (r.bar_layout.top_layers, r.bar_layout.bottom_layers)
                                for layer in layers for b in layer.bars if b.mark == entry.mark)
                    lengths.setdefault((entry.kind, size, coating), entry.factors["psi_e"])
    assert {v for (_, _, c), v in lengths.items() if c == "uncoated"} == {1.0}
    assert {v for (k, _, c), v in lengths.items() if c == "epoxy" and k == "hook"} == {1.2}
    assert {v for (k, _, c), v in lengths.items() if c == "epoxy" and k != "hook"} <= {1.2, 1.5}


def test_another_coating_is_refused(project):
    refused = set_bar_coating(project, "painted")
    assert not refused.ok and refused.error.error_type == "invalid_input" and "zinc_and_epoxy" in refused.error.message
    assert project.design_preferences.bar_coating is None
    assert set_bar_coating(None, "epoxy").error.error_type == "missing_input"


def test_the_inspectors_list_the_lengths_of_every_member(project):
    _, design = _design(project)
    inspected = _ok(inspect_design_results(project, "D", max_items=50)).data
    detailed = _ok(inspect_detailing_results(project, "D", element_ids=list(inspected["elements"]))).data
    assert inspected["bar_coating"] == "uncoated"
    detailing = project.detailing_results["D"].element_results
    kinds = set()
    for member, entry in inspected["elements"].items():
        checks = {row["limit_state"]: row for row in (dict(zip(inspected["bar_length_columns"], r)) for r in entry["bar_lengths"])}
        rows = [dict(zip(detailed["anchorage_columns"], r)) for r in detailed["elements"][member]["anchorage"]]
        stored = next(r for i, r in detailing.items() if str(i) == member).anchorage
        assert [(r["mark"], r["location"], r["kind"]) for r in rows] == [(e.mark, e.location, e.kind) for e in stored]
        assert set(checks) == {"lap_splice" if r["kind"] == "lap_splice" else "development" for r in rows}
        for limit_state, check in checks.items():
            of_state = [r for r in rows if (r["kind"] == "lap_splice") == (limit_state == "lap_splice")]
            assert check["dcr"] == pytest.approx(max(r["ratio"] for r in of_state), abs=0.002)
            assert check["required"] / check["available"] == pytest.approx(check["dcr"], abs=0.002)
            assert check["passed"] and check["failing_check"] is None
        for row in rows:
            assert (row["tail_length"] is not None) == (row["kind"] == "hook")
            assert (row["splice_start"] is not None) == (row["kind"] == "lap_splice")
        kinds |= {(entry["member_type"], r["kind"]) for r in rows}
    assert {("beam", "hook"), ("beam", "straight"), ("column", "lap_splice"), ("footing", "hook"),
            ("footing", "straight")} <= kinds


def test_the_result_of_an_mcp_call_keeps_the_lengths(project):
    _design(project)
    members = [str(i) for i in project.design_results["D"].element_results]
    for tool, name in ((inspect_design_results, "bar_lengths"), (inspect_detailing_results, "anchorage")):
        result = _ok(tool(project, "D", element_ids=members))
        encoded, _ = encode_tool_result(result, [])
        for member, entry in result.data["elements"].items():
            assert encoded["data"]["elements"][member][name] == json.loads(json.dumps(entry[name]))


def test_the_lists_of_all_members_are_left_out_with_a_reason(project):
    _design(project)
    data = _ok(inspect_detailing_results(project, "D")).data
    assert "element_ids" in data["anchorage"] and not any("anchorage" in e for e in data["elements"].values())


def test_a_check_that_fails_is_described():
    """Columns of 0.30 m have no room for the hooks of the beam bars."""
    project = _ok(create_frame_model(fc=30000, bays_x=1, bay_width_x=5.0, num_stories=1, story_height=3.5, dimension="2d",
                                     beam_b=0.30, beam_h=0.50, col_b=0.30, col_h=0.30)).data["project"]
    _ok(apply_gravity_loads(project, occupancy="office", superimposed_dead=2.0, tributary_width=3.0))
    _ok(generate_load_combinations(project, standard="ACI318_LRFD"))
    _ok(run_analysis(project))
    result, _ = _design(project)
    assert result.data["passed"] is False
    data = _ok(inspect_design_results(project, "D", member_types=["beam"])).data
    beam = next(iter(data["elements"].values()))
    row = next(r for r in (dict(zip(data["bar_length_columns"], r)) for r in beam["bar_lengths"]) if not r["passed"])
    assert row["limit_state"] == "development" and row["required"] > row["available"]
    assert "standard hooks" in row["failing_check"] and "ACI 318-25" in row["failing_check"]


def test_the_schema_lists_the_coatings_of_struct_core():
    schema = next(s["function"] for s in ENGINEERING_TOOL_SCHEMAS if s["function"]["name"] == "set_bar_coating")
    assert schema["parameters"]["properties"]["bar_coating"]["enum"] == [*get_args(BarCoating), None]
    assert schema["parameters"]["required"] == ["bar_coating"]
