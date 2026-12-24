"""D27 M11: the two agent tools the studio needs. ``fill_seismic_definition_from_criteria`` brings one definition into
agreement with ``Project.seismic_criteria`` and keeps its other settings; ``delete_response_spectrum_function`` is
refused while a case names the function."""

import json

import pytest

from test_d27_s3a import _frame, _ok


def _rows(project):
    from struct_core import seismic_definition_differences

    return {(r.definition_kind, r.definition_id, r.field) for r in seismic_definition_differences(project)}


def _pattern(project, pattern_id):
    return next(lp for lp in project.model.load_patterns if lp.id == pattern_id)


def _case(project, case_id):
    return next(ac for ac in project.model.analysis_cases if ac.id == case_id)


def _criteria(project, sds):
    from struct_agent import set_seismic_criteria

    return _ok(set_seismic_criteria(project, sds=sds, sd1=0.4, s1=0.4, risk_category="II", system_type="rc_smf",
                                    redundancy_factor=1.0))


def test_fill_an_elf_pattern_recomputes_its_forces_and_keeps_its_other_settings():
    from struct_agent import apply_seismic_loads, fill_seismic_definition_from_criteria

    p = _frame(elf=True, run=False)
    _ok(apply_seismic_loads(p, direction="x", mass_source_id="MS1", distribution="uniform", eccentricity_ratio=0.08,
                            custom_period=0.3, parameters={"cd": 6.0}, existing_loads="replace"))
    _pattern(p, "EQ_X").name = "Quake X"
    _criteria(p, 0.9)
    before = _pattern(p, "EQ_X").elf_record.inputs
    ids = [lp.id for lp in p.model.load_patterns]
    y_before = _pattern(p, "EQ_Y").model_dump()
    res = _ok(fill_seismic_definition_from_criteria(p, "elf_pattern", "EQ_X"))
    assert res.data["changed"] == {"sds": {"before": 0.6, "after": 0.9}, "cd": {"before": 6.0, "after": 5.5}}
    after = _pattern(p, "EQ_X").elf_record.inputs
    assert after.model_copy(update={"parameters": before.parameters}) == before  # only the parameters changed
    assert _pattern(p, "EQ_X").name == "Quake X" and [lp.id for lp in p.model.load_patterns] == ids
    # Eq. 12.8-3 governs at this short period: C_s = S_DS/(R/I_e) = 0.9/8; the pattern carries V = C_s W
    summary = res.data["elf_summary"]
    assert summary["cs"] == pytest.approx(0.9 / 8.0, rel=1e-9)
    v = 0.9 / 8.0 * summary["seismic_weight"]
    assert sum(q.fx for q in _pattern(p, "EQ_X").point_loads) == pytest.approx(v, rel=1e-6)
    assert len(res.data["eccentric_patterns"]) == 2
    for ecc in res.data["eccentric_patterns"]:
        assert sum(q.fx for q in _pattern(p, ecc).point_loads) == pytest.approx(v, rel=1e-6)
        assert _pattern(p, ecc).eccentricity_ratio == 0.08
    assert _pattern(p, "EQ_Y").model_dump() == y_before
    assert _rows(p) == {("elf_pattern", "EQ_Y", "sds")}
    again = _ok(fill_seismic_definition_from_criteria(p, "elf_pattern", "EQ_X"))
    assert again.data["changed"] == {} and "already agrees" in again.data["messages"][0]


def test_fill_a_function_and_a_case_keeps_the_pair_and_the_options():
    from struct_agent import define_response_spectrum_analysis, fill_seismic_definition_from_criteria

    p = _frame(elf=False, run=False)
    _ok(define_response_spectrum_analysis(p, "RSX", "x", "ASCE7", modal_case_id="MODAL", modal_combination="SRSS",
                                          eccentricity_ratio=0.1, spectrum_scale=1.2, name="Spectrum X"))
    _criteria(p, 0.9)
    assert _rows(p) == {("spectrum_function", "ASCE7", "sds"), ("response_spectrum_case", "RSX", "sds"),
                        ("response_spectrum_case", "RSY", "sds")}
    before = _case(p, "RSX")
    _ok(fill_seismic_definition_from_criteria(p, "response_spectrum_case", "RSX"))
    after = _case(p, "RSX")
    assert after.design.sds == 0.9 and after.model_copy(update={"design": before.design}) == before
    assert after.paired_case_id == "RSY" and _case(p, "RSY").design.sds == 0.6
    _ok(fill_seismic_definition_from_criteria(p, "spectrum_function", "ASCE7"))
    assert p.model.get_spectrum_function("ASCE7").sds == 0.9
    assert _rows(p) == {("response_spectrum_case", "RSY", "sds")}


def test_fill_refusals_change_nothing():
    from struct_agent import define_response_spectrum_function, fill_seismic_definition_from_criteria

    p = _frame(elf=True, run=False)
    _ok(define_response_spectrum_function(p, "U", "user", points=[[0.0, 1.0], [2.0, 0.5]], damping_ratio=0.05))
    ecc = next(lp.id for lp in p.model.load_patterns if lp.elf_record and lp.elf_record.base_case_id == "EQ_X")
    before = p.model_dump_json()
    for kind, did, error_type, text in (
        ("elf_pattern", ecc, "invalid_input", "'EQ_X'"), ("elf_pattern", "Dead", "invalid_input", "not an ELF"),
        ("elf_pattern", "NONE", "unknown_definition", "does not exist"),
        ("spectrum_function", "U", "invalid_input", "user function"),
        ("response_spectrum_case", "MODAL", "invalid_input", "not a design-level"),
        ("load_pattern", "EQ_X", "invalid_input", "definition_kind"),
    ):
        res = fill_seismic_definition_from_criteria(p, kind, did)
        assert not res.ok and res.error.error_type == error_type and text in res.error.message, (kind, did)
    assert p.model_dump_json() == before
    p.seismic_criteria = None
    res = fill_seismic_definition_from_criteria(p, "elf_pattern", "EQ_X")
    assert not res.ok and res.error.error_type == "missing_input"


def test_delete_a_function_is_refused_while_a_case_names_it():
    from struct_agent import define_response_spectrum_function, delete_response_spectrum_function

    p = _frame(elf=False, run=False)
    _ok(define_response_spectrum_function(p, "U", "user", points=[[0.0, 1.0], [2.0, 0.5]], damping_ratio=0.05))
    refused = delete_response_spectrum_function(p, "ASCE7")
    assert not refused.ok and "'RSX', 'RSY'" in refused.error.message
    assert refused.data["references"] == [{"kind": "response_spectrum", "id": c, "field": "function_id"}
                                          for c in ("RSX", "RSY")]
    assert _ok(delete_response_spectrum_function(p, "U")).data["remaining_function_ids"] == ["ASCE7"]
    assert not delete_response_spectrum_function(p, "U").ok


def test_the_new_tools_are_offered_to_the_agent_and_to_mcp():
    from struct_agent.llm.prompts import DEFAULT_SYSTEM_PROMPT
    from struct_agent.llm.schemas import get_tool_schemas
    from struct_agent.mcp_server.toolsets import CHANGES_PROJECT, TOOL_CLASSES, TOOLSETS

    schemas = {s["function"]["name"]: s for s in get_tool_schemas()}
    for name in ("delete_response_spectrum_function", "fill_seismic_definition_from_criteria"):
        assert name in schemas and name in DEFAULT_SYSTEM_PROMPT
        assert name in TOOLSETS["design"] and TOOL_CLASSES[name] == CHANGES_PROJECT
    kinds = schemas["fill_seismic_definition_from_criteria"]["function"]["parameters"]["properties"]["definition_kind"]
    from struct_core import SeismicDefinitionDifference

    schema = SeismicDefinitionDifference.model_json_schema()["properties"]["definition_kind"]
    assert kinds["enum"] == schema["enum"], json.dumps(schema)
