"""Tests for the tool result base types."""

import pytest

from struct_agent.tools.base import AgentError, ToolResult


def test_tool_result_success_factory():
    result = ToolResult.success("test_tool", data={"x": 1})
    assert result.ok is True
    assert result.status == "success"
    assert result.tool == "test_tool"
    assert result.error is None


def test_tool_result_failure_factory():
    err = AgentError(error_type="schema_error", message="bad", possible_causes=["x"])
    result = ToolResult.failure("test_tool", err, data={"y": 2})
    assert result.ok is False
    assert result.error is err
    d = result.to_dict()
    assert d["status"] == "failed"
    assert d["error"]["error_type"] == "schema_error"
    assert d["data"] == {"y": 2}


def test_tool_result_round_trip_to_dict():
    result = ToolResult.success("noop", data={"hello": "world"}, next_suggested_stage="MODEL_CREATED")
    d = result.to_dict()
    assert d["tool"] == "noop"
    assert d["data"] == {"hello": "world"}
    assert d["next_suggested_stage"] == "MODEL_CREATED"


def test_agent_error_to_dict():
    err = AgentError(
        error_type="analysis_failure",
        message="matrix singular",
        possible_causes=["Insufficient boundary conditions"],
    )
    assert err.to_dict() == {
        "error_type": "analysis_failure",
        "message": "matrix singular",
        "possible_causes": ["Insufficient boundary conditions"],
    }

# -----------------------------------------------------------------------------
# LLM schema <-> tool implementation contract
# -----------------------------------------------------------------------------
# Parameters a tool accepts but the LLM schema intentionally does not offer (programmatic use only).
# Anything else missing from a schema is a bug: the model cannot pass it (e.g. a hidden `sds` silently
# dropped the vertical seismic effect from every agent-built ELF combination).
_INTERNAL = {"project", "mutator", "params", "mass_source", "units", "draft", "kwargs", "existing_project",
             "model_or_project"}
_HIDDEN_ON_PURPOSE = {
    "create_frame_model": {"author"},
    "create_project": {"nodes", "elements", "materials", "sections", "supports", "diaphragms", "structural_model"},
    "preliminary_sizing": {"rho_kg_m3"},
    "generate_load_combinations": {"reduce_live_in_seismic"},
    "run_analysis": {"include_shear_deformation"},
    "run_time_history": {"include_shear_deformation", "scale_factor"},
    "run_response_spectrum": {"include_shear_deformation", "Sa", "Sd", "scale_factor"},
    "generate_drawings": {"detailing_case_id", "scale", "unit"},
    "import_from_sap2000": {"materialize_self_weight"},
    "verify_with_csi": {"program_path"},
    "analysis_case_statuses": {"fingerprints"},  # a caller's precomputed fingerprints (the studio)
}

_NOT_OFFERED = {
    "apply_roof_loads": "Wind and snow are outside the primary LLM conversational workflow scope",
    "distribute_area_loads": "Low-level area load distributor; handled via apply_gravity_loads",
    "generate_framing_drawings": "Specialized drafting function; agent uses generate_drawings",
    "recompute_generated_loads": "Called by the analysis and export tools before they solve or write (D9)",
}


def _idle_runner():
    from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse

    class _Idle(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="contract")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    return AgentRunner(provider=_Idle())


def _runner_tool_map():
    return _idle_runner()._tool_map


def test_every_schema_tool_is_executable_and_every_parameter_is_exposed():
    import inspect

    from struct_agent.llm.schemas import get_tool_schemas

    tool_map = _runner_tool_map()
    problems = []
    for schema in get_tool_schemas():
        fn = schema["function"]
        name, props = fn["name"], set(fn["parameters"].get("properties", {}))
        impl = tool_map.get(name)
        if impl is None:
            problems.append(f"{name}: in the schema but not registered in AgentRunner")
            continue
        sig = inspect.signature(impl)
        params = {p for p, v in sig.parameters.items() if v.kind in (v.KEYWORD_ONLY, v.POSITIONAL_OR_KEYWORD)}
        hidden = params - props - _INTERNAL - _HIDDEN_ON_PURPOSE.get(name, set())
        if hidden:
            problems.append(f"{name}: parameters not in the LLM schema: {sorted(hidden)}")
        if not any(v.kind == v.VAR_KEYWORD for v in sig.parameters.values()):
            unknown = props - params - {"units"}
            if unknown:
                problems.append(f"{name}: schema properties the tool does not accept: {sorted(unknown)}")
    assert not problems, "\n".join(problems)


def test_project_tools_run_through_the_runner_and_tool_exceptions_are_returned():
    """Every tool with a ``project`` parameter receives the current project (gemma's ablated runs called
    set_project_units, which was not injected); a tool that raises returns a failure instead of ending the run."""
    runner = _idle_runner()
    created = runner._execute_tool("create_frame_model", {"num_bays": 1, "bay_width": 5.0, "num_stories": 1, "story_height": 3.0, "fc": 27580.0})
    runner.project = created.data["project"]
    assert runner._execute_tool("set_project_units", {"units": "kN, m"}).ok
    refused = runner._execute_tool("create_frame_model", {"not_a_parameter": 1})
    assert not refused.ok and refused.error.error_type == "invalid_arguments"

    def raises(project: object) -> None:
        raise ValueError("boom")
    runner._tool_map["set_project_units"] = raises
    failed = runner._execute_tool("set_project_units", {})
    assert not failed.ok and failed.error.error_type == "tool_execution_error" and "boom" in failed.error.message


def test_string_encoded_scalar_arguments_are_decoded_or_refused():
    """nemotron sent "sds": "None" (a TypeError inside the tool) and "cracked_sections": "False" (a string a tool
    would read as true): scalars are decoded by their schema type, and an undecodable one is refused."""
    from struct_agent.llm.schemas import normalize_tool_arguments

    args, problem = normalize_tool_arguments(
        "generate_load_combinations", {"orthogonal_seismic": "False", "include_overstrength": "True", "standard": "ASCE7_LRFD"})
    assert problem is None
    assert args == {"orthogonal_seismic": False, "include_overstrength": True, "standard": "ASCE7_LRFD"}
    crit_args, crit_prob = normalize_tool_arguments(
        "set_seismic_criteria", {"sds": "None", "redundancy_factor": "1.0", "vertical_seismic_effect": "omit"})
    assert crit_prob is None
    assert crit_args == {"redundancy_factor": 1.0, "vertical_seismic_effect": "omit"}
    assert normalize_tool_arguments("run_analysis", {"cracked_sections": "TRUE"}) == ({"cracked_sections": True}, None)

    runner = _idle_runner()
    runner.project = runner._execute_tool("create_frame_model", {"num_bays": 1, "bay_width": 5.0, "num_stories": 1, "story_height": 3.0, "fc": 27580.0}).data["project"]
    refused = runner.apply_tool_call("run_analysis", {"analysis_case_id": "S", "cracked_sections": "maybe"})
    assert not refused.ok and refused.error.error_type == "invalid_input" and "true or false" in refused.error.message


def test_all_tools_in_module_are_in_tool_map_or_explicitly_not_offered():
    import struct_agent.tools as tools
    tool_map = _runner_tool_map()
    for name in tools.__all__:
        if name in ("ToolResult", "AgentError"):
            continue
        assert name in tool_map or name in _NOT_OFFERED, (
            f"Tool {name!r} is neither in runner tool_map nor in _NOT_OFFERED"
        )


def test_named_stories_in_create_frame_model_and_create_project():
    from struct_agent.tools.model import create_frame_model, create_project

    res = create_frame_model(num_bays=1, bay_width=5.0, num_stories=2, story_height=3.5, fc=27580.0)
    assert res.ok
    model = res.data["project"].model
    assert model.base_elevation == 0.0
    assert [(s.name, s.elevation) for s in model.stories] == [("Story1", 3.5), ("Story2", 7.0)]

    base_model = {
        "dimension": "2D",
        "vertical_axis": "Y",
        "nodes": [{"id": "1", "x": 0.0, "y": 0.0}, {"id": "2", "x": 0.0, "y": 4.0}],
        "materials": [{"id": "M1", "E": 25e6, "nu": 0.2, "unit_weight": 24.0}],
        "sections": [{"id": "S1", "material_id": "M1", "b": 0.4, "h": 0.4}],
        "elements": [{"id": "E1", "start_node": "1", "end_node": "2", "section_id": "S1"}],
        "supports": [{"node_id": "1", "ux": True, "uy": True, "rz": True}],
        "base_elevation": 0.0,
        "stories": [{"name": "Roof", "elevation": 4.0}],
    }
    ok_res = create_project(title="NamedStoryTest", model=base_model)
    assert ok_res.ok
    proj = ok_res.data["project"]
    assert proj.model.base_elevation == 0.0
    assert [(s.name, s.elevation) for s in proj.model.stories] == [("Roof", 4.0)]

    legacy_model = dict(base_model)
    legacy_model.pop("stories")
    legacy_model["story_elevations"] = [0.0, 4.0]
    bad_res = create_project(title="LegacyFieldTest", model=legacy_model)
    assert not bad_res.ok
    assert "story_elevations" in bad_res.error.message


def test_canonical_weight_names_disambiguated_in_schemas_and_prompt():
    """Item 0 + M6 follow-up: schema, prompt, and define_mass_source docstring distinguish total_dead_load
    from seismic_weight with exact ASCE 7-22 §12.7.2 mass-source-scoped wording."""
    import re
    from struct_agent.llm.prompts import DEFAULT_SYSTEM_PROMPT
    from struct_agent.llm.schemas import _ELF_SEISMIC_WEIGHT_DESC, _SEISMIC_WEIGHT_DESC, get_tool_schemas
    from struct_agent.tools.loads import define_mass_source

    expected_sw = (
        "seismic_weight: the effective seismic weight W of ASCE 7-22 §12.7.2 per horizontal direction, "
        "computed from the mass source of the analysis (that of `modal_case_id`, else the active mass source; a model "
        "without one is refused) above the base: the dead load plus only the load cases "
        "the "
        "mass source includes (storage live at 25%, partitions, permanent equipment, snow at 15% where "
        "p_f > 45 psf, roof-garden loads). A §12.7.2 item without a load case in the mass source is not "
        "included. It is not total_dead_load."
    )
    assert _SEISMIC_WEIGHT_DESC == expected_sw

    by_name = {s["function"]["name"]: s["function"] for s in get_tool_schemas()}

    grav_desc = by_name["apply_gravity_loads"]["description"]
    assert "total_dead_load" in grav_desc
    assert "not the seismic weight" in grav_desc
    assert "seismic_weight" in grav_desc

    lat_desc = by_name["apply_seismic_loads"]["description"]
    rsa_fn = by_name["run_response_spectrum"]
    rsa_desc = rsa_fn["description"]
    rsa_props = rsa_fn["parameters"]["properties"]
    assert {"spectrum", "design_level", "modal_case_id"} <= set(rsa_props)
    assert not (
        {"sds", "sd1", "tl", "site_class", "r_factor", "importance_factor", "system_type", "s1", "risk_category"}
        & set(rsa_props)
    )
    doc_norm = re.sub(r"\s+", " ", define_mass_source.__doc__ or "")

    # ELF (apply_seismic_loads, C2, D17): W from the named mass source, else the active one (no run-time source)
    expected_elf_sw = (
        "seismic_weight: the effective seismic weight W of ASCE 7-22 §12.7.2 per horizontal direction above the base, "
        "from the mass source named by mass_source_id, or else from the active mass source (MS_ASCE7 on a model built "
        "by `create_frame_model`: element mass plus the patterns by load type: superimposed dead, storage live at 25%, "
        "partitions, snow at 15% where p_f > 45 psf, and the other §12.7.2 items); a model without an active source is "
        "refused. It is not total_dead_load."
    )
    assert _ELF_SEISMIC_WEIGHT_DESC == expected_elf_sw
    assert expected_elf_sw in lat_desc and expected_sw not in lat_desc
    assert expected_elf_sw in DEFAULT_SYSTEM_PROMPT
    assert expected_sw in rsa_desc
    assert DEFAULT_SYSTEM_PROMPT.count(expected_sw) == 1
    # define_mass_source reports W of the source it defines and makes active
    assert expected_sw.replace(
        "the mass source of the analysis (that of `modal_case_id`, else the active mass source; a model without one is "
        "refused)", "the active mass source"
    ) in doc_norm

    for text in (lat_desc, rsa_desc, DEFAULT_SYSTEM_PROMPT, doc_norm):
        assert "fluids" not in text.lower()
        assert "bulk material" not in text.lower()


def test_governing_frame_summary_fails_on_failing_torsion_finding_without_changing_dcr():
    from struct_core import DesignResult, ElementDesignResult, TorsionFinding, TorsionalIrregularityReport
    from struct_agent.tools.design import governing_frame_summary

    rep_fail = TorsionalIrregularityReport(
        status="evaluated",
        status_reason="torsion_mode='off' non-compliance",
        torsion_mode="off",
        seismic_design_category="D",
        type_1_status="irregular",
        tir_gt_1_2=True,
        accidental_torsion_required=True,
        accidental_torsion_included=False,
        findings=[
            TorsionFinding(
                clause="ASCE 7-22 §12.8.4.2.1",
                description="Accidental torsion inclusion (torsion_mode='off')",
                status="fail",
                message="torsion_mode='off' skips accidental torsion required by §12.8.4.2.1.",
            ),
            TorsionFinding(
                clause="ASCE 7-22 §12.3.4.2.1",
                description="Redundancy factor rho = 1.3",
                status="pass",
                message="rho = 1.3 satisfies §12.3.4.2.1.",
            ),
            TorsionFinding(
                clause="ASCE 7-22 §12.3.4.2",
                description="Redundancy Item 1",
                status="not_determined",
                message="Item 1 element removal was not evaluated.",
            ),
        ],
    )
    dr = DesignResult(
        analysis_case_id="ENV",
        element_results={
            1: ElementDesignResult(element_id=1, member_type="column", governing_dcr=0.72, passed=True)
        },
        torsion_report=rep_fail,
    )
    assert dr.governing_dcr == pytest.approx(0.72)
    assert dr.passed is False
    summary = governing_frame_summary(dr)
    assert summary["governing_dcr"] == pytest.approx(0.72)
    assert summary["passed"] is False
    assert summary["procedural_findings"] == [
        {
            "clause": "ASCE 7-22 §12.8.4.2.1",
            "status": "fail",
            "message": "torsion_mode='off' skips accidental torsion required by §12.8.4.2.1.",
        },
        {
            "clause": "ASCE 7-22 §12.3.4.2",
            "status": "not_determined",
            "message": "Item 1 element removal was not evaluated.",
        },
    ]

    dr_no_torsion = DesignResult(
        analysis_case_id="ENV",
        element_results={
            1: ElementDesignResult(element_id=1, member_type="column", governing_dcr=0.72, passed=True)
        },
    )
    summary_clean = governing_frame_summary(dr_no_torsion)
    assert summary_clean["passed"] is True
    assert summary_clean["procedural_findings"] == []


