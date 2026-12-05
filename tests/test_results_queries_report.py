"""Offline tests of RESULTS_QUESTIONS_PLAN.md R4: describe_results (every topic), the results part of the model check
report, the tools check_results and describe_results, their schemas, and their input errors.

Expected values are the hand-written program rows of the fixtures, never values of the code under test. The project
is the stability project of ``test_results_checks_r2b`` (ETABS, kN, m):
    cases MODAL, EQX, RSX, DEAD, LIVE, ROOF (all finished); combinations COMB1 = DEAD + EQX (read) and
    COMB2 = DEAD + RSX (not read: its member RSX is not a linear static case)
    base reactions: EQX FX = -100 kN (step Max), RSX FX = 100 kN (step Max)
    modal case MODAL: periods 1, 1/2, 1/3 s; UX 0.80, 0, 0.12 (sum 0.92); UY 0, 0.78, 0.14 (sum 0.92)
    story drifts of EQX along X (step Max): Story1 0.01, Story2 0.0072; edge drifts: max 0.013, avg 0.01, ratio 1.1
    story forces (top): DEAD P 2000 / 1000 kN, LIVE 400 / 200, ROOF 50 / 50, EQX V_x -100 / -60 kN
    concrete design (ACI 318-19): the rows of ``test_results_checks_r3`` (beams B1, B2; columns C1, C3-C6; joint C1)
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from struct_core import (
    ModelCheckReport,
    ProgramObjectLabel,
    ResultsCombinationStatus,
    ResultsNotRead,
    ResultsStoryDrift,
)
from struct_agent import AgentRunner, check_results, describe_results, export_model_check_report
from struct_agent.model_check import (
    RESULTS_CHECK_IDS,
    VALID_RESULTS_TOPICS,
    ResultsPart,
    describe_results_topic,
    render_html,
    render_markdown,
    run_results_checks,
)
from struct_agent.llm.schemas import get_tool_schemas

from test_results_checks import _project as _rc02_project
from test_results_checks_r2b import _stability_project
from test_results_checks_r3 import _EULER, _column, _design_rows
from test_results_read_tools import _Provider

_COMB2_REASON = ("combination 'COMB2': not read, because its members RSX are not linear static cases or readable "
                 "combinations (only linear additive combinations of linear static cases are read).")


def _results_project() -> Any:
    project = _stability_project()
    rr = project.results_read_report
    rr.combinations = [ResultsCombinationStatus(name="COMB1", combo_type="Linear Additive", members=["DEAD", "EQX"]),
                       ResultsCombinationStatus(name="COMB2", combo_type="Linear Additive", members=["DEAD", "RSX"])]
    rr.not_read = [ResultsNotRead(item="combination", name="COMB2", reason_code="combination_member_not_read",
                                  members=["RSX"])]
    rr.concrete_design_code = "ACI 318-19"
    rr.concrete_design = _design_rows()
    project.read_report.object_labels = {"frame": {"C4": ProgramObjectLabel(label="C4", story="Story1",
                                                                            unique_name="44")}}
    return project


# ── describe_results ───────────────────────────────────────────────────────────────────────────────────────────────

def test_case_status_lists_every_case_and_combination_with_what_was_not_read():
    out = describe_results_topic(_results_project(), "case_status")
    assert (out["program"], out["units"], out["force_unit"], out["length_unit"], out["model_locked"]) == (
        "ETABS", "kN, m, C", "kN", "m", True)
    assert out["cases"][:2] == [{"name": "MODAL", "case_type": "Modal", "status": "finished", "results_read": True},
                                {"name": "EQX", "case_type": "LinearStatic", "status": "finished",
                                 "results_read": True}]
    assert out["case_count"] == 6 and out["status_counts"] == {"finished": 6}
    assert [(c["name"], c["members"], c["results_read"]) for c in out["combinations"]] == [
        ("COMB1", ["DEAD", "EQX"], True), ("COMB2", ["DEAD", "RSX"], False)]
    assert out["not_read"] == [{"item": "combination", "name": "COMB2", "reason": _COMB2_REASON}]


def test_base_reactions_are_the_program_rows():
    out = describe_results_topic(_results_project(), "base_reactions")
    assert out["moment_unit"] == "kN-m" and out["row_count"] == 2
    assert out["rows"][0] == {"name": "EQX", "item": "analysis_case", "step_type": "Max", "step_num": 0.0,
                              "FX": -100.0, "FY": 0.0, "FZ": 0.0, "MX": 0.0, "MY": 0.0, "MZ": 0.0,
                              "moment_point": [0.0, 0.0, 0.0]}
    assert (out["rows"][1]["name"], out["rows"][1]["FX"]) == ("RSX", 100.0)
    assert out["not_read"] == [{"item": "combination", "name": "COMB2", "reason": _COMB2_REASON}]


def test_modal_gives_periods_ratios_and_running_sums():
    (case,) = describe_results_topic(_results_project(), "modal")["modal_cases"]
    assert case["name"] == "MODAL" and case["mode_count"] == 3 and case["response_spectrum_cases"] == ["RSX"]
    assert [m["period"] for m in case["modes"]] == [1.0, 0.5, 0.333333]
    assert [(m["UX"], m["sum_UX"], m["UY"], m["sum_UY"]) for m in case["modes"]] == [
        (0.8, 0.8, 0.0, 0.0), (0.0, 0.8, 0.78, 0.78), (0.12, 0.92, 0.14, 0.92)]
    assert (case["sum_UX"], case["sum_UY"]) == (0.92, 0.92)


def test_story_drifts_by_case_direction_and_step_with_edge_drifts():
    project = _results_project()
    project.results_read_report.story_drifts.append(ResultsStoryDrift(
        name="DEAD", direction="X", drift_ratio=0.0004, source="computed", bottom_elevation=0.0, top_elevation=3.0,
        drift=0.0012, column_id="C4"))
    out = describe_results_topic(project, "story_drifts")
    eqx, dead = out["story_drifts"]
    assert eqx == {"name": "EQX", "direction": "X", "step_type": "Max", "source": "program",
                   "max_drift_ratio": 0.01, "max_at": "Story1",
                   "stories": [{"story": "Story1", "drift_ratio": 0.01}, {"story": "Story2", "drift_ratio": 0.0072}]}
    # a computed (SAP2000) drift names its story by elevations and its column by the program label
    assert dead["stories"] == [{"story": "story from 0 to 3", "drift_ratio": 0.0004, "drift": 0.0012,
                                "column": "C4 at Story1 (unique name 44)"}]
    (edges,) = out["max_over_average_drifts"]
    assert edges["stories"][0] == {"story": "Story1", "max_drift": 0.013, "avg_drift": 0.01, "ratio": 1.1}


def test_story_forces_by_case_and_step():
    groups = describe_results_topic(_results_project(), "story_forces")["story_forces"]
    by_name = {g["name"]: g["stories"] for g in groups}
    assert by_name["DEAD"] == [{"story": "Story1", "location": "top", "P": 2000.0, "VX": 0.0, "VY": 0.0},
                               {"story": "Story2", "location": "top", "P": 1000.0, "VX": 0.0, "VY": 0.0}]
    assert [s["VX"] for s in by_name["EQX"]] == [-100.0, -60.0]


def test_design_summary_flags_failing_members_and_names_the_governing_ones():
    out = describe_results_topic(_results_project(), "design_summary")
    assert (out["concrete_design_code"], out["code_checked_by_rc06"], out["code_note"]) == ("ACI 318-19", True, None)
    beam, column, joint = out["design_types"]
    assert (beam["design_type"], beam["member_count"], beam["row_count"], beam["members_with_errors"]) == (
        "beam", 2, 4, 0)
    assert column["member_count"] == 5 and column["members_with_errors"] == 3      # C3, C4, C6
    assert column["sections"] == ["COL20", "COL40"]
    assert [(f["severity"], f["what"], f["members"]) for f in column["flagged"]] == [
        ("error", "reports a PMM ratio above 1.0", "frame C4 at Story1 (unique name 44)"),
        ("error", f"reports the error \"{_EULER}\"", "2 frames: C3, C6"),
        ("warning", "reports the warning \"Column warning W2\"", "frame C5")]
    governing = {g["quantity"]: g for g in column["governing"]}
    assert governing["pmm_ratio"] == {"quantity": "pmm_ratio", "text": "PMM ratio", "unit": "-", "value": 1.25,
                                      "combination": "DCON3", "member": "C4 at Story1 (unique name 44)"}
    assert (governing["pmm_area"]["value"], governing["pmm_area"]["unit"], governing["pmm_area"]["member"]) == (
        0.0016, "m2", "C1")
    assert governing["shear_area_major"]["unit"] == "m2/m"
    assert {g["quantity"]: g["value"] for g in joint["governing"]} == {
        "joint_shear_ratio_major": 0.61, "beam_column_capacity_ratio_major": 1.4}


def test_design_rows_are_reported_whatever_the_code():
    project = _results_project()
    project.results_read_report.concrete_design_code = "ACI 318-14"
    out = describe_results_topic(project, "design_summary")
    assert out["code_checked_by_rc06"] is False and "uses ACI 318-14" in out["code_note"]
    assert [t["member_count"] for t in out["design_types"]] == [2, 5, 1]


def test_unknown_topic_and_missing_results_are_errors():
    with pytest.raises(ValueError, match="Unknown describe_results topic 'drifts'"):
        describe_results_topic(_results_project(), "drifts")
    res = describe_results(_results_project(), "drifts")
    assert not res.ok and res.error.error_type == "invalid_input"
    project = _results_project()
    project.results_read_report = None
    res = describe_results(project, "modal")
    assert not res.ok and res.error.error_type == "missing_input" and "import_open_results" in res.error.message
    assert set(VALID_RESULTS_TOPICS) == {"case_status", "base_reactions", "modal", "story_drifts", "story_forces",
                                         "design_summary"}


# ── check_results ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_check_results_stores_the_report_and_its_defaults():
    project = _results_project()
    res = check_results(project)
    assert res.ok, res.error
    assert project.results_check_report is not None
    assert res.data["checks_run"] == list(RESULTS_CHECK_IDS) and res.data["model_locked"] is True
    assert [d["name"] for d in res.data["defaults_applied"]] == ["drift_limit_structure_type", "beta_stability"]
    assert {f["check_id"] for f in res.data["findings"]} >= {"RC05", "RC06"}


def test_each_finding_row_states_whether_it_has_a_fix():
    """``has_fix`` is ``ModelCheckFinding.fix is not None``: RC02 with V_t below V states its fix (V/V_t = 100/80 =
    1.25, test_results_checks.py); RC05 and RC06 state none."""
    res = check_results(_rc02_project(reactions={"EQX": 100.0, "RSX": 80.0}), checks=["RC02"])
    assert res.ok, res.error
    assert [(f["check_id"], f["has_fix"]) for f in res.data["findings"]] == [("RC02", True)]
    res = check_results(_results_project())
    assert {f["has_fix"] for f in res.data["findings"]} == {False}


@pytest.mark.parametrize("kwargs, text", [
    ({"drift_limit_structure_type": "moment_frame"}, "row of ASCE 7-22 Table 12.12-1"),
    ({"beta_stability": 0.0}, "beta_stability must be a positive number"),
    ({"beta_stability": -1.0}, "beta_stability must be a positive number"),
    ({"beta_stability": True}, "beta_stability must be a positive number"),
    ({"beta_stability": math.nan}, "beta_stability must be a positive number"),
    ({"checks": "RC01"}, "non-empty list of results check IDs"),
    ({"checks": []}, "non-empty list of results check IDs"),
    ({"checks": ["RC09"]}, "Unknown results check ID"),
])
def test_check_results_refuses_invalid_input(kwargs, text):
    res = check_results(_results_project(), **kwargs)
    assert not res.ok and res.error.error_type == "invalid_input" and text in res.error.message


def test_beta_below_the_lower_bound_is_not_checked_by_rc05():
    # Omega_0 = 3: 1.25 / 3 = 0.4167 > 0.3 (§12.8.7)
    res = check_results(_results_project(), checks=["RC05"], beta_stability=0.3)
    assert res.ok and res.data["findings"] == []
    assert any("less than 1.25 / Omega_0 = 0.4167" in nc["reason"] for nc in res.data["not_checked"])


def test_check_results_needs_the_results():
    project = _results_project()
    project.results_read_report = None
    res = check_results(project)
    assert not res.ok and res.error.error_type == "missing_input"


# ── report ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _report_texts(with_model_checks: bool):
    project = _results_project()
    rows = [_column(f"C{i}", ("pmm_area", "DCON1", 0.0), error=_EULER, option="design") for i in range(10, 22)]
    project.results_read_report.concrete_design += rows               # 12 more failing columns: an appendix list
    checks = run_results_checks(project)
    part = ResultsPart(results=project.results_read_report, checks=checks)
    model = ModelCheckReport(read_report=project.read_report) if with_model_checks else None
    return render_markdown(model, part), render_html(model, part)


def test_report_results_part_in_markdown():
    md, _ = _report_texts(with_model_checks=True)
    part = md[md.index("## Results Checks"):]
    assert "| Model Locked | Yes (the results are current) |" in part
    assert "### Case Status (6 cases, 2 combinations)" in part and "| EQX | LinearStatic | finished | yes |" in part
    assert "1. **Results read**\n   - Objects: combination COMB1" in part
    assert "2. **Results not read**\n   - Objects: combination COMB2" in part
    assert "### Results Not Read (1)" in part and "**Combination: COMB2**" in part
    assert part.index("#### Errors (") < part.index("#### Warnings (") < part.index("#### Info (")
    assert "**RC05** (ASCE 7-22 §12.8.7, Eqs. 12.8-18 and 12.8-19)" in part
    assert "| drift_limit_structure_type | all_other | — | RC03 |" in part
    assert "| beta_stability | 1 | — | RC05 |" in part
    assert "(full list in Appendix A" in part and "## Appendix: Full Object Lists" in md
    assert "- Results checks: " in md and "- Errors: 0" in md


def test_report_results_part_in_html_and_without_model_checks():
    md, html = _report_texts(with_model_checks=False)
    assert "- Model checks: not run" in md and "The model checks (check_model) were not run." in md
    assert "<h2>Results Checks</h2>" in html and "<td>EQX</td><td>LinearStatic</td><td>finished</td><td>yes</td>" in html
    assert '<h4 class="sev-error">Errors (' in html and 'href="#appendix-a' in html
    for text in (md, html):
        assert max(len(line) for line in text.splitlines()) < 400
        assert not any(token in text for token in ("['", "']", "{'", "'}"))


def test_export_writes_the_results_part_and_needs_a_check_report(tmp_path):
    project = _results_project()
    res = export_model_check_report(project, tmp_path / "r.md", "markdown")
    assert not res.ok and res.error.error_type == "missing_input"
    assert check_results(project).ok
    res = export_model_check_report(project, tmp_path / "r.md", "markdown")
    assert res.ok and res.data["counts"] is None and res.data["results_counts"]["error"] >= 1
    assert "## Results Checks" in (tmp_path / "r.md").read_text(encoding="utf-8")


def test_rc03_reason_from_a_not_read_entry_ends_with_one_period():
    project = _results_project()
    rr = project.results_read_report
    rr.story_drifts = [d for d in rr.story_drifts if d.name != "RSX"]
    rr.not_read.append(ResultsNotRead(item="story_drifts", name="RSX", reason_code="drift_of_envelope"))
    report = run_results_checks(project, ["RC03"])
    (nc,) = [n for n in report.not_checked if n.objects == [("analysis_case", "RSX")]]
    assert nc.reason.endswith("drift envelope.") and not nc.reason.endswith("..")


# ── schemas and runner ─────────────────────────────────────────────────────────────────────────────────────────────

def test_tool_schemas_and_runner_registration():
    from struct_load import DRIFT_LIMIT_STRUCTURE_TYPES

    schemas = {t["function"]["name"]: t["function"] for t in get_tool_schemas()}
    check = schemas["check_results"]
    props = check["parameters"]["properties"]
    assert set(props) == {"checks", "drift_limit_structure_type", "beta_stability"} and "required" not in check["parameters"]
    assert props["checks"]["items"]["enum"] == list(RESULTS_CHECK_IDS)
    assert props["drift_limit_structure_type"]["enum"] == list(DRIFT_LIMIT_STRUCTURE_TYPES)
    assert props["beta_stability"]["type"] == "number"
    describe = schemas["describe_results"]
    assert describe["parameters"]["required"] == ["topic"]
    assert describe["parameters"]["properties"]["topic"]["enum"] == list(VALID_RESULTS_TOPICS)
    for schema in (check, describe):
        assert "not changed" in schema["description"] and "locked model" in schema["description"]
    assert "check_results" in schemas["export_model_check_report"]["description"]
    runner = AgentRunner(provider=_Provider())
    runner.project = _results_project()
    res = runner.apply_tool_call("describe_results", {"topic": "modal"})
    assert res.ok and res.data["modal_cases"][0]["sum_UX"] == 0.92
    res = runner.apply_tool_call("check_results", {"checks": ["RC06"], "beta_stability": "1.5"})
    assert res.ok and res.data["checks_run"] == ["RC06"]
