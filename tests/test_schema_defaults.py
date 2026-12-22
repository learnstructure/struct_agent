"""Defaults named in tool schemas, inspect_project, and the concrete unit weight record (MCP_PLAN.md M2a, item 5).

A user's Claude Desktop run read "trial size 0.40 m when omitted" in create_frame_model's schema while the tool
applied 0.45 m (defaults.TRIAL_COLUMN_SIZE). The descriptions are now built from the applied values
(unit_text.py); these tests hold each named value against its default in the unit the text states.
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Dict, Optional

import pytest

from struct_agent import defaults as D
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools.model import create_frame_model, create_project, inspect_project

SCHEMAS = {s["function"]["name"]: s["function"] for s in get_tool_schemas()}


def _description(tool: str, path: Optional[str]) -> str:
    """The description of a tool (path None) or of a parameter: 'cover', 'model.sections[].cover'."""
    node: Dict[str, Any] = SCHEMAS[tool]
    if path is None:
        return node["description"]
    node = node["parameters"]
    for part in path.split("."):
        node = node["properties"][part.removesuffix("[]")]
        if part.endswith("[]"):
            node = node["items"]
    return node["description"]


# (tool, parameter path, text the description shows, default, unit system the text is in). The text is written by
# hand: the value of the default in that unit, as an engineer reads it.
NAMED = [
    ("create_frame_model", None, "150 pcf", D.CONCRETE_UNIT_WEIGHT, "lbf, ft"),
    ("create_frame_model", None, "1.5 in", D.COVER, "kip, in"),
    ("create_frame_model", "col_b", "0.45 m", D.TRIAL_COLUMN_SIZE, "kN, m"),
    ("create_frame_model", "col_h", "0.45 m", D.TRIAL_COLUMN_SIZE, "kN, m"),
    ("create_frame_model", "beam_b", "0.3 m", D.TRIAL_BEAM_WIDTH, "kN, m"),
    ("create_frame_model", "beam_h", "0.5 m", D.TRIAL_BEAM_DEPTH, "kN, m"),
    ("create_frame_model", "fy", "60 ksi", D.REBAR_FY, "kip, in"),
    ("create_frame_model", "unit_weight", "150 pcf", D.CONCRETE_UNIT_WEIGHT, "lbf, ft"),
    ("create_frame_model", "unit_weight", "0.15 kcf", D.CONCRETE_UNIT_WEIGHT, "kip, ft"),
    ("create_frame_model", "unit_weight", "23.56 kN/m3", D.CONCRETE_UNIT_WEIGHT, "kN, m"),
    ("create_frame_model", "cover", "1.5 in", D.COVER, "kip, in"),
    ("create_frame_model", "cover", "0.0381 m", D.COVER, "kN, m"),
    ("create_frame_model", "units", "'kN, m'", D.UNITS, None),
    ("create_model_from_plan_draft", "units", "'kN, m'", D.UNITS, None),
    ("create_model_from_plan_draft", "default_col_b", "0.45 m", D.TRIAL_COLUMN_SIZE, "kN, m"),
    ("create_model_from_plan_draft", "default_col_h", "0.45 m", D.TRIAL_COLUMN_SIZE, "kN, m"),
    ("create_model_from_plan_draft", "default_beam_b", "0.3 m", D.TRIAL_BEAM_WIDTH, "kN, m"),
    ("create_model_from_plan_draft", "default_beam_h", "0.5 m", D.TRIAL_BEAM_DEPTH, "kN, m"),
    ("create_model_from_plan_draft", "fy", "60 ksi", D.REBAR_FY, "kip, in"),
    ("create_model_from_plan_draft", "unit_weight", "23.56 kN/m3", D.CONCRETE_UNIT_WEIGHT, "kN, m"),
    ("create_model_from_plan_draft", "cover", "0.0381 m", D.COVER, "kN, m"),
    ("create_project", "units", "'kN, m'", D.UNITS, None),
    ("create_project", "model.materials[].E", "29000 ksi", D.REBAR_E, "kip, in"),
    ("create_project", "model.materials[].unit_weight", "150 pcf", D.CONCRETE_UNIT_WEIGHT, "lbf, ft"),
    ("create_project", "model.materials[].unit_weight", "490 pcf", D.REBAR_UNIT_WEIGHT, "lbf, ft"),
    ("create_project", "model.sections", "1.5 in", D.COVER, "kip, in"),
    ("create_project", "model.sections[].cover", "0.0381 m", D.COVER, "kN, m"),
    ("modify_project", "materials[].E", "29000 ksi", D.REBAR_E, "kip, in"),
    ("modify_project", "materials[].unit_weight", "490 pcf", D.REBAR_UNIT_WEIGHT, "lbf, ft"),
    ("modify_project", "sections[].cover", "0.0381 m", D.COVER, "kN, m"),
    ("set_seismic_criteria", None, "'II'", D.RISK_CATEGORY, None),
    ("set_seismic_criteria", "risk_category", "'II'", D.RISK_CATEGORY, None),
    ("run_response_spectrum", "damping_ratio", "default 0.05", D.MODAL_DAMPING_RATIO, None),
    ("define_modal_analysis", None, "default 12", D.MODAL_NUM_MODES, None),
    ("define_response_spectrum_analysis", "damping_ratio", "default 0.05", D.MODAL_DAMPING_RATIO, None),
    ("define_response_spectrum_analysis", "eccentricity_ratio", "default 0.05", D.ECCENTRICITY_RATIO, None),
    ("define_modal_analysis", "num_modes", "default 12", D.MODAL_NUM_MODES, None),
    ("run_analysis", "num_modes", "default 12", D.MODAL_NUM_MODES, None),
    ("apply_wind_loads", "exposure_category", "Default 'B'", D.EXPOSURE_CATEGORY, None),
    ("apply_wind_loads", "topographic_factor_kzt", "Default 1,", D.TOPOGRAPHIC_FACTOR_KZT, None),
    ("apply_wind_loads", "ground_elevation_factor_ke", "Default 1,", D.GROUND_ELEVATION_FACTOR_KE, None),
    ("run_design", "allowable_bearing_pressure", "150 kPa", D.ALLOWABLE_BEARING_PRESSURE, "kN, m"),
    ("run_design", "footing_cover", "3 in", D.FOOTING_COVER, "kip, in"),
    ("run_design", "footing_cover", "0.0762 m", D.FOOTING_COVER, "kN, m"),
    ("run_design", "soil_depth", "0.5 m", D.SOIL_DEPTH, "kN, m"),
    ("run_design", "soil_unit_weight", "18 kN/m^3", D.SOIL_UNIT_WEIGHT, "kN, m"),
    ("import_from_sap2000", "cover", "0.0381 m", D.COVER, "kN, m"),
    ("import_from_etabs", "cover", "0.0381 m", D.COVER, "kN, m"),
    ("check_results", "drift_limit_structure_type", "'all_other'", D.DRIFT_LIMIT_STRUCTURE_TYPE, None),
    ("check_results", "beta_stability", "default 1 ", D.BETA_STABILITY, None),
    ("propose_fix", None, "4 significant figures", D.SCALE_FACTOR_SIGNIFICANT_FIGURES, None),
]
# Values named in a metric and a US customary default: (tool, path, text, metric default, US default)
NAMED_IN_TWO_UNITS = [
    ("preliminary_sizing", "min_beam_width", "0.25 m / 10 in", D.MIN_BEAM_WIDTH_METRIC, D.MIN_BEAM_WIDTH_US),
    ("preliminary_sizing", "min_col_dim", "0.35 m / 14 in", D.MIN_COLUMN_SIZE_METRIC, D.MIN_COLUMN_SIZE_US),
]
# Descriptions that name a value applied outside struct_agent's defaults (struct_load, struct_draw) or a parameter
# default of the tool's signature (checked by test_json_defaults_equal_the_applied_values); checked by hand in M2a
NAMED_OUTSIDE = {
    ("apply_gravity_loads", "partition_weight"),  # struct_load LoadGenerator.apply_gravity_loads: 10 psf / 0.48 kPa
    ("run_time_history", "record_scale"),
    ("run_response_spectrum", "spectrum_scale"),
    ("define_response_spectrum_analysis", "spectrum_scale"),
    ("generate_drawings", None),  # struct_draw scales
}
# Matches whose digits are not a default value: a clause or table number, or "no default of 0"
NOT_A_VALUE = {
    ("create_project", "model.base_elevation"),
    ("set_seismic_criteria", "r_factor"), ("set_seismic_criteria", "omega_0"), ("set_seismic_criteria", "cd"),
    ("run_response_spectrum", None),
}
INSPECTORS = ("inspect_analysis_results", "inspect_design_results", "inspect_detailing_results")


def _number(text: str) -> Any:
    value = re.search(r"'[^']*'|\d+(\.\d+)?", text).group(0)
    return value.strip("'") if value.startswith("'") else float(value)


def _described_with_a_value(props: Dict[str, Any], prefix: str = "") -> list:
    out = []
    for name, spec in props.items():
        path = prefix + name
        if re.search(r"(?i)(default|trial size)[^.;]*?\d", spec.get("description", "")):
            out.append(path)
        if "properties" in spec:
            out += _described_with_a_value(spec["properties"], path + ".")
        if "properties" in spec.get("items", {}):
            out += _described_with_a_value(spec["items"]["properties"], path + "[].")
    return out


def _named_value_problems() -> list:
    """Each value of NAMED and NAMED_IN_TWO_UNITS: shown in its description and equal to the applied value."""
    problems = []
    for tool, path, text, default, units in NAMED:
        shown = _number(text)
        applied = default.value if isinstance(shown, str) or not units else default.in_units(units)
        if text not in _description(tool, path):
            problems.append(f"{tool}.{path}: does not show {text!r}")
        elif shown != (applied if isinstance(shown, str) else pytest.approx(float(applied), rel=5e-4)):
            problems.append(f"{tool}.{path}: shows {text!r}, applies {applied!r}")
    for tool, path, text, metric, us in NAMED_IN_TWO_UNITS:
        values = (metric.in_units("kN, m"), us.in_units("kip, in"))
        shown = tuple(float(v) for v in re.findall(r"\d+(?:\.\d+)?", text))
        if text not in _description(tool, path) or shown != pytest.approx(values):
            problems.append(f"{tool}.{path}: {text!r} against {values}")
    return problems


def _unheld_named_values() -> list:
    """Descriptions that name a value (a number after 'default' or 'trial size') that no list of this file holds:
    a default written into a description later is caught until it is built from its value and listed."""
    held = ({(t, p) for t, p, *_ in NAMED + NAMED_IN_TWO_UNITS} | NAMED_OUTSIDE | NOT_A_VALUE
            | {(t, "max_items") for t in INSPECTORS})
    found = set()
    for tool, fn in SCHEMAS.items():
        if re.search(r"(?i)(default|trial size)[^.;]*?\d", fn["description"]):
            found.add((tool, None))
        found |= {(tool, p) for p in _described_with_a_value(fn["parameters"].get("properties", {}))}
    return [f"{t}.{p}: names a value no test holds" for t, p in sorted(found - held, key=str)]


def _json_default_problems() -> list:
    """A JSON "default" equals the tool's parameter default, or, where the tool takes None and applies a default of
    defaults.py (and reports it), that default's value; for a user spectrum's ``design_level``, the tool's own rule
    (None is elastic, False; the studio's RSA case editor reads it with ``schema_default``)."""
    from struct_agent.vision.schemas import FloorPlanDraft
    from tests.test_tool_contracts import _runner_tool_map

    applied_none = {("create_frame_model", "units"): D.UNITS.value, ("create_project", "units"): D.UNITS.value,
                    ("apply_seismic_loads", "eccentricity_ratio"): D.ECCENTRICITY_RATIO.value,
                    ("run_response_spectrum", "eccentricity_ratio"): D.ECCENTRICITY_RATIO.value,
                    ("run_response_spectrum", "damping_ratio"): D.MODAL_DAMPING_RATIO.value,
                    ("define_modal_analysis", "num_modes"): D.MODAL_NUM_MODES.value,
                    ("define_response_spectrum_analysis", "modal_combination"): D.MODAL_COMBINATION.value,
                    ("define_response_spectrum_analysis", "damping_ratio"): D.MODAL_DAMPING_RATIO.value,
                    ("define_response_spectrum_analysis", "eccentricity_ratio"): D.ECCENTRICITY_RATIO.value,
                    ("define_response_spectrum_analysis", "design_level"): False,
                    ("create_model_from_plan_draft", "units"): FloorPlanDraft.model_fields["units"].default}
    # Reported, not changed in M2a: the plan draft's support, read by vision/schemas.py
    known = {("create_model_from_plan_draft", "base_support")}
    tool_map = _runner_tool_map()
    problems = []
    for tool, fn in SCHEMAS.items():
        signature = inspect.signature(tool_map[tool]).parameters
        for name, spec in fn["parameters"].get("properties", {}).items():
            if "default" not in spec or (tool, name) in known:
                continue
            given = signature[name].default if name in signature else None
            expected = applied_none[(tool, name)] if given is None and (tool, name) in applied_none else given
            if spec["default"] != expected:
                problems.append(f"{tool}.{name}: schema {spec['default']!r}, applied {expected!r}")
    return problems


def test_every_default_named_in_a_schema_equals_the_applied_value():
    """Every value a description names equals the value the tool applies, in the unit the text states; no description
    names a value that this test does not hold; and every JSON "default" equals the applied value."""
    assert D.INSPECTOR_MAX_ITEMS == 50 and D.ANALYSIS_SORT_BY == "moment"
    inspectors = [f"{t}.max_items" for t in INSPECTORS if "(default 50)" not in _description(t, "max_items")]
    if "(default 'moment')" not in _description("inspect_analysis_results", "sort_by"):
        inspectors.append("inspect_analysis_results.sort_by")
    assert _named_value_problems() + _unheld_named_values() + _json_default_problems() + inspectors == []


def _required_with_a_default(node: Dict[str, Any], path: str) -> list:
    """The parameters of a schema node (and of its nested objects) that are required and carry a JSON "default"."""
    props = node.get("properties", {})
    found = [f"{path}.{name}" for name in node.get("required", []) if "default" in props.get(name, {})]
    for name, spec in props.items():
        found += _required_with_a_default(spec, f"{path}.{name}")
        found += _required_with_a_default(spec.get("items", {}), f"{path}.{name}[]")
    return found


def test_no_required_parameter_has_a_default():
    """A default on a required parameter is an example the model must still send, and it reads as a value the tool
    would apply (run_design.design_case_id 'ACI318_25', run_response_spectrum.analysis_case_id 'RSA_X' before)."""
    found = [p for tool, fn in SCHEMAS.items() for p in _required_with_a_default(fn["parameters"], tool)]
    assert found == []


# ---------------------------------------------------------------------------------------------- preliminary sizing
def test_preliminary_sizing_applies_the_minimums_of_defaults():
    """The step and least dimensions are defaults.py values (metric and US customary sets). A 3 m story gives a
    column of 3/10 = 0.30 m and a 4 m span a beam of 4/14 = 0.29 m: the least column size and beam depth govern."""
    from struct_agent.tools.sizing import SIZING_RULES, preliminary_sizing

    assert SIZING_RULES == {
        "metric": (D.SIZING_STEP_METRIC, D.MIN_BEAM_WIDTH_METRIC, D.MIN_BEAM_DEPTH_METRIC, D.MIN_COLUMN_SIZE_METRIC),
        "us": (D.SIZING_STEP_US, D.MIN_BEAM_WIDTH_US, D.MIN_BEAM_DEPTH_US, D.MIN_COLUMN_SIZE_US)}
    assert [d.value for d in SIZING_RULES["metric"]] == [0.05, 0.25, 0.30, 0.35]
    assert [d.value for d in SIZING_RULES["us"]] == [2.0, 10.0, 12.0, 14.0]
    project = create_frame_model(num_bays=1, bay_width=4.0, num_stories=1, story_height=3.0, fc=27580.0).data["project"]
    sizes = {s["role"]: (s["b"], s["h"]) for s in preliminary_sizing(project).data["sections_sized"]}
    assert sizes == {"column": (0.35, 0.35), "beam": (0.25, 0.3)}


def test_preliminary_sizing_reports_the_minimums_it_applies():
    """The step and the least beam depth always apply; the least beam width and column size only when the caller gives
    none. Each is reported in the set the tool used (US customary for a kip, ft model), in the model units."""
    from struct_agent.tools.sizing import preliminary_sizing

    metric = create_frame_model(num_bays=1, bay_width=4.0, num_stories=1, story_height=3.0, fc=27580.0).data["project"]
    reported = {d["name"]: (d["value"], d["unit"]) for d in preliminary_sizing(metric).data["defaults_applied"]}
    assert reported == {"sizing_step": (0.05, "m"), "min_beam_depth": (0.3, "m"), "min_beam_width": (0.25, "m"),
                        "min_col_dim": (0.35, "m")}
    us = create_frame_model(num_bays=1, bay_width=20.0, num_stories=1, story_height=12.0, fc=576.0,
                            units="kip, ft").data["project"]
    records = preliminary_sizing(us, min_col_dim=1.5).data["defaults_applied"]
    reported = {d["name"]: (d["value"], d["unit"]) for d in records}
    assert reported == {"sizing_step": (pytest.approx(2.0 / 12.0, abs=1e-6), "ft"), "min_beam_depth": (1.0, "ft"),
                        "min_beam_width": (pytest.approx(10.0 / 12.0, abs=1e-6), "ft")}  # 2 in, 12 in, 10 in
    assert next(d for d in records if d["name"] == "min_beam_width")["source"] == D.MIN_BEAM_WIDTH_US.source
    assert "min_col_dim" not in reported  # given by the caller


def test_preliminary_sizing_records_its_defaults_on_the_project_once():
    """The records go to project.defaults_applied (run_design, the reports and the studio read them there) with the
    merge of modify_project: sizing twice leaves one record per (name, applies_to), and a minimum the caller gives
    later removes its record."""
    from struct_agent.tools.sizing import preliminary_sizing

    project = create_frame_model(num_bays=1, bay_width=4.0, num_stories=1, story_height=3.0, fc=27580.0).data["project"]
    before = [(d.name, d.applies_to) for d in project.defaults_applied]
    sizing = ["sizing_step", "min_beam_depth", "min_beam_width", "min_col_dim"]
    for _ in range(2):
        assert preliminary_sizing(project).ok
        keys = [(d.name, d.applies_to) for d in project.defaults_applied]
        assert len(keys) == len(set(keys)) and keys == before + [(name, None) for name in sizing]
    result = preliminary_sizing(project, min_col_dim=0.4)
    assert [d["name"] for d in result.data["defaults_applied"]] == sizing[:3]
    assert [d.name for d in project.defaults_applied][len(before):] == sizing[:3]


# ------------------------------------------------------------------------------------------------- system prompt
def _prompt_defaults() -> list:
    """The defaults DEFAULT_SYSTEM_PROMPT names, as it writes them, from defaults.py in the unit the text states."""
    from struct_agent.unit_text import _number

    def g(default, units: str) -> str:
        return _number(float(default.in_units(units)))

    return [
        f"Default units are '{D.UNITS.value}'",
        f"Grade {g(D.REBAR_FY, 'kip, in')} rebar",  # the grade of ASTM A615 bars is fy in ksi
        f"{g(D.CONCRETE_UNIT_WEIGHT, 'lbf, ft')} pcf concrete",
        f"{g(D.COVER, 'kip, in')} in cover",
        f"{g(D.ALLOWABLE_BEARING_PRESSURE, 'kN, m')} kPa allowable bearing pressure",
        f"{g(D.SOIL_DEPTH, 'kN, m')} m of {g(D.SOIL_UNIT_WEIGHT, 'kN, m')} kN/m³ soil above the footings",
        f"Risk Category {D.RISK_CATEGORY.value}",
    ]


def test_the_defaults_the_system_prompt_names_equal_defaults_py():
    """The prompt is kept byte-identical (MCP_PLAN.md §3.3 plans to pin its hash), so its defaults are written by
    hand: each must equal its defaults.py value, and a changed value fails here."""
    from struct_agent.llm.prompts import DEFAULT_SYSTEM_PROMPT

    assert [text for text in _prompt_defaults() if text not in DEFAULT_SYSTEM_PROMPT] == []


# ------------------------------------------------------------------------------------ plan drafts (vision model)
# The FloorPlanDraft fields that name a default the plan compiler applies: (field, text, default)
DRAFT_NAMED = [
    ("default_col_b", "None = 0.45 m", D.TRIAL_COLUMN_SIZE),
    ("default_col_h", "None = 0.45 m", D.TRIAL_COLUMN_SIZE),
    ("default_beam_b", "None = 0.3 m", D.TRIAL_BEAM_WIDTH),
    ("default_beam_h", "None = 0.5 m", D.TRIAL_BEAM_DEPTH),
    ("fy", "default 60 ksi", D.REBAR_FY),
    ("unit_weight", "default 150 pcf", D.CONCRETE_UNIT_WEIGHT),
    ("cover", "default 1.5 in", D.COVER),
]


def test_plan_draft_descriptions_name_the_applied_defaults():
    """The vision model reads the drafting schemas: each value named after "default" or "None =" equals the default
    the compiler applies (in its reference unit), and no field names a value DRAFT_NAMED does not hold."""
    from pydantic import BaseModel

    from struct_agent.vision import schemas as drafts

    named = {}
    for model in vars(drafts).values():
        if isinstance(model, type) and issubclass(model, BaseModel) and model.__module__ == drafts.__name__:
            for field, info in model.model_fields.items():
                if re.search(r"(?i)(default|None =)[^.;)]*?\d", info.description or ""):
                    named[(model.__name__, field)] = info.description
    held = {("FloorPlanDraft", field) for field, *_ in DRAFT_NAMED}
    assert sorted(set(named) - held) == []
    for field, text, default in DRAFT_NAMED:
        assert text in named[("FloorPlanDraft", field)], field
        assert _number(text) == pytest.approx(float(default.value)), field


# ------------------------------------------------------------------------------------------------- inspect_project
def test_inspect_project_returns_the_listed_fields_in_typed_units():
    project = create_frame_model(num_bays=2, bay_width=20.0, num_stories=1, story_height=12.0, fc=576.0,
                                 units="kip, ft").data["project"]  # 4 ksi = 576 ksf
    data = inspect_project(project).data
    assert data["units"] == project.units.label and data["units"].startswith("kip, ft")
    assert {s["id"]: (s["type"], s["material_id"], s["b"], s["h"]) for s in data["sections"]} == {
        s.id: ("rectangular", s.material_id, s.b, s.h) for s in project.model.sections}
    concrete = next(m for m in data["materials"] if m["type"] == "concrete")
    assert concrete["fc"] == 576.0 and concrete["unit_weight"] == pytest.approx(0.150)  # 150 pcf in kcf
    rebar = next(m for m in data["materials"] if m["type"] == "rebar")
    assert rebar["fy"] == pytest.approx(8640.0)  # 60 ksi in ksf
    assert data["load_patterns"] == [] and data["load_combination_ids"] == [] and data["analysis_case_ids"] == []
    assert data["n_elements"] == 5 and "elements" not in data  # connectivity is not listed

    model = {"dimension": "2D", "vertical_axis": "Y",
             "nodes": [{"id": "1", "x": 0.0, "y": 0.0}, {"id": "2", "x": 0.0, "y": 4.0}],
             "materials": [{"id": "M1", "E": 25e6, "nu": 0.2, "unit_weight": 24.0}],
             "sections": [{"id": "G1", "type": "general", "material_id": "M1", "A": 0.1, "I3": 0.002, "I2": 0.001,
                           "J": 0.003}],
             "elements": [{"id": "E1", "start_node": "1", "end_node": "2", "section_id": "G1"}],
             "supports": [{"node_id": "1", "fixity": "fixed"}]}
    general = inspect_project(create_project(model=model).data["project"]).data
    assert general["sections"] == [{"id": "G1", "type": "general", "material_id": "M1", "A": 0.1, "I3": 0.002,
                                    "I2": 0.001, "J": 0.003}]


def test_inspect_project_counts_the_loads_of_each_case():
    from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations

    project = create_frame_model(num_bays=1, bay_width=6.0, num_stories=1, story_height=3.5, fc=27580.0).data["project"]
    assert apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5, tributary_width=6.0).ok
    assert generate_load_combinations(project).ok
    data = inspect_project(project).data
    for row, lc in zip(data["load_patterns"], project.model.load_patterns):
        assert row == {"id": lc.id, "load_type": lc.load_type, "self_weight_multiplier": lc.self_weight_multiplier,
                       "n_loads": len(lc.point_loads) + len(lc.element_loads) + len(lc.element_point_loads)
                       + len(lc.area_loads) + len(lc.shell_loads)}
    assert data["load_combination_ids"] == [c.id for c in project.model.load_combinations]
    assert len(data["load_combination_ids"]) == data["n_load_combinations"] > 0


# ------------------------------------------------------------------------------------------------ unit weight record
def test_concrete_unit_weight_record_says_it_includes_the_reinforcement():
    """ASCE 7-22 Table C3.1-2 (Commentary, p. 513): 'Concrete, reinforced, stone (including gravel)' 150 pcf; plain
    stone concrete is 144 pcf. The value is unchanged."""
    project = create_frame_model(num_bays=1, bay_width=6.0, num_stories=1, story_height=3.5, fc=27580.0).data["project"]
    record = next(d for d in project.defaults_applied if d.name == "concrete unit_weight")
    assert record.source == "reinforced normal-weight concrete (stone aggregate), ASCE 7-22 Table C3.1-2"
    assert record.value == pytest.approx(23.563, abs=1e-3) and record.unit == "kN/m3"  # 150 pcf
    assert D.CONCRETE_UNIT_WEIGHT.value == 150.0 and D.CONCRETE_UNIT_WEIGHT.unit == "pcf"


def test_rebar_unit_weight_is_the_conventional_steel_unit_weight():
    """490 pcf is the conventional unit weight of steel (the approved default). ASTM A615's nominal bar weights are
    3.40 lb/ft per in^2 of nominal area, 3.40 x 144 = 489.6 pcf: 490 is within 0.1% of it. Every bar of aci318's table
    satisfies weight = 3.40 x pi d^2/4 within 0.2%, its diameters being rounded to 0.001 in."""
    import math

    from aci318.database.bars import BAR_DATABASE

    nominal = 3.40 * 144.0  # pcf
    assert nominal == pytest.approx(489.6)
    assert D.REBAR_UNIT_WEIGHT.value == 490.0 and D.REBAR_UNIT_WEIGHT.unit == "pcf"
    assert D.REBAR_UNIT_WEIGHT.value == pytest.approx(nominal, rel=1e-3)
    assert D.REBAR_UNIT_WEIGHT.source == (
        "conventional unit weight of steel; the ASTM A615 nominal bar weights equal 3.40 lb/ft per in² of nominal "
        "area (489.6 pcf)")
    for size, bar in BAR_DATABASE.items():
        assert bar["weight"] == pytest.approx(3.40 * math.pi * bar["diameter"] ** 2 / 4.0, rel=2e-3), size
    assert D.REBAR_FU.value == 90.0 and D.REBAR_FU.source == (
        "ASTM A615 Grade 60 minimum tensile strength (ASTM table not in references/)")


def test_gravity_case_id_defaults_match_struct_load():
    """DEAD_CASE_ID and LIVE_CASE_ID in defaults.py equal LoadGenerator.apply_gravity_loads defaults (D18)."""
    from struct_load import LoadGenerator

    params = inspect.signature(LoadGenerator.apply_gravity_loads).parameters
    assert D.DEAD_CASE_ID.value == params["dead_case_id"].default
    assert D.LIVE_CASE_ID.value == params["live_case_id"].default


def test_c16_pattern_report():
    from struct_core import LoadPattern

    project = create_frame_model(num_bays=1, bay_width=6.0, num_stories=1, story_height=3.5, fc=27580.0).data["project"]
    project.model.load_patterns = [LoadPattern(id="D", load_type="dead", self_weight_multiplier=0.5)]
    assert inspect_project(project).data["load_patterns"][0]["self_weight_multiplier"] == 0.5
    from struct_agent.tools.loads import apply_self_weight

    field = SCHEMAS["apply_self_weight"]["parameters"]["properties"]["self_weight_multiplier"]
    assert field["type"] == "number" and "0 = none, 1 = full self-weight" in field["description"]
    for scale in (1.2, 0.0):
        result = apply_self_weight(project, target_case_id="D", self_weight_multiplier=scale)
        assert result.ok and result.data["patterns"] == [{"id": "D", "self_weight_multiplier": scale}]
        assert bool(project.model.load_patterns[0].element_loads) == (scale > 0)


@pytest.mark.parametrize("form", ["object", "empty", "dictionary", "stated"])
def test_create_project_reports_the_unit_default_once_whenever_no_units_are_stated(form: str) -> None:
    """The unit system of a project created without units is the conventional default of defaults.py, and the result
    reports it once. Before D27 S1 review, a StructuralModel object or the empty model took the Project(units="kN, m") default
    silently; a model dictionary already reported it."""
    from struct_core import Node, StructuralModel

    args: Dict[str, Any] = {
        "object": {"structural_model": StructuralModel(nodes=[Node(id="1", x=0.0, y=0.0)])},
        "empty": {},
        "dictionary": {"model": {"nodes": []}},
        "stated": {"structural_model": StructuralModel(nodes=[Node(id="1", x=0.0, y=0.0)]), "units": "kip, in"},
    }[form]
    res = create_project(**args)
    assert res.ok, res.error
    project = res.data["project"]
    recorded = [d for d in project.defaults_applied if d.name == D.UNITS.name]
    if form == "stated":
        assert project.units.short_label == "kip, in" and recorded == []
        return
    assert project.units.short_label == "kN, m"
    assert [(d.value, d.source) for d in recorded] == [(D.UNITS.value, D.UNITS.source)]
    assert [d["name"] for d in res.data["defaults_applied"]].count(D.UNITS.name) == 1
