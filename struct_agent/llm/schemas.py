"""
OpenAI-compatible JSON Schema definitions for all struct_agent engineering tools.

These schemas are passed to any function-calling capable LLM (OpenAI, Gemini, Claude, Ollama).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from struct_core import BAR_COATING_LABELS, BEAM_SUPPORT_MOMENT_LABELS, DEFLECTION_CATEGORY_LABELS, PATTERN_DIRECTIONS, VALID_LOAD_TYPES
from struct_link.backends.csi.edits import NEW_LOAD_DIRECTIONS, PATTERN_TYPE_LABELS
from struct_link.backends.csi.results_read import COMBO_TYPES
from struct_load import OCCUPANCY_LIVE_LOADS

from .. import defaults as D
from ..defaults import DESIGN_CODE
from ..tools.result_filters import ANALYSIS_MEMBER_TYPES, ANALYSIS_SORT_FIELDS, DESIGN_MEMBER_TYPES
from ..tools.section_split import SPLIT_WAYS
from ..unit_text import sizing_minimum_text, value_text

# Enumerations of the edit tools, from the closed maps of struct_link (MODEL_EDITS_PLAN.md §5)
PATTERN_TYPES = [PATTERN_TYPE_LABELS[code] for code in sorted(PATTERN_TYPE_LABELS)]
DIRECTIONS = list(NEW_LOAD_DIRECTIONS)
COMBO_TYPE_NAMES = [COMBO_TYPES[code] for code in sorted(COMBO_TYPES)]

_SEISMIC_WEIGHT_DESC = (
    "seismic_weight: the effective seismic weight W of ASCE 7-22 §12.7.2 per horizontal direction, "
    "computed from the mass source of the analysis (that of `modal_case_id`, else a named mass source; a model "
    "without one is refused) above the base: the dead load plus only the load patterns the "
    "mass source includes (storage live at 25%, partitions, permanent equipment, snow at 15% where "
    "p_f > 45 psf, roof-garden loads). A §12.7.2 item without a load pattern in the mass source is not "
    "included. It is not total_dead_load."
)
# ELF seismic weight selection
_ELF_SEISMIC_WEIGHT_DESC = (
    "seismic_weight: the effective seismic weight W of ASCE 7-22 §12.7.2 per horizontal direction above the base, "
    "from mass_source_id or a stated §12.7.2 selection."
)
# The pattern lists of a stated §12.7.2 selection of apply_seismic_loads (C6): by load type unless listed
_ELF_PATTERN_LIST_DESC = (
    "{what}. Omit it to take the patterns of load type '{load_type}'; a list is used exactly (an empty list: none). "
    "Refused with mass_source_id."
)
# P11 (MCP_PLAN.md §3.3): what the dynamic analysis tools say about their model check, as run_analysis does
_VALIDATION_DESC = (
    "It runs validate_model first: an error in what the analysis reads refuses it, with the validation's messages; an "
    "error the analysis does not read (e.g. a group, a story name, a design-only section input) is reported in "
    "warnings and the analysis runs. A model that can move without resistance is refused with the error type "
    "'unstable_model', which names a joint and the direction."
)

# Defaults named in the descriptions, built from the values the tools apply (unit_text), never written by hand
_COVER = value_text(D.COVER, "kN, m")
_UNIT_WEIGHT = value_text(D.CONCRETE_UNIT_WEIGHT, "kip, ft", "kN, m")
_UNITS_DESC = f"Canonical engineering unit pair, e.g. 'kN, m' or 'kip, in' (default: {value_text(D.UNITS)})"
_MATERIAL_TYPE_DESC = (f"'concrete' (needs fc), 'rebar' (reinforcing steel, {D.REBAR_FY.source} unless fy is given) "
                       f"or 'elastic' (needs E)")
_MATERIAL_UNIT_WEIGHT_DEFAULTS = (f"default {value_text(D.CONCRETE_UNIT_WEIGHT)} concrete, "
                                  f"{value_text(D.REBAR_UNIT_WEIGHT)} steel")
_SECTION_COVER_DESC = ("Clear cover of a concrete section in the model length unit. Give it only when the user states "
                       f"a cover; without it a resized section keeps its cover and a new section takes the default "
                       f"{_COVER}")


# Filter arguments of the result inspectors (tools/result_filters.py; MCP_PLAN.md §2.6, M2a)
def _filter_properties(member_types: tuple) -> Dict[str, Any]:
    return {
        "element_ids": {"type": "array", "items": {"type": "string"},
                        "description": "Only these members (IDs of the result, e.g. a beam 'BX_1_1_2' or a footing)"},
        "stories": {"type": "array", "items": {"type": "string"},
                    "description": "Only the members of these stories, by story name (a column belongs to the story "
                                   "at its top, a beam to the level it frames, a footing to the base level)"},
        "member_types": {"type": "array", "items": {"type": "string", "enum": list(member_types)},
                         "description": "Only these member types"},
        "max_items": {"type": "integer",
                      "description": f"Most members to list, governing first (default {D.INSPECTOR_MAX_ITEMS}). The "
                                     "result's filter record counts the matching members left out and says how to "
                                     "list them."},
    }

_EXISTING_LOADS = {
    "type": "string", "enum": ["replace", "add"],
    "description": "Omit to refuse other loads. 'replace' deletes the pattern's other loads. 'add' keeps them "
                   "and may double count if they describe the same load. Ask the user before choosing.",
}



# The seismic parameters of an ELF pattern or of the design block of a response spectrum case (D27 S3a,
# struct_core.SeismicDesignParameters); a value left out is filled from Project.seismic_criteria
_SEISMIC_PARAMETERS_SCHEMA = {
    "type": "object",
    "properties": {
        "sds": {"type": "number", "description": "S_DS (g)"},
        "sd1": {"type": "number", "description": "S_D1 (g)"},
        "s1": {"type": "number", "description": "S_1 (g)"},
        "tl": {"type": ["number", "null"], "description": "T_L (s); null: not given (periods above 4 s refused)"},
        "importance_factor": {"type": "number", "description": "I_e (Table 1.5-2)"},
        "system_type": {"type": "string", "description": "Seismic force-resisting system key (e.g. 'rc_smf')"},
        "r_factor": {"type": "number", "description": "R (Table 12.2-1)"},
        "cd": {"type": "number", "description": "C_d (Table 12.2-1)"},
    },
    "additionalProperties": False,
}

# S_DS, S_D1 and T_L of an ASCE 7-22 two-period spectrum function: the same parameters, the same null
_TWO_PERIOD_PARAMETERS_SCHEMA = {
    **_SEISMIC_PARAMETERS_SCHEMA,
    "properties": {name: _SEISMIC_PARAMETERS_SCHEMA["properties"][name] for name in ("sds", "sd1", "tl")},
}

ENGINEERING_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "create_frame_model",
            "description": f"Create a fully connected 2D or 3D multi-bay, multi-story reinforced concrete frame with grid nodes, columns, beams and supports. The concrete strength fc is required; rebar ({D.REBAR_FY.source}), unit weight ({value_text(D.CONCRETE_UNIT_WEIGHT)}), clear cover ({value_text(D.COVER)}) and the trial member sizes take documented defaults when not given, and the result lists every default used.",
            "parameters": {
                "type": "object",
                "properties": {
                    "num_bays": {"type": "integer", "description": "Number of horizontal bays (or give bay_widths_x)"},
                    "bay_width": {"type": "number", "description": "Uniform bay width in model length units (or give bay_widths_x)"},
                    "num_stories": {"type": "integer", "description": "Number of vertical stories (or give story_heights)"},
                    "story_height": {"type": "number", "description": "Uniform story height in model length units (or give story_heights)"},
                    "dimension": {"type": "string", "enum": ["2d", "3d"], "description": "Dimensionality: '2d' for plane frame, '3d' for space frame", "default": "2d"},
                    "support_type": {"type": "string", "enum": ["fixed", "pinned"], "description": "Base boundary conditions", "default": "fixed"},
                    "title": {"type": "string", "description": "Project title (e.g. '2-Bay 2-Story RC Frame')"},
                    "col_b": {"type": "number", "description": f"Column cross-section width in model length units (trial size {value_text(D.TRIAL_COLUMN_SIZE)} when omitted)"},
                    "col_h": {"type": "number", "description": f"Column cross-section depth in model length units (trial size {value_text(D.TRIAL_COLUMN_SIZE)} when omitted)"},
                    "beam_b": {"type": "number", "description": f"Beam cross-section width in model length units (trial size {value_text(D.TRIAL_BEAM_WIDTH)} when omitted)"},
                    "beam_h": {"type": "number", "description": f"Beam cross-section depth in model length units (trial size {value_text(D.TRIAL_BEAM_DEPTH)} when omitted)"},
                    "bays_x": {"type": "integer", "description": "Number of bays along X axis (for 3D or 2D, defaults to num_bays)"},
                    "bays_y": {"type": "integer", "description": "Number of bays along Y axis (for 3D, defaults to num_bays)"},
                    "bay_width_x": {"type": "number", "description": "Bay width along X axis in model length units (defaults to bay_width)"},
                    "bay_width_y": {"type": "number", "description": "Bay width along Y axis in model length units (defaults to bay_width)"},
                    "bay_widths_x": {"type": "array", "items": {"type": "number"}, "description": "Non-uniform bay widths along X in model length units, left to right, one value per bay; overrides num_bays/bay_width"},
                    "bay_widths_y": {"type": "array", "items": {"type": "number"}, "description": "Non-uniform bay widths along Y for 3D frames in model length units, one value per bay; overrides bays_y/bay_width_y"},
                    "story_heights": {"type": "array", "items": {"type": "number"}, "description": "Story heights in model length units from the ground story up, one value per story; overrides num_stories/story_height"},
                    "fc": {"type": "number", "description": "Concrete compressive strength f'c, strictly in the model stress unit (e.g. kPa for 'kN, m'; ksi for 'kip, in'). Required."},
                    "fy": {"type": "number", "description": f"Longitudinal rebar yield strength fy in the model stress unit (default {D.REBAR_FY.source}, {value_text(D.REBAR_FY)})"},
                    "fyt": {"type": "number", "description": "Transverse (tie / stirrup) rebar yield strength in the model stress unit (default fy)"},
                    "unit_weight": {"type": "number", "description": f"Concrete unit weight in the model weight-density unit (kN/m3 for 'kN, m'; kcf, i.e. pcf / 1000, for 'kip, ft'). Default {_UNIT_WEIGHT}"},
                    "cover": {"type": "number", "description": f"Clear cover to the ties / stirrups in the model length unit. Give it only when the user states a cover; otherwise omit it (default {_COVER})"},
                    "rigid_diaphragm": {"type": "boolean", "description": "Optional rigid floor diaphragm override on 3D frames: omit for automatic ASCE 7-22 §12.3.1.2 eligibility check, pass false to opt out, or pass true to force rigid Z diaphragms on 3D floors."},
                    "slab_type": {"type": "string", "enum": ["concrete_slab", "concrete_filled_metal_deck", "untopped_metal_deck", "wood"], "description": "Floor slab construction type used to evaluate ASCE 7-22 §12.3.1.2 rigid diaphragm eligibility on 3D models."},
                    "diaphragm_opening_ratio": {"type": "number", "description": "Largest floor diaphragm cutout/opening area fraction in [0.0, 1.0] for ASCE 7-22 Table 12.3-1 Type 3 discontinuity check."},
                    "units": {"type": "string", "description": _UNITS_DESC, "default": D.UNITS.value},
                },
                "required": ["fc"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_model_from_plan_draft",
            "description": "Create a complete, exact 3D structural model from an architectural or structural floor plan and grid draft. Use this tool when interpreting drawings (PDF, PNG, JPG) or reading structural plans with grid lines, dimensions, story heights, columns, and beams.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Project title (e.g. 'Office Building Structural Frame')"},
                    "units": {"type": "string", "description": f"Unit system specification, e.g. 'kN, m' or 'kip, in' (default: {value_text(D.UNITS)})", "default": D.UNITS.value},
                    "x_grids": {
                        "type": "array",
                        "description": "Grid lines along X axis (e.g. A, B, C or 1, 2, 3) with exact dimension coordinates",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "Grid line callout (e.g. 'A', 'B', '1')"},
                                "coordinate": {"type": "number", "description": "Exact coordinate value along X axis"},
                            },
                            "required": ["name", "coordinate"],
                        },
                    },
                    "y_grids": {
                        "type": "array",
                        "description": "Grid lines along Y axis (e.g. 1, 2, 3 or A, B, C) with exact dimension coordinates",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "Grid line callout (e.g. '1', '2', '3')"},
                                "coordinate": {"type": "number", "description": "Exact coordinate value along Y axis"},
                            },
                            "required": ["name", "coordinate"],
                        },
                    },
                    "stories": {
                        "type": "array",
                        "description": "Vertical stories from bottom to top. Story heights must be confirmed from elevations or user prompt.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "Story name (e.g. 'Story 1', 'Roof')"},
                                "height": {"type": "number", "description": "Story height (in meters or feet depending on units)"},
                            },
                            "required": ["name", "height"],
                        },
                    },
                    "columns": {
                        "type": "array",
                        "description": "Optional specific column locations at grid intersections. If omitted or empty, columns are placed at all grid intersections.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "grid_x": {"type": "string", "description": "X grid line name"},
                                "grid_y": {"type": "string", "description": "Y grid line name"},
                                "section_b": {"type": "number", "description": "Column width (optional)"},
                                "section_h": {"type": "number", "description": "Column depth (optional)"},
                            },
                            "required": ["grid_x", "grid_y"],
                        },
                    },
                    "beams": {
                        "type": "array",
                        "description": "Optional specific beam lines connecting grid points. If omitted or empty, beams are framed along all continuous grid lines on each floor.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "start_grid_x": {"type": "string"},
                                "start_grid_y": {"type": "string"},
                                "end_grid_x": {"type": "string"},
                                "end_grid_y": {"type": "string"},
                                "section_b": {"type": "number"},
                                "section_h": {"type": "number"},
                            },
                            "required": ["start_grid_x", "start_grid_y", "end_grid_x", "end_grid_y"],
                        },
                    },
                    "default_col_b": {"type": "number", "description": f"Width of every column without its own section_b, in model length units (default {value_text(D.TRIAL_COLUMN_SIZE)})"},
                    "default_col_h": {"type": "number", "description": f"Depth of every column without its own section_h, in model length units (default {value_text(D.TRIAL_COLUMN_SIZE)})"},
                    "default_beam_b": {"type": "number", "description": f"Width of every beam without its own section_b, in model length units (default {value_text(D.TRIAL_BEAM_WIDTH)})"},
                    "default_beam_h": {"type": "number", "description": f"Depth of every beam without its own section_h, in model length units (default {value_text(D.TRIAL_BEAM_DEPTH)})"},
                    "fc": {"type": "number", "description": "Concrete compressive strength f'c, strictly in the draft's stress unit (e.g. kPa for 'kN, m'). Required."},
                    "fy": {"type": "number", "description": f"Longitudinal rebar yield strength in the draft's stress unit (default {D.REBAR_FY.source}, {value_text(D.REBAR_FY)})"},
                    "fyt": {"type": "number", "description": "Transverse rebar yield strength in the draft's stress unit (default fy)"},
                    "unit_weight": {"type": "number", "description": f"Concrete unit weight in the draft's weight-density unit (kN/m3 for 'kN, m'; kcf, i.e. pcf / 1000, for 'kip, ft'). Default {_UNIT_WEIGHT}"},
                    "cover": {"type": "number", "description": f"Clear cover to the ties / stirrups in the model length unit. Give it only when the user states a cover; otherwise omit it (default {_COVER})"},
                    "rigid_diaphragm": {"type": "boolean", "description": "Optional rigid floor diaphragm override on 3D buildings: omit for automatic ASCE 7-22 §12.3.1.2 eligibility check, pass false to opt out, or pass true to force rigid Z diaphragms."},
                    "slab_type": {"type": "string", "enum": ["concrete_slab", "concrete_filled_metal_deck", "untopped_metal_deck", "wood"], "description": "Floor slab construction type used to evaluate ASCE 7-22 §12.3.1.2 rigid diaphragm eligibility."},
                    "diaphragm_opening_ratio": {"type": "number", "description": "Largest floor diaphragm cutout/opening area fraction in [0.0, 1.0] for ASCE 7-22 Table 12.3-1 Type 3 discontinuity check."},
                    "base_support": {"type": "string", "enum": ["fixed", "pinned"], "default": "fixed"},
                },
                "required": ["x_grids", "y_grids", "stories", "fc"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_project",
            "description": "Initialize a new structural engineering Project container, optionally populated with complete structural model geometry (nodes, elements, materials, sections, supports).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Project title (e.g. '2-Story RC Office Frame')"},
                    "author": {"type": "string", "description": "Engineer or author name"},
                    "units": {"type": "string", "description": _UNITS_DESC, "default": D.UNITS.value},
                    "dimension": {"type": "string", "enum": ["2D", "3D"], "description": "Model dimension: '2D' (X-Y plane) or '3D' (X-Y-Z space)."},
                    "model": {
                        "type": "object",
                        "description": "Structured structural model specification with nodes, elements, materials, sections, and supports.",
                        "properties": {
                            "nodes": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string", "description": "Node identifier"},
                                        "x": {"type": "number", "description": "X coordinate in the model length unit"},
                                        "y": {"type": "number", "description": "Y coordinate in the model length unit"},
                                        "z": {"type": "number", "description": "Z coordinate in the model length unit", "default": 0.0},
                                    },
                                    "required": ["id", "x", "y"],
                                },
                            },
                            "elements": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string", "description": "Element identifier (e.g. 'C1', 'B1')"},
                                        "type": {"type": "string", "enum": ["beam", "truss"], "default": "beam"},
                                        "start_node": {"type": "string", "description": "Start node ID"},
                                        "end_node": {"type": "string", "description": "End node ID"},
                                        "section_id": {"type": "string", "description": "Cross-section ID (the section carries the material)"},
                                    },
                                    "required": ["id", "start_node", "end_node", "section_id"],
                                },
                            },
                            "materials": {
                                "type": "array",
                                "description": "Materials, in the model units: concrete (type 'concrete', fc), reinforcing steel (type 'rebar'), or elastic (E)",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                    "id": {"type": "string", "description": "Material identifier (e.g. 'C35', 'A615Gr60')"},
                                    "type": {"type": "string", "enum": ["concrete", "rebar", "elastic"], "description": _MATERIAL_TYPE_DESC},
                                    "fc": {"type": "number", "description": "Concrete compressive strength f'c (project stress unit)"},
                                    "fy": {"type": "number", "description": "Rebar yield strength fy (project stress unit)"},
                                    "fu": {"type": "number", "description": "Rebar tensile strength fu"},
                                    "E": {"type": "number", "description": f"Elastic modulus (default for concrete: from f'c, ACI 318-25 §19.2.2.1; for rebar {value_text(D.REBAR_E)})"},
                                    "nu": {"type": "number", "description": "Poisson's ratio"},
                                    "unit_weight": {"type": "number", "description": f"Unit weight in the project weight-density unit (kN/m3 for 'kN, m'; kcf, i.e. pcf / 1000, for 'kip, ft'); {_MATERIAL_UNIT_WEIGHT_DEFAULTS}"},
                                    },
                                    "required": ["id"],
                                },
                            },
                            "sections": {
                                "type": "array",
                                "description": f"Cross-sections, model length units: rectangular (b, h), circular (d) or general (A, I3, I2, J); each with its material_id. Concrete sections take {D.REBAR_FY.source} rebar and {value_text(D.COVER)} cover unless given.",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string"},
                                        "type": {"type": "string", "enum": ["rectangular", "circular", "general"]},
                                        "b": {"type": "number"},
                                        "h": {"type": "number"},
                                        "d": {"type": "number"},
                                        "A": {"type": "number"},
                                        "I3": {"type": "number"},
                                        "I2": {"type": "number"},
                                        "J": {"type": "number"},
                                    "material_id": {"type": "string", "description": "The section's material (required for a new section)"},
                                    "rebar_material_id": {"type": "string", "description": "Longitudinal rebar material of a concrete section"},
                                    "transverse_rebar_material_id": {"type": "string", "description": "Tie / stirrup rebar material of a concrete section"},
                                    "cover": {"type": "number", "description": _SECTION_COVER_DESC},
                                    },
                                    "required": ["id", "material_id"],
                                },
                            },
                            "supports": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "node_id": {"type": "string", "description": "Target node ID"},
                                        "fixity": {"type": "string", "enum": ["fixed", "pinned", "roller"], "default": "fixed"},
                                        "kx": {"type": "number", "description": "Translational spring along X in model units (force/length)"},
                                        "ky": {"type": "number", "description": "Translational spring along Y in model units (force/length)"},
                                        "kz": {"type": "number", "description": "Translational spring along Z in model units (force/length)"},
                                        "krx": {"type": "number", "description": "Rotational spring about X in model units (moment/rad)"},
                                        "kry": {"type": "number", "description": "Rotational spring about Y in model units (moment/rad)"},
                                        "krz": {"type": "number", "description": "Rotational spring about Z in model units (moment/rad)"},
                                    },
                                    "required": ["node_id"],
                                },
                            },
                            "base_elevation": {
                                "type": "number",
                                "description": "Base datum elevation in model length units (optional; no default of 0)",
                            },
                            "stories": {
                                "type": "array",
                                "description": "Named story levels above base (each with name and elevation in model length units)",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string", "description": "Story name (e.g. 'Story1', 'Roof')"},
                                        "elevation": {"type": "number", "description": "Story elevation in model length units"},
                                    },
                                    "required": ["name", "elevation"],
                                },
                            },
                            "diaphragms": {
                                "type": "array",
                                "description": "Optional rigid floor diaphragms for 3D models (rigid constraints on coplanar joints).",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string", "description": "Diaphragm identifier (e.g. 'D1')"},
                                        "name": {"type": "string", "description": "Optional diaphragm name"},
                                        "node_ids": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                            "description": "Coplanar constrained node IDs (at least 2)",
                                        },
                                        "axis": {"type": "string", "enum": ["z", "x", "y"], "default": "z"},
                                        "rigidity": {"type": "string", "enum": ["rigid"], "default": "rigid"},
                                    },
                                    "required": ["id", "node_ids"],
                                },
                            },
                        },
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_project",
            "description": "Inspect the active Project: title, author, and units; the counts of nodes, elements, materials, sections, supports, load patterns, load combinations, analysis cases, and stored analysis, design, and detailing results; the sections (id, type, material, dimensions in the model length unit), the materials (id, type, E, f'c or fy and fu, unit weight; model units), the load patterns (id, load type, number of loads, self_weight_multiplier where 0 = none, 1 = full self-weight), the load combination IDs, the analysis case IDs, and the diaphragms. Element connectivity is not listed.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_project_units",
            "description": "Convert an existing project to a different unit system (e.g. from 'kip, in' to 'kN, m'). Automatically converts coordinates, loads, sections, materials, and results if convert_existing is True. Note: Declare initial units for new models directly via create_project or create_frame_model.",
            "parameters": {
                "type": "object",
                "properties": {
                    "units": {"type": "string", "description": "Target canonical unit pair, e.g. 'kN, m' or 'kip, in'"},
                    "convert_existing": {"type": "boolean", "description": "Whether to convert existing numeric coordinates, loads, and properties (default: True)", "default": True},
                },
                "required": ["units"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "split_section",
            "description": "Split a section into several sections with the same properties, so that its members can then be resized apart with modify_project. The section is the group of members that are resized together. No member changes its size, material, or cover. by='story' gives one section per story (<section>_<story>), or one per list of stories (<section>_<first>-<last>); by='beam_line' gives one section per continuous beam line (<section>_L1, _L2, ...), so that no line gets a step in depth, and needs a section that only beams use; by='members' gives the named members the section new_section_id. A section that no member uses afterwards is removed. A split that is refused changes nothing. The result lists each new section with its members, and the beam lines that then have more than one section: a later resize of one of them gives the line a step. Call it only when the user asked for the split or agreed to it. Run the analysis and the design again afterwards.",
            "parameters": {
                "type": "object",
                "properties": {
                    "section_id": {"type": "string", "description": "ID of the section to split"},
                    "by": {"type": "string", "enum": list(SPLIT_WAYS), "description": "How the members are grouped"},
                    "stories": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "string"}},
                        "description": "Only with by='story': lists of story names, one new section per list, e.g. [[\"Story1\", \"Story2\"], [\"Story3\"]]. Members of stories that are not listed keep the old section. Omit it for one section per story. A column belongs to the story at its top, a beam to the level it frames.",
                    },
                    "element_ids": {"type": "array", "items": {"type": "string"}, "description": "Only with by='members': the members that get the new section"},
                    "new_section_id": {"type": "string", "description": "Only with by='members': the ID of the new section"},
                },
                "required": ["section_id", "by"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "modify_project",
            "description": "Modify the active structural model: update or enlarge cross-sections (rectangular, circular, or general shapes) for iterative reflection and member optimization loops, reassign members to different sections, or update materials. A section owns its material: to change a member's concrete, change its section's material (or the material itself). Values are strictly in the project units. The member self-weight and the ELF story forces follow the change at the next analysis, which recomputes them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sections": {
                        "type": "array",
                        "description": "Cross-sections to update or create (supports rectangular, circular, or general profiles)",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string", "description": "ID of an existing section to resize, as listed in the model creation result's section_ids (e.g. 'COL', 'BEAM'). Resizing keeps the ID. A new ID must be assigned to members via member_assignments in the same call."},
                                "type": {"type": "string", "enum": ["rectangular", "circular", "general"], "description": "Optional section shape type (default: inferred from provided dimensions)"},
                                "b": {"type": "number", "description": "Width in the model length unit (for rectangular sections)"},
                                "h": {"type": "number", "description": "Depth/height in the model length unit (for rectangular sections)"},
                                "d": {"type": "number", "description": "Diameter in the model length unit (for circular sections)"},
                                "A": {"type": "number", "description": "Cross-sectional area in length^2 of the model units (for general sections)"},
                                "I3": {"type": "number", "description": "Major axis second moment of area in length^4 of the model units (for general sections)"},
                                "I2": {"type": "number", "description": "Minor axis second moment of area in length^4 of the model units (for general sections)"},
                                "J": {"type": "number", "description": "Torsional constant in length^4 of the model units (for general sections)"},
                                "material_id": {"type": "string", "description": "The section's material (required for a new section)"},
                                "rebar_material_id": {"type": "string", "description": "Longitudinal rebar material of a concrete section"},
                                "transverse_rebar_material_id": {"type": "string", "description": "Tie / stirrup rebar material of a concrete section"},
                                "cover": {"type": "number", "description": _SECTION_COVER_DESC},
                            },
                            "required": ["id"],
                        },
                    },
                    "member_assignments": {
                        "type": "array",
                        "description": "Optional member reassignments to different section profiles",
                        "items": {
                            "type": "object",
                            "properties": {
                                "element_ids": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "List of element IDs (e.g. ['C1', 'C2'])",
                                },
                                "section_id": {"type": "string", "description": "Target cross-section ID to assign"},
                            },
                            "required": ["element_ids", "section_id"],
                        },
                    },
                    "materials": {
                        "type": "array",
                        "description": "Optional materials to update or add",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string", "description": "Material identifier (e.g. 'C35', 'A615Gr60')"},
                                "type": {"type": "string", "enum": ["concrete", "rebar", "elastic"], "description": _MATERIAL_TYPE_DESC},
                                "fc": {"type": "number", "description": "Concrete compressive strength f'c strictly in the model stress unit"},
                                "fy": {"type": "number", "description": "Rebar yield strength fy strictly in the model stress unit"},
                                "fu": {"type": "number", "description": "Rebar tensile strength fu strictly in the model stress unit"},
                                "E": {"type": "number", "description": f"Elastic modulus in the model stress unit (default for concrete: from f'c, ACI 318-25 §19.2.2.1; for rebar {value_text(D.REBAR_E)})"},
                                "nu": {"type": "number", "description": "Poisson's ratio"},
                                "unit_weight": {"type": "number", "description": f"Unit weight in the model weight-density unit (kN/m3 for 'kN, m'; kcf, i.e. pcf / 1000, for 'kip, ft'); {_MATERIAL_UNIT_WEIGHT_DEFAULTS}"},
                            },
                            "required": ["id"],
                        },
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "define_rigid_diaphragms",
            "description": (
                "Define a rigid floor diaphragm (axis 'Z') on named stories of a 3D model, joining the joints at each "
                "story elevation; the diaphragms of the other stories are kept. Reports the ASCE 7-22 §12.3.1.2 "
                "conditions of each story (concrete slab or concrete-filled metal deck, span-to-depth ratio <= 3, no "
                "Table 12.3-1 Type 2-5 horizontal irregularity) as met, not met, or not checked with the reason. The "
                "diaphragms are defined as asked even when a condition is not met; report that condition to the "
                "engineer. Refused for a model without named stories, for an unknown story name, and for a listed story that "
                "cannot take a diaphragm (fewer than two joints above the base at its elevation, or a joint with a "
                "fixed in-plane restraint)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "story_ids": {
                        "anyOf": [
                            {"type": "array", "items": {"type": "string"}, "minItems": 1},
                            {"type": "string", "enum": ["all"]},
                        ],
                        "description": (
                            "Story names (the model's stories), or 'all' for every named story above the base. The base "
                            "level is not part of 'all'. With 'all', a story that cannot take a diaphragm is skipped "
                            "and reported with its reason; the call is refused only when no story can."
                        ),
                    },
                    "slab_type": {"type": "string", "enum": ["concrete_slab", "concrete_filled_metal_deck", "untopped_metal_deck", "wood"], "description": "Floor slab construction, for the §12.3.1.2 construction condition; when omitted that condition is reported as not checked."},
                    "diaphragm_opening_ratio": {"type": "number", "description": "Largest slab opening area over the gross enclosed diaphragm area (0 to 1), for Table 12.3-1 Type 3; when omitted, Type 3 is judged from framed bay cutouts on a stated concrete slab and is otherwise not checked."},
                },
                "required": ["story_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "preliminary_sizing",
            "description": "Give the frame's column and beam sections rule-of-thumb starting sizes, keeping their IDs and materials: beams h = longest span / 14 and b = 0.55 h; square columns = tallest story / 10; rounded up to 0.05 m (2 in for US units). The member self-weight and the ELF story forces follow the new sizes at the next analysis. Not for redesign after a design check.",
            "parameters": {
                "type": "object",
                "properties": {
                    "min_beam_width": {"type": "number", "description": f"Least beam width, model length unit (default {sizing_minimum_text(D.MIN_BEAM_WIDTH_METRIC, D.MIN_BEAM_WIDTH_US)})"},
                    "min_col_dim": {"type": "number", "description": f"Least column dimension, model length unit (default {sizing_minimum_text(D.MIN_COLUMN_SIZE_METRIC, D.MIN_COLUMN_SIZE_US)})"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_gravity_loads",
            "description": "Calculate and apply building-code-compliant gravity dead and live loads per ASCE 7 / IBC based on building occupancy. The member self-weight goes into the dead pattern and the superimposed dead load into its own pattern (super_dead_case_id). Returns total_dead_load: the unfactored dead-load resultant (member self-weight plus superimposed dead load) over the whole model including the base, and total_super_dead_load, the superimposed dead part. It is not the seismic weight (seismic_weight). The generated mass source MS_ASCE7 follows the new patterns (reported in messages).",
            "parameters": {
                "type": "object",
                "properties": {
                    "existing_loads": _EXISTING_LOADS,
                    "occupancy": {
                        "type": "string",
                        "description": "ASCE 7-22 Table 4.3-1 occupancy (sets the live load; 'office' adds the 15 psf partition allowance)",
                        "enum": list(OCCUPANCY_LIVE_LOADS),
                    },
                    "tributary_width": {"type": "number", "description": "Tributary width (model length units) for converting floor pressure to line loads; required for 2D frames, omit for 3D two-way floor panels"},
                    "one_way_span": {"type": "string", "enum": ["x", "y"], "description": "One-way slab span direction ('x' or 'y') for 3D frames; perpendicular beams receive load based on bay spacing."},
                    "superimposed_dead": {"type": "number", "description": "Superimposed (floor) dead load pressure, strictly in the model pressure unit (kPa for 'kN, m'; ksf, i.e. psf / 1000, for 'kip, ft'); 0 for none. Required."},
                    "custom_live_load": {"type": "number", "description": "Live load pressure override in the model pressure unit; replaces the occupancy table value"},
                    "partition_weight": {"type": "number", "description": "Partition weight included in the effective seismic weight (ASCE 7-22 §12.7.2 item 2), model pressure unit. A given value > 0 is a provision for partitions; §4.3.2 also requires one for occupancies with a partition allowance (office) whose specified live load (Table 4.3-1, without the partition allowance, or custom_live_load) is below 80 psf (3.83 kPa). Where either applies, the §12.7.2 item 2 minimum of 10 psf (0.48 kPa) is used when omitted and a smaller value is raised to it (reported in messages); elsewhere no partition weight is included."},
                    "two_way": {"type": "boolean", "description": "Force two-way (45-degree yield-line) floor panel distribution in 3D frames"},
                    "include_self_weight": {"type": "boolean", "description": "Whether to automatically compute and apply member self-weight", "default": True},
                    "allow_partial_floor": {"type": "boolean", "description": "Whether to allow floor panels that are not fully closed without raising an error", "default": False},
                    "dead_case_id": {"type": "string", "description": "Load pattern for the member self-weight; 'Dead' when omitted. A new ID creates a dead pattern. An existing pattern must be dead (super_dead is allowed only without self-weight)."},
                    "live_case_id": {"type": "string", "description": "Load pattern for the live load; 'Live' when omitted. A new ID creates a live pattern. An existing pattern must be of type live."},
                    "partition_case_id": {"type": "string", "description": "Load pattern for the partition weight (seismic weight only); 'PartitionWeight' when omitted. An existing pattern must be of type partition."},
                    "super_dead_case_id": {"type": "string", "description": f"Load pattern for the superimposed dead load (load type super_dead); {D.SUPER_DEAD_CASE_ID.value!r} when omitted (reported in defaults_applied). A new ID creates it; an existing pattern must be of type super_dead or dead. The ID of the dead pattern puts the superimposed dead load with the self-weight."},
                },
                "required": ["occupancy", "superimposed_dead"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_aci_stiffness_modifiers",
            "description": "Clear concrete section and frame I2/I3. aci_cracked sets concrete frame factors "
                           "per ACI 318-25 Table 6.6.3.1.1(a), treating braces as columns. gross leaves both "
                           "levels at unity. Preserves other properties. Run before concrete design and drift analysis.",
            "parameters": {
                "type": "object",
                "properties": {"mode": {"type": "string", "enum": ["aci_cracked", "gross"]}},
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_self_weight",
            "description": "Materialize element self-weight distributed gravity loads for any load pattern where self_weight_multiplier > 0 (0 = none, 1 = full self-weight).",
            "parameters": {
                "type": "object",
                "properties": {
                    "self_weight_multiplier": {"type": "number", "minimum": 0,
                        "description": "Set the named dead pattern (requires target_case_id). 0 = none, 1 = full self-weight. Omit to use the existing pattern scale."},
                    "target_case_id": {"type": "string", "description": "Optional specific load pattern ID to receive self-weight if no case currently has self_weight_multiplier > 0 (default: 'DEAD')"},
                    "direction": {"type": "string", "enum": ["-z", "-y"], "description": "Optional gravity direction ('-z' for 3D frames, '-y' for 2D plane frames)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_seismic_criteria",
            "description": (
                "Set or update Project.seismic_criteria (ASCE 7-22 Chapter 11 and §12.2): site spectral accelerations "
                "(sds, sd1, s1, optional ss, tl, site_class — omit all site args for recorded-motion RSA or explicit "
                f"seismic patterns), Risk Category (default {value_text(D.RISK_CATEGORY)}, reported) and I_e, optional vertical_seismic_effect "
                "('asce7' or 'omit' when site values are omitted), and the seismic force-resisting system per horizontal "
                "direction (system_type required when site values are given; may be omitted alongside all site values). "
                "Computes the Seismic Design Category (§11.6) and reports Table 12.2-1 system limitations without refusing. "
                "The criteria govern the design; each ELF pattern, design spectrum function, and design-level response "
                "spectrum case holds its own parameters, filled from the criteria when defined. A change leaves the "
                "analysis results current and lists in 'differences' the definitions that no longer agree (run_design "
                "refuses them until they are defined again)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sds": {"type": "number", "description": "Design spectral acceleration parameter SDS (g), ASCE 7-22 §11.4.4; required with any site value"},
                    "sd1": {"type": "number", "description": "Design spectral acceleration parameter SD1 (g), ASCE 7-22 §11.4.4; required with any site value"},
                    "s1": {"type": "number", "description": "Mapped MCE_R 1-second spectral acceleration S1 (g), §11.4.3; required with any site value (SDC of §11.6, Eq. 12.8-7)"},
                    "ss": {"type": "number", "description": "Mapped MCE_R short-period spectral acceleration SS (g), §11.4.3 (recorded only)"},
                    "tl": {"type": "number", "description": "Long-period transition period TL (s), Figures 22-14 to 22-17; needed only for periods above 4 s"},
                    "site_class": {"type": "string", "enum": ["A", "B", "BC", "C", "CD", "D", "DE", "E", "F"], "description": "ASCE 7-22 §11.4.2 site class; needed only with the §12.8.1.3 SDS cap"},
                    "risk_category": {"type": "string", "enum": ["I", "II", "III", "IV"], "description": f"Risk Category (ASCE 7-22 Table 1.5-1); defaults to {value_text(D.RISK_CATEGORY)} (reported) on first call"},
                    "importance_factor": {"type": "number", "description": "Seismic importance factor Ie (ASCE 7-22 Table 1.5-2: 1.00, 1.25, 1.50); derived from risk_category when omitted"},
                    "system_type": {"type": "string", "enum": ["rc_smf", "rc_imf", "rc_omf", "steel_smf", "steel_imf", "steel_omf", "steel_ebf", "steel_brbf"], "description": "Seismic force-resisting system (ASCE 7-22 Table 12.2-1) applied to both horizontal directions ('x' only in 2D); required whenever site values are given unless system_type_x / system_type_y are passed"},
                    "system_type_x": {"type": "string", "enum": ["rc_smf", "rc_imf", "rc_omf", "steel_smf", "steel_imf", "steel_omf", "steel_ebf", "steel_brbf"], "description": "X-direction seismic force-resisting system (ASCE 7-22 Table 12.2-1)"},
                    "system_type_y": {"type": "string", "enum": ["rc_smf", "rc_imf", "rc_omf", "steel_smf", "steel_imf", "steel_omf", "steel_ebf", "steel_brbf"], "description": "Y-direction seismic force-resisting system in 3D models (ASCE 7-22 Table 12.2-1)"},
                    "r_factor": {"type": "number", "description": "Override response modification coefficient R for all directions (defaults to Table 12.2-1)"},
                    "r_factor_x": {"type": "number", "description": "Override R for X direction"},
                    "r_factor_y": {"type": "number", "description": "Override R for Y direction"},
                    "omega_0": {"type": "number", "description": "Override overstrength factor Omega_0 for all directions (defaults to Table 12.2-1)"},
                    "omega_0_x": {"type": "number", "description": "Override Omega_0 for X direction"},
                    "omega_0_y": {"type": "number", "description": "Override Omega_0 for Y direction"},
                    "cd": {"type": "number", "description": "Override deflection amplification factor Cd for all directions (defaults to Table 12.2-1)"},
                    "cd_x": {"type": "number", "description": "Override Cd for X direction"},
                    "cd_y": {"type": "number", "description": "Override Cd for Y direction"},
                    "redundancy_factor": {"type": "number", "description": "Redundancy factor rho (1.0 or 1.3, §12.3.4) for all directions; 1.0 in SDC B/C (§12.3.4.1 item 1), required in SDC D-F (§12.3.4.2)"},
                    "redundancy_factor_x": {"type": "number", "description": "Redundancy factor rho for X direction (1.0 or 1.3)"},
                    "redundancy_factor_y": {"type": "number", "description": "Redundancy factor rho for Y direction (1.0 or 1.3)"},
                    "vertical_seismic_effect": {"type": "string", "enum": ["asce7", "omit"], "description": "Vertical seismic load effect E_v policy: 'asce7' (ASCE 7-22 §12.4.2.2, p. 122: E_v = 0.2 S_DS D, zero in SDC B under Exception 2(a)), or 'omit' (allowed only when site values are omitted, as the engineer's explicit statement outside §12.4.2.2)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_seismic_loads",
            "description": (
                "Define ELF load patterns and generate their Equivalent Lateral Force story forces (ASCE 7-22 §12.8). "
                "Each pattern holds its own seismic parameters (S_DS, S_D1, S_1, T_L, I_e, system, R, C_d): the "
                "values given in parameters are kept, the others are filled from Project.seismic_criteria for each "
                f"direction and reported ('filled from Project.seismic_criteria'). {_ELF_SEISMIC_WEIGHT_DESC} The period T is the approximate T_a "
                "unless custom_period or "
                "period_modal_case_id is given, either limited to C_u T_a (§12.8.2). The inputs are stored with the "
                "patterns: every later analysis (run_analysis, run_response_spectrum) recomputes the story forces from "
                "the pattern's definition and the current model and reports W, V, Cs, and T, so resizing members "
                "needs no new call; changing Project.seismic_criteria does not change the patterns (call "
                "apply_seismic_loads again to refill them). Returns seismic_base_shear, seismic_weight, and seismic_story_forces as "
                "directional dicts ({'x': ...} in 2D or single-direction, {'x': ..., 'y': ...} in 3D), and the period "
                "used per direction."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "existing_loads": _EXISTING_LOADS,
                    "direction": {"type": "string", "enum": ["both", "x", "y"], "description": "Load direction", "default": "both"},
                    "distribution": {"type": "string", "enum": ["face", "uniform"], "description": "Seismic force distribution across story nodes: 'face' for exterior perimeter nodes or 'uniform' across all floor nodes", "default": "face"},
                    "eccentricity_ratio": {"type": "number", "description": "Accidental eccentricity ratio per ASCE 7-22 §12.8.4.2 as a fraction of the plan dimension perpendicular to the force (0.05 means 5%).", "default": D.ECCENTRICITY_RATIO.value},
                    "mass_source_id": {"type": "string", "description": "ID of a mass source defined with define_mass_source that gives W. Required unless stating a §12.7.2 selection."},
                    "storage_live_cases": {"type": "array", "items": {"type": "string"}, "description": _ELF_PATTERN_LIST_DESC.format(what="Storage live patterns of a stated §12.7.2 selection (instead of a named mass source), included at 25% (item 1)", load_type="storage_live")},
                    "partition_cases": {"type": "array", "items": {"type": "string"}, "description": _ELF_PATTERN_LIST_DESC.format(what="Partition patterns of a stated §12.7.2 selection (instead of a named mass source), included at 100% (item 2)", load_type="partition")},
                    "snow_cases": {"type": "array", "items": {"type": "string"}, "description": _ELF_PATTERN_LIST_DESC.format(what="Snow patterns of a stated §12.7.2 selection (instead of a named mass source), included at 15% where p_f > 45 psf (item 4)", load_type="snow")},
                    "flat_roof_snow_pressure": {"type": "number", "description": "Flat roof snow load p_f in the model pressure unit: the snow patterns enter W at 15% only where p_f exceeds 45 psf (2.16 kN/m², ASCE 7-22 §12.7.2 item 4). It states a §12.7.2 selection instead of a named mass source. When it is not given, p_f is read from the snow patterns' recorded snow_record (largest when several, reported); a snow pattern without a record and without a stated p_f is refused."},
                    "custom_period": {"type": "number", "description": "Fundamental period T in seconds from a substantiated analysis; limited to C_u T_a (ASCE 7-22 §12.8.2), and the result says when the limit applied. Omit it to use T_a."},
                    "period_modal_case_id": {"type": "string", "description": "ID of a modal analysis case of the model: before each ELF computation it is run on the current model and T is the period of the mode with the largest mass participation in the direction, limited to C_u T_a (§12.8.2). Not with custom_period."},
                    "parameters": {**_SEISMIC_PARAMETERS_SCHEMA, "description": "Seismic parameters of the patterns that differ from Project.seismic_criteria (applied to every direction generated); the others are filled from the criteria per direction."},
                    "seismic_case_id": {"type": "string", "description": "Load pattern for the ELF loads; 'EQ_X' or 'EQ_Y' when omitted. With direction 'both' the ID gets the suffixes _X and _Y. An existing pattern must be a seismic pattern of the same direction."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_wind_loads",
            "description": (
                "Generate ASCE 7-22 MWFRS wind story forces (Chapter 27, Directional Procedure) in wind load patterns "
                "from the basic wind speed and the frame's tributary width. The windward wall takes C_p = 0.8 with q_z "
                "and the leeward wall the C_p of Fig. 27.3-1 for L/B with q_h, where L is the dimension parallel to the "
                "wind and B is the building dimension normal to it (from the plan extents on 3D models, or from "
                "building_width on planar models; building_width is refused on 3D plans with extent in both directions). "
                "K_d = 0.85 (Table 26.6-1) and G = 0.85 (rigid building, §26.11.4, not checked) are code values; the "
                "exposure, K_zt, and K_e take reported conventional values when omitted. Seismic patterns are not "
                "touched. Returns wind_base_shear and wind_story_forces as directional dicts ({'x': ...} or {'x': ..., "
                "'y': ...}), the V used with its unit, the factors with their sources, and L, B, L/B, and the leeward "
                "C_p per direction."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "existing_loads": _EXISTING_LOADS,
                    "wind_speed": {"type": "number", "description": "Basic wind speed V (ASCE 7-22 §26.5) in mi/h in models with inch or foot lengths, in m/s in models with SI lengths (Eq. 26.10-1 or 26.10-1.SI), unless wind_speed_unit states the unit. Refused outside 20 to 150 m/s (44.7 to 335.5 mph)."},
                    "wind_speed_unit": {"type": "string", "enum": ["mph", "m/s"], "description": "Unit of wind_speed when it is not the model's (mph in models with inch or foot lengths, m/s with SI lengths); V is converted, and the result reports the V used with its unit."},
                    "tributary_width": {"type": "number", "description": "Loaded width of the frame for wind, model length unit"},
                    "building_width": {"type": "number", "description": "Building plan dimension normal to the frame's plane (ASCE 7-22 Fig. 27.3-1 B, model length unit). Required for a planar model (2D frame or planar frame in 3D coordinates, where L is the frame's extent along the wind); refused for a model with plan extent in both directions (there B comes from the plan)."},
                    "exposure_category": {"type": "string", "enum": ["B", "C", "D"], "description": f"Exposure category of ASCE 7-22 §26.7.3 (B urban and suburban, C open terrain, D flat unobstructed areas and water surfaces). Default {value_text(D.EXPOSURE_CATEGORY)}, reported with its source: {D.EXPOSURE_CATEGORY.source}."},
                    "topographic_factor_kzt": {"type": "number", "description": f"Topographic factor K_zt of ASCE 7-22 §26.8.2 (Eq. 26.8-1, at least 1.0) for a site on a hill, ridge, or escarpment. Default {value_text(D.TOPOGRAPHIC_FACTOR_KZT)}, reported with its source: {D.TOPOGRAPHIC_FACTOR_KZT.source}."},
                    "ground_elevation_factor_ke": {"type": "number", "description": f"Ground elevation factor K_e of ASCE 7-22 §26.9 (Table 26.9-1). Default {value_text(D.GROUND_ELEVATION_FACTOR_KE)}, reported with its source: {D.GROUND_ELEVATION_FACTOR_KE.source}."},
                    "direction": {"type": "string", "enum": ["both", "x", "y"], "description": "Load direction", "default": "both"},
                    "wind_case_id": {"type": "string", "description": "Load pattern for the wind loads; 'Wind_X' or 'Wind_Y' when omitted. With direction 'both' the ID gets the suffixes _X and _Y. An existing pattern must be a wind pattern of the same direction."},
                },
                "required": ["wind_speed", "tributary_width"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "define_mass_source",
            "description": (
                "Define a dynamic/seismic MassSource (m = sum c_i * W_i / g) on the model, store it in "
                "model.mass_sources. Either supply explicit load pattern "
                "factors or set asce7_auto=True to build the ASCE 7-22 §12.7.2 source by pattern load_type (unknown "
                "or untyped patterns are refused). asce7_auto=True without name and factors defines MS_ASCE7 as the "
                "generated source, rebuilt whenever the load patterns change; any other definition of MS_ASCE7 "
                "ends that. Returns directional seismic_weight, total_mass, "
                "center_of_mass, story_masses, and generated."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Identifier for this mass source definition. Omit it for 'MS_ASCE7' with asce7_auto=True, else 'Default'."},
                    "factors": {
                        "type": "object",
                        "additionalProperties": {"type": "number"},
                        "description": "Load pattern multipliers mapping pattern ID to mass factor (e.g. {'DEAD': 1.0, 'STORAGE_LIVE': 0.25}). Unknown pattern IDs are refused. With asce7_auto=True, these override the automatic §12.7.2 factors for those patterns.",
                    },
                    "include_element_mass": {"type": "boolean", "description": "Include structural element self-mass (rho * A * L)", "default": True},
                    "include_added_mass": {"type": "boolean", "description": "Include nodal added mass (Node.added_mass)", "default": True},
                    "lateral_only": {"type": "boolean", "description": "Include dynamic mass only in lateral translational and torsional DOFs (UX, UY, RZ in 3D; UX in 2D)", "default": False},
                    "asce7_auto": {"type": "boolean", "description": "Build the ASCE 7-22 §12.7.2 mass source from pattern load types (dead/super_dead 100%, storage_live 25%, partition 100%, fluid 100%, general live 0%; with element mass, a dead pattern holding only member self-weight is left out, its mass being the element mass).", "default": False},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "define_modal_analysis",
            "description": (
                "Define or replace a ModalAnalysis case on model.analysis_cases. When num_modes is omitted, uses "
                f"default {value_text(D.MODAL_NUM_MODES)} ({D.MODAL_NUM_MODES.source}). "
                "Required mass_source_id must exist in model.mass_sources."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "case_id": {"type": "string", "description": "Unique identifier for the modal analysis case (e.g. 'MODAL'). Replaces an existing modal case with the same ID."},
                    "num_modes": {"type": "integer", "description": f"Number of natural modes to compute (default {value_text(D.MODAL_NUM_MODES)}, {D.MODAL_NUM_MODES.source}; capped to dynamic DOFs at run time)", "default": D.MODAL_NUM_MODES.value},
                    "mass_source_id": {"type": "string", "description": "ID of a MassSource in model.mass_sources."},
                    "name": {"type": "string", "description": "Optional human-readable modal case name"},
                },
                "required": ["case_id", "mass_source_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "define_response_spectrum_function",
            "description": (
                "Define or replace a response spectrum function on model.response_spectrum_functions (named by "
                "response spectrum cases through function_id). kind='asce7_22_two_period': the ASCE 7-22 two-period "
                "design spectrum (§11.4.5 Exception 2, §11.4.5.2), 5%-damped, from parameters; the values not "
                "given are filled from Project.seismic_criteria.site and reported ('filled from "
                "Project.seismic_criteria'). kind='user': points as strictly increasing [period_s, Sa_g] pairs and "
                "the damping_ratio the curve was generated for (both required; the curve is used as given)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "function_id": {"type": "string", "description": "Function ID (the SAP2000/ETABS function name), e.g. 'ASCE7'. Replaces a function with the same ID."},
                    "kind": {"type": "string", "enum": ["asce7_22_two_period", "user"], "description": "Function kind"},
                    "parameters": {**_TWO_PERIOD_PARAMETERS_SCHEMA, "description": "asce7_22_two_period only: the values that differ from Project.seismic_criteria; a value left out is filled from the criteria, and tl null states that the function has no T_L"},
                    "points": {"type": "array", "minItems": 1, "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, "description": "user only: strictly increasing [period [s], Sa [g]] pairs"},
                    "damping_ratio": {"type": "number", "description": "user only: the damping ratio the curve was generated for (required for a user function)"},
                },
                "required": ["function_id", "kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_response_spectrum_function",
            "description": (
                "Remove a response spectrum function from model.response_spectrum_functions. Refused while a "
                "response spectrum case names it (function_id), naming every such case."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "function_id": {"type": "string", "description": "ID of the response spectrum function to delete"},
                },
                "required": ["function_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fill_seismic_definition_from_criteria",
            "description": (
                "Replace the seismic parameters of one stored definition with those of Project.seismic_criteria and "
                "keep all its other settings. Use it for a definition that set_seismic_criteria lists in "
                "data['differences'] or that a run_design refusal seismic_definition_differs names, when the user "
                "wants the criteria values. An ELF pattern's story forces and eccentric patterns are recomputed. "
                "Imported ELF patterns and user spectrum functions hold no parameters and are refused. Run the "
                "changed cases again before design."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "definition_kind": {
                        "type": "string",
                        "enum": ["elf_pattern", "spectrum_function", "response_spectrum_case"],
                        "description": "Kind of the definition, as in data['differences']",
                    },
                    "definition_id": {"type": "string", "description": "ID of the centered ELF load pattern, the asce7_22_two_period function, or the response spectrum case"},
                },
                "required": ["definition_kind", "definition_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "define_response_spectrum_analysis",
            "description": (
                "Define or replace a single-direction ResponseSpectrumAnalysis case ('x', 'y', or 'z') on "
                "model.analysis_cases. It names a response spectrum function (function_id, defined first with "
                "define_response_spectrum_function) and a spectrum_scale. design: omitted, a case naming an "
                "asce7_22_two_period function gets a design block filled from Project.seismic_criteria for its "
                "direction (reported as 'filled from Project.seismic_criteria'), and a case naming a user function is "
                "elastic; an object (possibly empty {}) makes the case design level (divided by R/I_e, §12.9.1.2; "
                "§12.9.1.4 scaling; drift with its C_d and I_e), its values kept and the others filled from the "
                "criteria. For 100%-30% bidirectional combinations, define one 'x' case and "
                "one 'y' case and run them together with run_response_spectrum(analysis_case_id=<x case>, "
                "paired_case_id=<y case>). Omitted modal_combination, damping_ratio, and eccentricity_ratio take "
                "reported defaults from defaults.py."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "case_id": {"type": "string", "description": "Unique identifier for the response spectrum case (e.g. 'RSA_X'). Replaces an existing RSA case with the same ID."},
                    "direction": {"type": "string", "enum": ["x", "y", "z"], "description": "Single global excitation direction ('x', 'y', or 'z', lower case; required, no default)"},
                    "function_id": {"type": "string", "description": "ID of a response spectrum function of the model (define_response_spectrum_function). Required."},
                    "modal_case_id": {"type": "string", "description": "Optional ID of an existing ModalAnalysis case in the model whose num_modes and mass source this RSA case uses"},
                    "modal_combination": {"type": "string", "enum": ["CQC", "SRSS", "ABS"], "description": f"Modal combination rule (default {value_text(D.MODAL_COMBINATION)}; {D.MODAL_COMBINATION.source})", "default": D.MODAL_COMBINATION.value},
                    "damping_ratio": {"type": "number", "description": f"Modal damping ratio for CQC modal combination (default {value_text(D.MODAL_DAMPING_RATIO)}; ASCE 7-22 §12.9.1.3). Does not scale a 5%-damped design spectrum.", "default": D.MODAL_DAMPING_RATIO.value},
                    "eccentricity_ratio": {"type": "number", "description": f"Accidental eccentricity ratio as a fraction of the perpendicular plan dimension (default {value_text(D.ECCENTRICITY_RATIO)} on 3D models with rigid axis='z' diaphragms, else 0; ASCE 7-22 §12.8.4.2).", "default": D.ECCENTRICITY_RATIO.value},
                    "diaphragm_ax": {"type": "object", "additionalProperties": {"type": "number"}, "description": "Optional per-diaphragm ASCE 7-22 §12.8.4.3 torsional amplification factor Ax in [1.0, 3.0], keyed by rigid Z diaphragm ID. When omitted with eccentricity_ratio > 0, sets Ax = 1.0 (unamplified) and reports it."},
                    "spectrum_scale": {"type": "number", "description": "Dimensionless amplitude multiplier on the function (default: 1.0; multiplied at run time by g for elastic cases or g*I_e/R with R and I_e of the case's design block)", "default": 1.0},
                    "design": {**_SEISMIC_PARAMETERS_SCHEMA, "description": "Design block: give only the values that differ from Project.seismic_criteria; the others are filled from it. Omitted: a two-period design spectrum function gets a design block with every value filled, and a user function's case is elastic."},
                    "name": {"type": "string", "description": "Optional human-readable analysis case name"},
                    "paired_case_id": {"type": "string", "description": "Optional ID of the stored orthogonal ResponseSpectrumAnalysis case (a 'y' case for an 'x' case, or the reverse; 3D models) that runs with this one for the 100%-30% combination (ASCE 7-22 §12.5.1.2(a)). Both cases then name each other, and run_response_spectrum runs them together with paired_case_id. Omitted: a new case is unpaired, a redefined case keeps its pair."},
                },
                "required": ["case_id", "direction", "function_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_analysis_case",
            "description": (
                "Remove an analysis case from model.analysis_cases. Refused while the case is referenced by a "
                "ResponseSpectrumAnalysis.modal_case_id or an ELF load pattern's period_modal_case_id, naming each "
                "reference. Deleting one case of a stored 100%-30% pair leaves the other case unpaired (reported)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "case_id": {"type": "string", "description": "Identifier of the analysis case to delete"},
                },
                "required": ["case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analysis_case_statuses",
            "description": (
                "Read-only: one row per load pattern (the static group), per stored modal, response spectrum, and "
                "time history case, and per other stored result (an ad hoc run), each with status not_run, "
                "current, stale, or unknown (no stamp), its stored result keys, and for a stale row the reason: "
                "the model changed, the loads changed, a member load was added, moved or removed (which changes the "
                "stations of the member forces), the case definition changed, the mass source "
                "changed, the stored case was deleted, the seismic criteria changed (only for the runs that read "
                "them), or computed by an earlier stamp recipe (re-run). run_design refuses a stale result."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_load_pattern_types",
            "description": (
                "Set the load_type and direction of existing load patterns together (for example a pattern imported "
                "from SAP2000 or ETABS as 'other', or a wind/seismic pattern with the wrong direction). A wind or "
                "seismic pattern needs direction 'x' or 'y'; other types take none. Checks all entries before "
                "changing anything: refuses unknown or ambiguous case-insensitive pattern IDs, generated patterns "
                "(holding generated loads or an elf_record), invalid type/direction combinations, and self-weight on "
                "non-dead patterns. Returns changed patterns and the generated combinations or mass sources that "
                "reference a changed pattern (it does not regenerate them itself)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "patterns": {
                        "type": "array",
                        "minItems": 1,
                        "description": "Load pattern type and direction assignments to apply atomically",
                        "items": {
                            "type": "object",
                            "properties": {
                                "pattern_id": {
                                    "type": "string",
                                    "description": "ID of an existing load pattern (matched without letter case)",
                                },
                                "load_type": {
                                    "type": "string",
                                    "enum": list(VALID_LOAD_TYPES),
                                    "description": "Canonical physical load type",
                                },
                                "direction": {
                                    "type": "string",
                                    "enum": list(PATTERN_DIRECTIONS),
                                    "description": "Horizontal direction ('x' or 'y'); required for wind and seismic patterns, omitted for all other types",
                                },
                            },
                            "required": ["pattern_id", "load_type"],
                        },
                    },
                },
                "required": ["patterns"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_load_combinations",
            "description": "Generate standard factored load combinations per ACI 318 / ASCE 7 (e.g. 1.4D, 1.2D+1.6L, 1.4D+rho*EQ+L). Seismic combinations read S_DS, per-direction rho and Omega_0, SDC, and vertical_seismic_effect from Project.seismic_criteria (call set_seismic_criteria first when seismic load patterns exist). Reads each load pattern's type and the direction of each wind or seismic pattern (every pattern has its type, and every wind or seismic pattern its direction), never guessed from the ID. A rerun replaces only the combinations this tool created and keeps the others (defined by the engineer or imported); a new combination ID equal to a kept one is refused and nothing changes. Returns the IDs created, replaced, and kept.",
            "parameters": {
                "type": "object",
                "properties": {
                    "standard": {
                        "type": "string",
                        "description": "Combination design standard",
                        "enum": ["ACI318_LRFD", "ASCE7_LRFD", "ASCE7_ASD"],
                        "default": "ACI318_LRFD",
                    },
                    "orthogonal_seismic": {"type": "boolean", "description": "Add the orthogonal combinations 1.0Ex ± 0.3Ey and 0.3Ex ± 1.0Ey (ASCE 7-22 §12.5.1.2(a), p. 122) when seismic loads exist in both directions", "default": True},
                    "include_overstrength": {"type": "boolean", "description": "Add the overstrength combinations with Omega_0*QE (ASCE 7-22 §12.4.3); reads Omega_0 per direction from Project.seismic_criteria", "default": False},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "select_design_combinations",
            "description": "Select the explicit subset of LRFD strength load combinations used by run_design (ACI 318-25 §5.3, p. 69; ASCE 7-22 §2.3, p. 7), or pass null to reset so run_design uses all eligible LRFD strength combinations. Only existing strength-level LRFD combinations are accepted (empty, duplicate, unknown, ASD, or service IDs are refused). Changing the selection invalidates designs only; analysis results remain current.",
            "parameters": {
                "type": "object",
                "properties": {
                    "combination_ids": {
                        "type": ["array", "null"],
                        "items": {"type": "string"},
                        "description": "Non-empty list of unique LRFD strength load combination IDs to design for, or null to reset so run_design uses all eligible LRFD strength combinations.",
                    },
                },
                "required": ["combination_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_beam_support_moment",
            "description": "Set where the flexural design of run_design takes the moments of the beams at their supports, for the whole project: at the joint center, or at the face of the support, which ACI 318-25 §9.4.2.1 permits for beams built integrally with their supports. Shear, torsion, joint shear, columns and the service moments of the deflections do not depend on it. Invalidates designs only; analysis results remain current.",
            "parameters": {
                "type": "object",
                "properties": {
                    "beam_support_moment": {
                        "type": ["string", "null"],
                        "enum": [*BEAM_SUPPORT_MOMENT_LABELS, None],
                        "description": "; ".join(f"'{key}': {label}" for key, label in BEAM_SUPPORT_MOMENT_LABELS.items()) + f". At a joint without a supporting column the moment stays at the joint center. null: not stated, run_design uses {D.BEAM_SUPPORT_MOMENT.value!r} and reports it as a default.",
                    },
                },
                "required": ["beam_support_moment"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_bar_coating",
            "description": "Set the coating of the reinforcing bars for the whole project. It changes the development and lap splice lengths that run_design compares with the room for the bars (ACI 318-25 Tables 25.4.2.5 and 25.4.3.2). Invalidates designs only; analysis results remain current.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bar_coating": {
                        "type": ["string", "null"],
                        "enum": [*BAR_COATING_LABELS, None],
                        "description": "; ".join(f"'{key}': {label}" for key, label in BAR_COATING_LABELS.items()) + f". null: not stated, run_design uses {D.BAR_COATING.value!r} and reports it as a default.",
                    },
                },
                "required": ["bar_coating"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_deflection_preferences",
            "description": "Set the inputs of the beam deflection check of run_design (ACI 318-25 §9.3.2, §24.2) for the whole project. State all three; null means not stated: run_design then uses its default category and sustained live load share, reports them, and deducts nothing for the time before attachment. Invalidates designs only; analysis results remain current.",
            "parameters": {
                "type": "object",
                "properties": {
                    "deflection_category": {
                        "type": ["string", "null"],
                        "enum": [*DEFLECTION_CATEGORY_LABELS, None],
                        "description": "Condition of ACI 318-25 Table 24.2.2, by the nonstructural elements (partitions, glazing, cladding) the beams support or are attached to. " + "; ".join(f"'{key}': {label}" for key, label in DEFLECTION_CATEGORY_LABELS.items()) + f". 'not_attached' checks both of its rows on every beam. null: {D.DEFLECTION_CATEGORY.value!r}, reported as a default.",
                    },
                    "sustained_live_fraction": {
                        "type": ["number", "null"], "minimum": 0, "maximum": 1,
                        "description": f"Share of the live and storage live load that acts permanently, 0 to 1, for the time-dependent deflection. It includes the permanent partitions in the live load (allowance of ASCE 7-22 §4.3.2): a partition load pattern is seismic mass only and is not a load of the check. null: {D.SUSTAINED_LIVE_FRACTION.value:g}, reported as a default.",
                    },
                    "attachment_months": {
                        "type": ["integer", "null"],
                        "enum": [3, 6, 12, None],
                        "description": "Months under dead load before the nonstructural elements are attached: the time-dependent dead load deflection before then is deducted (ACI 318-25 Table 24.2.4.1.3; other times are refused). null: no deduction.",
                    },
                },
                "required": ["deflection_category", "sustained_live_fraction", "attachment_months"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_second_order_method",
            "description": "Set Project.design_preferences.second_order_method for ACI 318-25 §6.6.4 moment magnification during combination evaluation and design ('aci_moment_magnification' or null for first-order). Invalidates designs only; existing analysis results remain current. Refuses 'aci_moment_magnification' unless concrete frames have effective cracked flexural modifiers (Table 6.6.3.1.1(a)).",
            "parameters": {
                "type": "object",
                "properties": {
                    "method": {
                        "type": ["string", "null"],
                        "enum": ["aci_moment_magnification", None],
                        "description": "'aci_moment_magnification' to include ACI 318-25 §6.6.4 sway and member moment magnification, or null for first-order analysis.",
                    },
                },
                "required": ["method"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "validate_model",
            "description": "Run strict engineering validation on the structural model (referential integrity, supports, zero-length elements, boundary mechanisms). Returns the errors and, per error, its structured issue (kind, objects, message). run_analysis runs it itself.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_analysis",
            "description": "Execute finite element analysis (static forces or eigenvalue modal analysis) via fem2d or fem3d. " + _VALIDATION_DESC + " A static analysis first recomputes the generated loads (member self-weight, ELF story forces) from the current model and reports them in generated_loads (W, V, Cs, T per ELF pattern).",
            "parameters": {
                "type": "object",
                "properties": {
                    "mass_source": {"type": "string", "description": "Mass source ID for a dynamic run without a stored modal case."},
                    "analysis_case_id": {"type": "string", "description": "Required for modal analysis. Omit for static analysis. For analysis_type='modal', passing a stored ModalAnalysis case ID runs it with its stored num_modes and mass source."},
                    "analysis_type": {
                        "type": "string",
                        "enum": ["static", "modal"],
                        "description": "'static' for linear static load patterns, or 'modal' for natural periods, mode shapes and modal mass participation ratios (per mode and cumulative)",
                        "default": "static",
                    },
                    "solver": {
                        "type": "string",
                        "enum": ["auto", "fem2d", "fem3d"],
                        "description": "Solver selection. 'auto' selects fem2d for planar models and fem3d for 3D/modal.",
                        "default": "auto",
                    },
                    "pattern_id": {"type": "string", "description": "Specific load pattern ID to solve, or omit/'ALL' to solve all load patterns (combinations are evaluated on demand by evaluate_combination / inspect_analysis_results)"},
                    "num_modes": {"type": "integer", "description": f"Number of modes for modal analysis (default {value_text(D.MODAL_NUM_MODES)}, {D.MODAL_NUM_MODES.source}; capped to dynamic DOFs; omit when running a stored ModalAnalysis case to use its stored count)"},
                    "include_self_weight": {
                        "type": "boolean",
                        "description": "Whether to automatically compute and include element self-weight for cases with self_weight_multiplier > 0 (default: True)",
                        "default": True,
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_analysis_results",
            "description": "Retrieve maximum axial forces, shear forces, and bending moments of the members (largest first, filtered by member, story, and type), the support reactions, and modal periods and mass participation ratios from an analysis case.",
            "parameters": {
                "type": "object",
                "properties": {
                    "analysis_case_id": {"type": "string", "description": "Identifier of the analysis case to inspect"},
                    **_filter_properties(ANALYSIS_MEMBER_TYPES),
                    "sort_by": {"type": "string", "enum": list(ANALYSIS_SORT_FIELDS),
                                "description": f"Force that orders the members, largest magnitude first (default '{D.ANALYSIS_SORT_BY}')"},
                },
                "required": ["analysis_case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_time_history",
            "description": "Execute dynamic earthquake time-history analysis using structdyn (Newmark-Beta / Central Difference) on 2D or 3D models with peak dynamic force enveloping for inspection. " + _VALIDATION_DESC,
            "parameters": {
                "type": "object",
                "properties": {
                    "mass_source": {"type": "string", "description": "Mass source ID for a dynamic run without a stored modal case."},
                    "analysis_case_id": {"type": "string", "description": "Unique ID for storing time-history results (e.g. 'TH_ElCentro')"},
                    "ground_motion": {"type": "string", "description": "Ground motion record: a file path to a PEER '.AT2' or a two-column '.csv' (time [s], acceleration [g]) record, or a built-in event name, e.g. 'elcentro', 'loma_prieta', 'loma_prieta:hor2'"},
                    "component": {"type": "string", "enum": ["hor1", "hor2", "up"], "description": "Component of a built-in event (auto-inferred from direction if omitted; ignored for record files)"},
                    "direction": {"type": "string", "enum": ["x", "y", "z"], "description": "Excitation direction", "default": "x"},
                    "dt": {"type": "number", "description": "Time step in seconds for raw acceleration arrays only (record files carry their own dt)"},
                    "record_scale": {"type": "number", "description": "Dimensionless amplitude multiplier for every record. The tool converts g to model units automatically and reports unit_conversion × record_scale as acceleration_scale_factor.", "default": 1.0},
                    "damping_ratio": {"type": "number", "description": "Modal damping ratio (e.g. 0.05 for 5% damping)", "default": 0.05},
                    "n_modes_damping": {"type": "integer", "description": "Number of lowest modes that receive the damping ratio; the remaining modes are left undamped. Omit it to damp every mode (default), which is what a stated modal damping ratio means."},
                    "method": {"type": "string", "enum": ["newmark_beta", "central_difference"], "description": "Numerical time integration method", "default": "newmark_beta"},
                    "solver": {"type": "string", "enum": ["auto", "fem2d", "fem3d"], "description": "Solver selection", "default": "auto"},
                    "envelope_member_forces": {"type": "boolean", "description": "Whether to envelope peak dynamic forces across all time steps for inspection", "default": True},
                },
                "required": ["analysis_case_id", "ground_motion"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_response_spectrum",
            "description": (
                f"Execute dynamic Response Spectrum Analysis (RSA) using structdyn (CQC / SRSS) on 2D or 3D models. "
                f"A stored case (define_response_spectrum_analysis) runs its spectrum function: with a design block "
                f"it is design level (divided by R/I_e of its block, §12.9.1.2, scaled per §12.9.1.4), without one it "
                f"is elastic. An ad hoc run (a new analysis_case_id) is elastic: spectrum_curve, ground_motion, or "
                f"Sa/Sd. Stores each response spectrum case result under its own case ID with embedded torsion parts "
                f"and auxiliary pattern flexibility (switching second_order_method needs no rerun). "
                f"elf_scaling reports {_SEISMIC_WEIGHT_DESC} {_VALIDATION_DESC}"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "mass_source": {"type": "string", "description": "Mass source ID for a dynamic run without a stored modal case."},
                    "analysis_case_id": {"type": "string", "description": "ID of a stored ResponseSpectrumAnalysis case to run with its stored settings, or a new ID for an ad hoc run (e.g. 'RSA_ASCE_X')"},
                    "paired_case_id": {"type": "string", "description": "Optional ID of a second stored ResponseSpectrumAnalysis case (orthogonal X+Y pair with identical settings) to run together through direction='both' for 100%-30% combinations (ASCE 7-22 §12.5.1.2(a)). Required for a stored case paired by define_response_spectrum_analysis (paired_case_id), and must name its stored partner."},
                    "modal_case_id": {"type": "string", "description": "Optional ID of an existing ModalAnalysis case in the model whose num_modes and mass source this RSA case uses (omit when running a stored case to use its modal case)"},
                    "spectrum_curve": {"type": "array", "minItems": 1, "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, "description": "Tabulated user response spectrum as strictly increasing [period [s], Sa [g]] pairs for an ad hoc elastic run (omit when running a stored case)"},
                    "ground_motion": {
                        "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "number"}, "minItems": 1}],
                        "description": "For an ad hoc elastic run, supply a PEER .AT2 or two-column .csv (seconds, g) path, an event such as 'elcentro' or 'loma_prieta:hor2', or samples in g with dt. Model gravity and spectrum_scale apply to every record.",
                    },
                    "dt": {"type": "number", "exclusiveMinimum": 0, "description": "Time step in seconds, required only for ground_motion arrays. Omit for other inputs."},
                    "component": {"type": "string", "enum": ["hor1", "hor2", "up"], "description": "Component of a built-in event (auto-inferred from direction if omitted; ignored for record files; ad hoc runs only)"},
                    "direction": {"type": "string", "enum": ["x", "y", "z", "both"], "description": "Excitation direction. 'both' analyses x and y separately and stores each direction under its stored case ID (or combined under analysis_case_id for ad hoc runs); 'x', 'y', or 'z' runs one direction (ad hoc default 'x'; omit when running a stored case)"},
                    "modal_combination": {"type": "string", "enum": ["CQC", "SRSS", "ABS"], "description": f"Modal combination rule (ad hoc default {value_text(D.MODAL_COMBINATION)}; omit when running a stored case)"},
                    "n_modes": {"type": "integer", "description": "Number of modes to include (default: all modes). ASCE 7-22 §12.9.1.1 requires enough modes for at least 90 % of the mass in each direction of response; a smaller number is refused. Omit when running a stored case."},
                    "damping_ratio": {"type": "number", "description": f"Modal damping ratio for CQC modal combination (ASCE 7-22 §12.9.1.3; default {value_text(D.MODAL_DAMPING_RATIO)}); does not scale the ASCE 7 design spectrum, which is 5%-damped (§11.4.5). Omit when running a stored case."},
                    "eccentricity_ratio": {"type": "number", "description": "Accidental eccentricity ratio per ASCE 7-22 §12.8.4.2 as a fraction of the plan dimension perpendicular to the force (0.05 means 5%; omit when running a stored case)."},
                    "diaphragm_ax": {"type": "object", "additionalProperties": {"type": "number"}, "description": "Optional per-diaphragm ASCE 7-22 §12.8.4.3 torsional amplification factor Ax in [1.0, 3.0], keyed by rigid Z diaphragm ID (omit when running a stored case to use its stored diaphragm_ax)."},
                    "spectrum_scale": {"type": "number", "description": "Dimensionless amplitude multiplier (default: 1.0; g to model-unit conversion is automatic; omit when running a stored case)"},
                    "solver": {"type": "string", "enum": ["auto", "fem2d", "fem3d"], "description": "Solver selection", "default": "auto"},
                },
                "required": ["analysis_case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_dynamic_results",
            "description": "Inspect dynamic time-history results: time duration, peak roof drift, base shear, peak member forces, and fundamental periods and modal mass participation ratios.",
            "parameters": {
                "type": "object",
                "properties": {
                    "analysis_case_id": {"type": "string", "description": "Identifier of the dynamic analysis case to inspect"},
                },
                "required": ["analysis_case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_design",
            "description": "Design the reinforcement and run reinforced concrete code checks per ACI 318-25. Uses all eligible LRFD strength combinations by default. Refuses missing or stale sources and lists analyses to run. Beams get top steel at each end for the negative moments and bottom steel for the largest positive moment of the combinations, with bars that run through the joints and the strength ratios of special and intermediate frames; additional top bars are cut from the moment envelope (ACI 318-25 §9.7.3) and extend at least their development length. The moments at the supports are taken at the joint centers or at the faces of the supports, as set_beam_support_moment states, or its reported default (beam_support_moment). Beam bars that end in a column joint have standard hooks, columns have one Class B lap splice at mid-height, and the column bars continue into the footings: limit states development and lap_splice compare the required with the available lengths, for the coating of set_bar_coating or its reported default (bar_coating). Bar sizes that cannot be anchored or spliced are left out of the selection, and a footing too thin for the column bars is made thicker. Provisions the design does not cover, such as lap splices of the beam bars, are listed in not_checked: report them as not checked. Column bars are designed (1-8 % of Ag, 1-6 % for special moment frames) for axial/P-M strength and, in special moment frames, strong-column/weak-beam. Members use the materials and cover of their sections. Isolated footings are sized and designed under every supported column: stable (resultant inside the base, no net uplift) and within the net allowable_bearing_pressure under the service-level reactions (ASCE 7-22 §2.4), with the footing's own weight and the soil above it, and strong enough for the factored ones. A footing sized to pass is not part of governing_dcr, which covers the frame checks; a footing that cannot be made to pass fails the design and governs it. Checks: flexure, shear, torsion, axial/P-M interaction, beam ductility, continuity and strength ratios of the beam bars, beam-column joint shear (Chapter 15), the Chapter 18 checks of the seismic frame type recorded by apply_seismic_loads / run_response_spectrum (special: capacity-design shear, strong-column/weak-beam, confinement, joints; intermediate: capacity shear), the analysis frame checks (slenderness, story drift, stability), beam deflections under service loads (immediate and time-dependent, ACI 318-25 §24.2, with the settings of set_deflection_preferences or their reported defaults; summary in deflection), and detailing reinforcement schedules. Reports the stable governing_limit_state and, when failing, the deterministic governing_remedy (action, target, direction, clause) from aci318. section_results has one row per section with its beams and columns (columns named in section_columns), failing sections first: resize the section that it names. Joints, story drift, stability, and footings belong to no section and are not in these rows. The result states the analysis it designs from (analysis_basis: stiffness basis, and whether the forces include ACI 318-25 §6.6.4 moment magnification) and warns when that analysis used gross sections (ACI 318-25 §6.6.3.1.1).",
            "parameters": {
                "type": "object",
                "properties": {
                    "design_case_id": {"type": "string", "description": "Identifier for the design check results"},
                    "design_code": {"type": "string", "description": "Design code edition", "default": DESIGN_CODE},
                    "combination_ids": {
                        "type": ["array", "null"],
                        "items": {"type": "string"},
                        "description": "Optional per-call explicit subset of LRFD strength load combination IDs to envelope and design for (overrides Project.design_preferences.combination_ids for this run; when both are null/omitted, run_design uses all eligible LRFD strength combinations).",
                    },
                    "allowable_bearing_pressure": {"type": "number", "description": f"Allowable soil bearing pressure for the isolated footings under service loads, strictly in the model pressure unit (e.g. kPa for 'kN, m'; ksf for 'kip, ft'). Default {value_text(D.ALLOWABLE_BEARING_PRESSURE)}, reported as a preliminary assumption."},
                    "footing_cover": {"type": "number", "description": f"Clear cover of the footing reinforcement in the model length unit (default {value_text(D.FOOTING_COVER, 'kN, m')}, concrete cast against earth)"},
                    "soil_depth": {"type": "number", "description": f"Depth of soil above the top of the footings in the model length unit (default {value_text(D.SOIL_DEPTH)}, reported as an assumption). With the footing's own weight it loads the soil and resists uplift and overturning."},
                    "soil_unit_weight": {"type": "number", "description": f"Unit weight of the soil above the footings in the model weight-density unit (kN/m^3 for 'kN, m'; kcf, i.e. pcf / 1000, for 'kip, ft'). Default {value_text(D.SOIL_UNIT_WEIGHT)}, reported as an assumption."},
                },
                "required": ["design_case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_design_results",
            "description": "Inspect the ACI 318 design evaluation: the governing Demand-Capacity Ratio (DCR), stable governing_limit_state, deterministic governing_remedy (when failing), and pass/fail status of the whole design, and each member's DCR, governing_limit_state, remedy (when failing), and status (largest DCR first, filtered by member, story, and type; footings with their dimensions). beam_support_moment is the option the design used for the beam moments at the supports, and bar_coating the coating of the bars. section_results has one row per section with its beams and columns (columns named in section_columns), failing sections first; joints, story drift, stability, and footings are not in these rows. bar_lengths of a member are its development and lap splice checks (columns named in bar_length_columns: required and available length); a length that the design itself sets (length_set_by_design) counts in governing_dcr only when it fails. Each beam has flexure rows (columns named in flexure_columns) with the required and provided steel at the top and bottom of its start, span and end, and joint_distance, the distance from the joint center to the section of the moment (0: joint center), and the deflection of its span: the checked limits and load levels (columns named in deflection_columns). not_checked lists the provisions the design does not cover.",
            "parameters": {
                "type": "object",
                "properties": {
                    "design_case_id": {"type": "string", "description": "Identifier of the design check to inspect"},
                    **_filter_properties(DESIGN_MEMBER_TYPES),
                },
                "required": ["design_case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_detailing_results",
            "description": "Inspect structural detailing results: the total reinforcement weight, the number of schedule lines, and the weight by bar size of the project, and the bar bending schedule (BBS) of the members and footings (largest design DCR first, filtered by member, story, and type). Each beam has beam_bars: its top and bottom bars with their start and end measured from its start node, and whether they run on through the joint. start_cutoff and end_cutoff name what sets where an additional top bar ends: moment_envelope, probable_moments (special moment frames) or development_length. For the members named in element_ids, anchorage lists the required and available length of each bar group at each place (columns named in anchorage_columns): hooks and straight bars of beams, the lap splice of a column, and the bars of a column in its footing, listed with the footing. An additional top bar over a support is one bar: it is listed in every beam in which it lies, and once in the schedule.",
            "parameters": {
                "type": "object",
                "properties": {
                    "design_case_id": {"type": "string", "description": "Identifier of the design check / detailing case to inspect"},
                    **_filter_properties(DESIGN_MEMBER_TYPES),
                },
                "required": ["design_case_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_drawings",
            "description": "Generate production-grade CAD structural drawings in DXF format. In 'auto' mode (default), generates a complete composite structural drawing set containing the General Arrangement floor framing plan, frame elevations in each orthogonal direction (for 3D buildings), and reinforced concrete rebar detailing (supply design_case_id when a design exists). Standard drafting scales (1:100 plan, 1:50 elevation, 1:20 detailing) and engineering unit systems are applied automatically.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output_path": {"type": "string", "description": "Target file path for the .dxf drawing (e.g. 'structural_drawings.dxf')"},
                    "drawing_type": {
                        "type": "string",
                        "enum": ["auto", "detailing", "framing"],
                        "description": "Drawing type: 'auto' (default: complete composite sheet with framing plan, elevations in each direction, and detailing by design_case_id), 'framing' (GA framing plans & elevations only), or 'detailing' (RC rebar detailing only)",
                        "default": "auto",
                    },
                    "design_case_id": {"type": "string", "description": "Design case identifier when generating detailing drawings (e.g. 'ACI318_19')"},
                    "view_mode": {
                        "type": "string",
                        "enum": ["both", "plan", "elevation"],
                        "description": "View mode for GA framing drawings: 'both' (combined framing plan & elevation sheet), 'plan' (floor framing plan), 'elevation' (frame elevation along a grid line)",
                        "default": "both",
                    },
                    "story_level": {"type": "string", "description": "Optional story name or level index for framing plan (e.g. 'FL1', 'ROOF')"},
                    "grid_line": {"type": "string", "description": "Optional grid line name for frame elevation (e.g. '1', 'A')"},
                    "title": {"type": "string", "description": "Optional custom drawing title"},
                },
                "required": ["output_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "import_from_sap2000",
            "description": "Import an existing CSI SAP2000 model text file (.s2k / .$2k) into the Project workspace. Materials are read as the file defines them; the result lists what design still needs (before_design). Give the reinforcement the file lacks with fy (and fyt, cover). A key the file omits takes the program's own default, reported in the import notes; a missing coordinate, story height, section property, or load value, position, direction, or pattern is refused (dropped and listed with allow_partial_import). An ASCE 7-22 auto seismic pattern becomes one load pattern per direction (X, X+Ecc, X-Ecc), with loads from the program or computed by the ASCE 7-22 ELF of the ecosystem from its parameters (reported); each response spectrum function becomes a model function (a user function, or the ASCE 7-22 two-period design spectrum with design blocks only where the file's own seismic definitions give every value; reported).",
            "parameters": {
                "type": "object",
                "properties": {
                    "s2k_path": {"type": "string", "description": "Path to the .s2k file"},
                    "project_title": {"type": "string", "description": "Optional custom project title"},
                    "fy": {"type": "number", "description": "Yield strength of the reinforcement for concrete sections the file gives no bars for, strictly in the model stress unit"},
                    "fyt": {"type": "number", "description": "Yield strength of their ties / stirrups in the model stress unit (default fy)"},
                    "cover": {"type": "number", "description": f"Clear cover of those sections in the model length unit (default {_COVER})"},
                    "allow_partial_import": {"type": "boolean", "description": "Allow importing partial model when the file contains unsupported tables (e.g. springs, areas), recording unhandled items in notes", "default": False},
                },
                "required": ["s2k_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_to_sap2000",
            "description": "Export the current structural model to a CSI SAP2000 text file (.s2k). Load patterns are written as their explicit loads (an ELF case with its accidental torsion moments; auto seismic parameters are reported as not written), and every response spectrum as a user function of the case's spectrum. Each response spectrum function is written as a tabulated user function of the same name, and each case names it with the scale g * spectrum_scale (times I_e/R of its design block); a design block on a user function is refused.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output_path": {"type": "string", "description": "Target .s2k file path"},
                    "allow_partial_export": {"type": "boolean", "description": "Allow exporting without unsupported features (e.g. dropping support springs)", "default": False},
                },
                "required": ["output_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "import_from_etabs",
            "description": "Import an existing CSI ETABS model text file (.e2k / .$et) into the Project workspace. Materials are read as the file defines them; the result lists what design still needs (before_design). Give the reinforcement the file lacks with fy (and fyt, cover). A key the file omits takes the program's own default, reported in the import notes; a missing coordinate, story height, section property, or load value, position, direction, or pattern is refused (dropped and listed with allow_partial_import). An ASCE 7-22 auto seismic pattern becomes one load pattern per direction (X, X+Ecc, X-Ecc), with loads from the program or computed by the ASCE 7-22 ELF of the ecosystem from its parameters (reported); each response spectrum function becomes a model function (a user function, or the ASCE 7-22 two-period design spectrum with design blocks only where the file's own seismic definitions give every value; reported).",
            "parameters": {
                "type": "object",
                "properties": {
                    "e2k_path": {"type": "string", "description": "Path to the .e2k file"},
                    "project_title": {"type": "string", "description": "Optional custom project title"},
                    "fy": {"type": "number", "description": "Yield strength of the reinforcement for concrete sections the file gives no bars for, strictly in the model stress unit"},
                    "fyt": {"type": "number", "description": "Yield strength of their ties / stirrups in the model stress unit (default fy)"},
                    "cover": {"type": "number", "description": f"Clear cover of those sections in the model length unit (default {_COVER})"},
                    "allow_partial_import": {"type": "boolean", "description": "Allow importing partial model when the file contains unsupported tables (e.g. springs, areas), recording unhandled items in notes", "default": False},
                },
                "required": ["e2k_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_to_etabs",
            "description": "Export the current structural model to a CSI ETABS text file (.e2k). Load patterns are written as their explicit loads (an ELF case with its accidental torsion moments; auto seismic parameters are reported as not written), and every response spectrum as a user function of the case's spectrum. Each response spectrum function is written as a tabulated user function of the same name, and each case names it with the scale g * spectrum_scale (times I_e/R of its design block); a design block on a user function is refused.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output_path": {"type": "string", "description": "Target .e2k file path"},
                    "allow_partial_export": {"type": "boolean", "description": "Allow exporting without unsupported features (e.g. dropping support springs)", "default": False},
                },
                "required": ["output_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "verify_with_csi",
            "description": "Build the current frame model in SAP2000 or ETABS through its live API (forwarding directional nodal added masses and mass-source settings; SAP2000 refuses lateral_only=True), run it, and compare displacements, support reactions, global equilibrium, frame forces, and modal periods and participating mass ratios against the project's stored analysis results (or a fresh ecosystem analysis if none are stored or the model changed). Uses the stiffness basis (gross or cracked) of the analysis already run. Refuses shell models and models with objects the selected CSI push does not support.",
            "parameters": {
                "type": "object",
                "properties": {
                    "program": {
                        "type": "string",
                        "enum": ["sap2000", "etabs"],
                        "description": "CSI program to verify against ('sap2000' or 'etabs')",
                        "default": "sap2000",
                    },
                    "include_modal": {
                        "type": "boolean",
                        "description": "Whether to include modal periods and participating mass ratios when modal cases are present",
                        "default": True,
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "import_open_model",
            "description": "Attach to an already running SAP2000 or ETABS instance without opening or closing the model, read the open model with partial import enabled into a new struct_core Project and ModelReadReport (including dropped items, program inventory, and ETABS labels/stories), and detach cleanly. The model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "program": {
                        "type": "string",
                        "enum": ["sap2000", "etabs"],
                        "description": "CSI program currently running ('sap2000' or 'etabs')",
                    },
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
                "required": ["program"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "import_open_results",
            "description": "Attach to an already running SAP2000 or ETABS instance, read the open model (as import_open_model) and the analysis results the program already has, and detach cleanly. Reads the status of every analysis case and combination, base reactions of finished cases and readable combinations, joint displacements at the story points, modal periods and participating mass ratios, story drifts (ETABS: from the program; SAP2000: computed from the joint displacements), assembled joint masses, and story forces and maximum over average edge drifts (ETABS: from its tables, with the diaphragm center of mass displacements; SAP2000: computed from the column end forces and joint displacements), and the concrete frame design summary (design code; per beam, column, and joint the section, design combinations, required steel areas, ratios, and the program's error and warning text) where the design was run and is current, in the model's units, and lists everything not read with its reason. Results are read only from a locked model. Never runs an analysis or a design or unlocks the model: the model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "program": {
                        "type": "string",
                        "enum": ["sap2000", "etabs"],
                        "description": "CSI program currently running ('sap2000' or 'etabs')",
                    },
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
                "required": ["program"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_model",
            "description": "Run deterministic model checks (MC01–MC11, or a selected subset; MC11 lists the seismic definitions whose parameters differ from Project.seismic_criteria) on the open SAP2000/ETABS model imported by import_open_model, returning severity counts, findings with program labels, not-checked items with reasons, and applied tolerances. Checks that apply a code limit run only where the model states ASCE 7-22 (and ACI 318-19 or 318-25 for concrete) or no code; another stated code gives a not-checked item. Read-only: the model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "checks": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["MC01", "MC02", "MC03", "MC04", "MC05", "MC06", "MC07", "MC08", "MC09", "MC10", "MC11"],
                        },
                        "description": "Optional list of check IDs to run (e.g. ['MC01', 'MC05']); omit to run all checks",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_model",
            "description": "Answer read-only questions about the open SAP2000/ETABS model imported by import_open_model (sections by story, load_patterns with load totals by story and global direction, analysis cases, combinations, mass_source, materials, stories, or seismic_criteria with imported values, sources, disagreements, and program values), using program object labels and listing anything not included. The model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "enum": ["sections", "load_patterns", "cases", "combinations", "mass_source", "materials", "stories", "seismic_criteria"],
                        "description": "Model topic to summarize",
                    },
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_results",
            "description": "Run deterministic results checks (RC01-RC06, or a selected subset) on the analysis and design results that import_open_results read from the open SAP2000/ETABS model: RC01 modal mass participation (ASCE 7-22 §12.9.1.1), RC02 response spectrum base shear against the ELF base shear with the scale factor V/V_t (§12.9.1.4), RC03 design story drift against Table 12.12-1 (§12.8.6, §12.12.1), RC04 torsional irregularity (Table 12.3-1), RC05 stability coefficient (§12.8.7), and RC06 the program's concrete frame design (members with errors, a demand over capacity ratio above 1.0, or warnings). Returns severity counts, findings with program labels and the program's numbers, not-checked items with reasons, and the applied defaults. Seismic checks run only where the model states ASCE 7-22 (or no code), and RC06 only for a design to ACI 318-19 or 318-25; another stated code gives a not-checked item. Results are read only from a locked model: on an unlocked model every check is not checked. Never runs an analysis or a design: the model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "checks": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["RC01", "RC02", "RC03", "RC04", "RC05", "RC06"],
                        },
                        "description": "Optional list of results check IDs to run (e.g. ['RC03', 'RC06']); omit to run all",
                    },
                    "drift_limit_structure_type": {
                        "type": "string",
                        "enum": ["four_stories_or_less", "masonry_cantilever_shear_wall", "other_masonry_shear_wall", "all_other"],
                        "description": f"Row of ASCE 7-22 Table 12.12-1 for RC03, which the model does not state; pass it only when the engineer states the structure type. Omitted: the reported default {value_text(D.DRIFT_LIMIT_STRUCTURE_TYPE)} (all other structures)",
                    },
                    "beta_stability": {
                        "type": "number",
                        "description": f"Beta of ASCE 7-22 Eq. 12.8-19 for RC05 (ratio of shear demand to shear capacity), positive and not less than 1.25/Omega_0; pass it only when the engineer states it. Omitted: the reported default {value_text(D.BETA_STABILITY)} (permitted as conservative)",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_results",
            "description": "Answer read-only questions on the analysis and design results that import_open_results read from the open SAP2000/ETABS model: case_status (run status of every case and combination and whether its results were read), base_reactions (per case, combination, and step), modal (periods, frequencies, participating mass ratios and their sums), story_drifts (drift ratios by case, direction, and story; ETABS from the program, SAP2000 computed from the joint displacements; and the maximum over average edge drifts), story_forces (story axial force and shears), or design_summary (the program's concrete frame design: members with errors or warnings and the governing member of each quantity). Values are the program's, in the model's units, with program labels, whatever code the model states; anything not read is listed with its reason. Results are read only from a locked model. The model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "enum": ["case_status", "base_reactions", "modal", "story_drifts", "story_forces", "design_summary"],
                        "description": "Results topic to summarize",
                    },
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_model_check_report",
            "description": "Write the model check report to a file in Markdown or self-contained HTML format: the report of check_model (metadata, findings grouped by severity, not-checked items, dropped items by kind, and applied defaults), when check_results was run, its results part (case status, results not read, results findings by severity, not-checked items, and applied defaults), and, when the model has an edit log, its edits part (each confirmed change list with its rows, status, copy folder, and undo state). Needs check_model or check_results first. Read-only: the model in the program is not changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Output file path for the report (e.g. 'model_check_report.html' or 'model_check_report.md')",
                    },
                    "format": {
                        "type": "string",
                        "enum": ["markdown", "html"],
                        "description": "Report output format: 'markdown' or 'html' (required, no default)",
                    },
                },
                "required": ["path", "format"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_fix",
            "description": f"Propose the fix that a finding of check_results or check_model states as a number, for the model open in SAP2000 or ETABS. Today: RC02, the response spectrum case's scale factor multiplied by V/V_t (ASCE 7-22 §12.9.1.4.1), rounded up to {value_text(D.SCALE_FACTOR_SIGNIFICANT_FIGURES)} significant figures. Reads the program and changes nothing: returns a change list (object, old value, new value, the save and copy before the edit, and the unlock that deletes the results of a locked model). Only the engineer applies or rejects it, in the program window; this tool cannot apply it, and a reply in the chat is not a confirmation. Needs import_open_results and check_results (RC checks) or import_open_model and check_model (MC checks) first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "check_id": {
                        "type": "string",
                        "enum": ["RC02"],
                        "description": "The check whose finding is fixed",
                    },
                    "objects": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional names of objects of the finding (e.g. the response spectrum case 'RSX'), needed when the check has several findings with a fix",
                    },
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
                "required": ["check_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_frame_edit",
            "description": "Propose a change of the section, the property modifiers, or the end releases of frame objects of the model open in SAP2000 or ETABS, selected by names, a group, or a story. Reads the program and changes nothing: returns a change list with one row per frame object and change (old value, new value), the save and copy before the edit, and the unlock that deletes the results of a locked model. Only the engineer applies or rejects it, in the program window; this tool cannot apply it, and a reply in the chat is not a confirmation. Needs import_open_model (or import_open_results) of the same model first. Give at least one of section, modifiers, releases.",
            "parameters": {
                "type": "object",
                "properties": {
                    "selection": {
                        "type": "object",
                        "description": "Exactly one of: frames (names: SAP2000 frame names, ETABS unique names), group (a group name), or story (a story name, with members). SAP2000 has no stories: a story is a level of the read model (describe_model topic 'stories'); without levels it is refused.",
                        "properties": {
                            "frames": {"type": "array", "items": {"type": "string"}, "description": "Frame object names"},
                            "group": {"type": "string", "description": "Group name"},
                            "story": {"type": "string", "description": "Story name: ETABS columns below the level and beams at it"},
                            "members": {"type": "array", "items": {"type": "string", "enum": ["column", "beam", "brace"]}, "description": "Required with story: which frames of the story"},
                        },
                    },
                    "section": {"type": "string", "description": "Name of an existing frame section to assign"},
                    "modifiers": {
                        "type": "object",
                        "description": "Unitless property modifiers to set; the ones not given keep each frame's value",
                        "properties": {name: {"type": "number"} for name in ("area", "shear_area_2", "shear_area_3", "torsion", "i22", "i33", "mass", "weight")},
                    },
                    "releases": {
                        "type": "object",
                        "description": "End releases of both ends, replacing the present ones. Unstable sets (U1, U2, U3, or R1 at both ends; R2 at both ends with U3; R3 at both ends with U2) are refused.",
                        "properties": {
                            "i_end": {"type": "array", "items": {"type": "string", "enum": ["U1", "U2", "U3", "R1", "R2", "R3"]}, "description": "Released degrees of freedom at the I end ([] for none). Required with releases"},
                            "j_end": {"type": "array", "items": {"type": "string", "enum": ["U1", "U2", "U3", "R1", "R2", "R3"]}, "description": "Released degrees of freedom at the J end ([] for none). Required with releases"},
                            "i_fixity": {"type": "object", "description": "Optional partial fixity springs of released degrees of freedom at the I end, e.g. {\"R3\": 5000}: force/length for U, force*length/rad for R, in model units"},
                            "j_fixity": {"type": "object", "description": "Optional partial fixity springs at the J end, as i_fixity"},
                            "force_unit": {"type": "string", "description": "Optional force unit of the springs when not the model's"},
                            "length_unit": {"type": "string", "description": "Optional length unit of the springs when not the model's"},
                        },
                        "required": ["i_end", "j_end"],
                    },
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
                "required": ["selection"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_load_edit",
            "description": "Propose one load edit of the model open in SAP2000 or ETABS: add a load pattern (add_pattern), replace the distributed loads of one pattern on selected frames (frame_loads), or set or add pattern loads of a linear static case (case_loads). Give exactly one. Reads the program and changes nothing: returns a change list (old and new values, the save and copy before the edit, and the unlock that deletes the results of a locked model). Only the engineer applies or rejects it, in the program window; this tool cannot apply it, and a reply in the chat is not a confirmation. Needs import_open_model (or import_open_results) of the same model first. Values are in the model's units.",
            "parameters": {
                "type": "object",
                "properties": {
                    "add_pattern": {
                        "type": "object",
                        "description": "A new load pattern. An undo deletes it (and its case), only while nothing else names it.",
                        "properties": {
                            "name": {"type": "string", "description": "New pattern name (not used by a pattern; with add_load_case, not by a case or combination)"},
                            "pattern_type": {"type": "string", "enum": PATTERN_TYPES, "description": "Load pattern type"},
                            "self_weight_multiplier": {"type": "number", "minimum": 0, "description": "Self-weight multiplier, 0 = none, 1 = full self-weight"},
                            "add_load_case": {"type": "boolean", "description": "True: the program also adds the linear static case of the same name"},
                        },
                        "required": ["name", "pattern_type", "self_weight_multiplier", "add_load_case"],
                    },
                    "frame_loads": {
                        "type": "object",
                        "description": "A distributed force load (force per length) of one pattern on selected frames. It replaces every distributed load of that pattern on each frame; the old ones are logged and an undo sets them again. Give value (uniform over the whole length) or values with relative_distances.",
                        "properties": {
                            "selection": {
                                "type": "object",
                                "description": "Exactly one of: frames (names: SAP2000 frame names, ETABS unique names), group (a group name), or story (a story name, with members), as in propose_frame_edit.",
                                "properties": {
                                    "frames": {"type": "array", "items": {"type": "string"}, "description": "Frame object names"},
                                    "group": {"type": "string", "description": "Group name"},
                                    "story": {"type": "string", "description": "Story name: ETABS columns below the level and beams at it"},
                                    "members": {"type": "array", "items": {"type": "string", "enum": ["column", "beam", "brace"]}, "description": "Required with story: which frames of the story"},
                                },
                            },
                            "pattern": {"type": "string", "description": "An existing load pattern"},
                            "direction": {"type": "string", "enum": DIRECTIONS, "description": "Load direction; gravity acts along -Z"},
                            "value": {"type": "number", "description": "Uniform load over the whole length, force per length in model units"},
                            "values": {"type": "array", "items": {"type": "number"}, "description": "Start and end values of one linear segment, force per length in model units"},
                            "relative_distances": {"type": "array", "items": {"type": "number"}, "description": "Start and end of the segment as fractions of the length (0 to 1); with values"},
                            "force_unit": {"type": "string", "description": "Optional force unit of the values when not the model's"},
                            "length_unit": {"type": "string", "description": "Optional length unit of the values when not the model's"},
                        },
                        "required": ["selection", "pattern", "direction"],
                    },
                    "case_loads": {
                        "type": "object",
                        "description": "Pattern loads of a linear static case to set or add; the case's other loads keep their values.",
                        "properties": {
                            "case": {"type": "string", "description": "An existing linear static case"},
                            "loads": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "pattern": {"type": "string", "description": "An existing load pattern"},
                                        "scale_factor": {"type": "number", "description": "Unitless scale factor, not zero"},
                                    },
                                    "required": ["pattern", "scale_factor"],
                                },
                            },
                        },
                        "required": ["case", "loads"],
                    },
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_combination_edit",
            "description": "Propose a new load combination, or a change of the terms of an existing one, in the model open in SAP2000 or ETABS. A new name adds the combination (combo_type required); an existing name sets or adds the given terms and keeps the others (its type is not changed). Reads the program and changes nothing: returns a change list that only the engineer applies or rejects in the program window; this tool cannot apply it, and a reply in the chat is not a confirmation. Needs import_open_model (or import_open_results) of the same model first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "combination": {"type": "string", "description": "Combination name: new to add one, existing to change it"},
                    "terms": {
                        "type": "array",
                        "description": "Terms to set or add",
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "enum": ["case", "combination"], "description": "An analysis case or another combination"},
                                "name": {"type": "string", "description": "Name of an existing case or combination"},
                                "scale_factor": {"type": "number", "description": "Unitless factor, not zero"},
                            },
                            "required": ["kind", "name", "scale_factor"],
                        },
                    },
                    "combo_type": {"type": "string", "enum": COMBO_TYPE_NAMES, "description": "Required for a new combination; leave out for an existing one"},
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
                "required": ["combination", "terms"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_undo",
            "description": "Propose the undo of the latest edit applied to the model open in SAP2000 or ETABS, from the model's edit log. Each object must still hold the value read back after that edit; otherwise nothing is proposed, because the undo would overwrite a later change. Changes nothing: returns a change list that only the engineer applies or rejects in the program window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_edits",
            "description": "List the edits applied to the model that was read (its edit log beside the model file): each change list, whether it was applied, rolled back, or undone, and the copy made before the first edit. Read-only.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "select_objects",
            "description": "Show objects to the engineer in SAP2000 or ETABS: clear the program's selection and select the given joints, frames, and areas of the model that was read (import_open_model or import_open_results). Changes only the selection, never the model, its lock, or its results. Objects of other kinds (load patterns, cases, stories) are listed as not selectable.",
            "parameters": {
                "type": "object",
                "properties": {
                    "objects": {
                        "type": "array",
                        "description": "The objects, by the IDs of the read model, as a finding's raw_objects give them",
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "description": "Object kind of the read model, e.g. 'joint', 'frame', 'area'"},
                                "id": {"type": "string", "description": "Object ID of the read model (the second item of a raw_objects pair)"},
                            },
                            "required": ["kind", "id"],
                        },
                    },
                    "process_id": {
                        "type": "integer",
                        "description": "Optional Windows process ID of the SAP2000.exe or ETABS.exe instance when multiple instances are running",
                    },
                },
                "required": ["objects"],
            },
        },
    },
]


ENGINEERING_TOOL_SCHEMAS.extend([
    {"type": "function", "function": {
        "name": "apply_roof_loads",
        "description": "Generate roof live and optional snow loads in model units.",
        "parameters": {"type": "object", "properties": {
            "existing_loads": _EXISTING_LOADS,
            **{key: {"type": "number"} for key in (
                "tributary_width", "ground_snow_load", "roof_live_load", "tributary_area",
                "exposure_factor_ce", "roof_r_value", "thermal_factor_ct")},
            "one_way_span": {"type": "string", "enum": ["x", "y"]},
            "two_way": {"type": "boolean"},
            "thermal_condition": {"type": "string", "enum": [
                "heated_unventilated", "unheated", "freezer", "greenhouse"]},
            "risk_category": {"type": "string"},
            "snow_case_id": {"type": "string"},
            "roof_live_case_id": {"type": "string"},
        }, "required": []}}},
    {"type": "function", "function": {
        "name": "distribute_area_loads",
        "description": "Distribute area panels onto bounding beams in their own load patterns.",
        "parameters": {"type": "object", "properties": {
            "existing_loads": _EXISTING_LOADS,
            "target_case_id": {"type": "string"},
            "load_type_filter": {"type": "string"},
            "design_action": {"type": "string", "enum": ["moment", "shear"]},
        }, "required": []}}},
])


def get_tool_schemas() -> List[Dict[str, Any]]:
    """Return all tool schemas formatted for LLM function calling."""
    return list(ENGINEERING_TOOL_SCHEMAS)


_PARAMETER_TYPES: Dict[str, Dict[str, Any]] = {
    t["function"]["name"]: {k: v.get("type") for k, v in t["function"]["parameters"].get("properties", {}).items()}
    for t in ENGINEERING_TOOL_SCHEMAS
}
_OMITTED = {"none", "null", ""}


def normalize_tool_arguments(tool_name: str, arguments: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
    """
    Top-level scalar arguments decoded by their schema type: models sometimes send JSON scalars as strings.

    - 'None', 'null', or '' for a boolean, number, or integer parameter: the argument is omitted;
    - 'true' / 'false' for a boolean, a numeric string for a number or integer: converted;
    - any other string for those types: an error message (the call is refused, never guessed).

    Returns (arguments, error message or None). Other parameters pass through unchanged.
    """
    declared = _PARAMETER_TYPES.get(tool_name, {})
    out: Dict[str, Any] = {}
    for key, value in arguments.items():
        kind = declared.get(key)
        if kind not in ("boolean", "number", "integer") or not isinstance(value, str):
            out[key] = value
            continue
        text = value.strip().lower()
        if text in _OMITTED:
            continue
        if kind == "boolean":
            if text not in ("true", "false"):
                return arguments, f"Argument {key!r} of {tool_name} must be true or false; got {value!r}."
            out[key] = text == "true"
            continue
        try:
            number = float(text)
        except ValueError:
            return arguments, f"Argument {key!r} of {tool_name} must be a number; got {value!r}."
        if kind == "integer":
            if not number.is_integer():
                return arguments, f"Argument {key!r} of {tool_name} must be an integer; got {value!r}."
            out[key] = int(number)
        else:
            out[key] = number
    return out, None
