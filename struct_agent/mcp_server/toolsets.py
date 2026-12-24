"""
The toolsets of the MCP server and the safety class of each tool (``MCP_PLAN.md`` §3.2 and §4). Data only: the server
lists and calls the tools of one toolset from the agent's registry (``get_tool_schemas``, ``AgentRunner``) and from the
server's own tools (``host_tools.py``), so a new registry tool needs one line here and no server code.
``tests/test_mcp_toolsets.py`` fails until every registry and server tool is placed in a toolset or in
:data:`NOT_OFFERED`.
"""

from __future__ import annotations

from typing import Dict, Tuple

# Safety classes (MCP_PLAN.md §3.2)
READS = "R"              # reads only: the server's project, or the engineer's program without any change
CHANGES_PROJECT = "P"    # changes only the server's own project; nothing outside the server process changes
WRITES_FILE = "F"        # writes a file on the engineer's computer (inside the work folder)
SELECTS = "S"            # changes the program's selection, never the model, its lock, or its results
STARTS_PROGRAM = "C"     # starts its own SAP2000 or ETABS instance, uses it, and closes it
CHANGES_MODEL = "M"      # would change the engineer's model (a change list that a host applies)

TOOL_CLASSES: Dict[str, str] = {
    "inspect_project": READS,
    "validate_model": READS,
    "inspect_analysis_results": READS,
    "inspect_dynamic_results": READS,
    "analysis_case_statuses": READS,
    "inspect_design_results": READS,
    "inspect_detailing_results": READS,
    "describe_model": READS,
    "describe_results": READS,
    "describe_edits": READS,
    # The two open-model reads change nothing in the program but replace the server's project
    "import_open_model": CHANGES_PROJECT,
    "import_open_results": CHANGES_PROJECT,
    "check_model": CHANGES_PROJECT,      # stores its report on the project
    "check_results": CHANGES_PROJECT,    # stores its report on the project
    "create_frame_model": CHANGES_PROJECT,
    "create_model_from_plan_draft": CHANGES_PROJECT,
    "create_project": CHANGES_PROJECT,
    "set_project_units": CHANGES_PROJECT,
    "modify_project": CHANGES_PROJECT,
    "split_section": CHANGES_PROJECT,
    "define_rigid_diaphragms": CHANGES_PROJECT,
    "preliminary_sizing": CHANGES_PROJECT,
    "apply_gravity_loads": CHANGES_PROJECT,
    "apply_aci_stiffness_modifiers": CHANGES_PROJECT,
    "apply_self_weight": CHANGES_PROJECT,
    "set_seismic_criteria": CHANGES_PROJECT,
    "apply_seismic_loads": CHANGES_PROJECT,
    "apply_wind_loads": CHANGES_PROJECT,
    "apply_roof_loads": CHANGES_PROJECT,
    "distribute_area_loads": CHANGES_PROJECT,
    "define_mass_source": CHANGES_PROJECT,
    "define_modal_analysis": CHANGES_PROJECT,
    "define_response_spectrum_function": CHANGES_PROJECT,
    "delete_response_spectrum_function": CHANGES_PROJECT,
    "fill_seismic_definition_from_criteria": CHANGES_PROJECT,
    "define_response_spectrum_analysis": CHANGES_PROJECT,
    "delete_analysis_case": CHANGES_PROJECT,
    "set_load_pattern_types": CHANGES_PROJECT,
    "generate_load_combinations": CHANGES_PROJECT,
    "select_design_combinations": CHANGES_PROJECT,
    "set_beam_support_moment": CHANGES_PROJECT,
    "set_bar_coating": CHANGES_PROJECT,
    "set_deflection_preferences": CHANGES_PROJECT,
    "set_second_order_method": CHANGES_PROJECT,
    "run_analysis": CHANGES_PROJECT,
    "run_time_history": CHANGES_PROJECT,
    "run_response_spectrum": CHANGES_PROJECT,
    "run_design": CHANGES_PROJECT,
    "import_from_sap2000": CHANGES_PROJECT,
    "import_from_etabs": CHANGES_PROJECT,
    # F, and P: the exports also recompute the generated loads of the server's project before they write (D9)
    "export_to_sap2000": WRITES_FILE,
    "export_to_etabs": WRITES_FILE,
    "generate_drawings": WRITES_FILE,
    "export_model_check_report": WRITES_FILE,
    "select_objects": SELECTS,
    "verify_with_csi": STARTS_PROGRAM,   # and may run and store an analysis of the server's project
    "propose_fix": CHANGES_MODEL,
    "propose_frame_edit": CHANGES_MODEL,
    "propose_load_edit": CHANGES_MODEL,
    "propose_combination_edit": CHANGES_MODEL,
    "propose_undo": CHANGES_MODEL,
    # Server tools (host_tools.py)
    "save_project": WRITES_FILE,
    "open_project": CHANGES_PROJECT,
    "list_programs": READS,              # attaches to each running instance, reads, and releases
}

# The tools whose result replaces the server's project (AgentRunner.apply_tool_call takes the result's new project):
# MCP destructiveHint (MCP_PLAN.md §3.2, Q8). modify_project changes the project in place and is not one of them;
# open_project is a server tool.
REPLACES_PROJECT: Tuple[str, ...] = (
    "create_project",
    "create_frame_model",
    "create_model_from_plan_draft",
    "import_open_model",
    "import_open_results",
    "import_from_sap2000",
    "import_from_etabs",
    "open_project",
)

# One toolset per server process (--toolset; MCP_PLAN.md §4)
TOOLSETS: Dict[str, Tuple[str, ...]] = {
    # The open-model assistant: reads and checks the model open in SAP2000 or ETABS
    "assistant": (
        "import_open_model",
        "import_open_results",
        "check_model",
        "describe_model",
        "check_results",
        "describe_results",
        "export_model_check_report",
        "describe_edits",
        "select_objects",
        # Server tool (host_tools.py)
        "list_programs",
    ),
    # Modeling, analysis, design, and exchange on the server's own project
    "design": (
        "create_frame_model",
        "create_model_from_plan_draft",
        "create_project",
        "inspect_project",
        "set_project_units",
        "modify_project",
        "split_section",
        "define_rigid_diaphragms",
        "preliminary_sizing",
        "apply_gravity_loads",
        "apply_aci_stiffness_modifiers",
        "apply_self_weight",
        "set_seismic_criteria",
        "apply_seismic_loads",
        "apply_wind_loads",
        "apply_roof_loads",
        "distribute_area_loads",
        "define_mass_source",
        "define_modal_analysis",
        "define_response_spectrum_function",
        "delete_response_spectrum_function",
        "fill_seismic_definition_from_criteria",
        "define_response_spectrum_analysis",
        "delete_analysis_case",
        "analysis_case_statuses",
        "set_load_pattern_types",
        "generate_load_combinations",
        "select_design_combinations",
        "set_beam_support_moment",
        "set_bar_coating",
        "set_deflection_preferences",
        "set_second_order_method",
        "validate_model",
        "run_analysis",
        "inspect_analysis_results",
        "run_time_history",
        "run_response_spectrum",
        "inspect_dynamic_results",
        "run_design",
        "inspect_design_results",
        "inspect_detailing_results",
        "generate_drawings",
        "import_from_sap2000",
        "export_to_sap2000",
        "import_from_etabs",
        "export_to_etabs",
        "verify_with_csi",
        # Server tools (host_tools.py)
        "save_project",
        "open_project",
    ),
}

# Registry tools that no toolset offers in v1: change lists that only a host may apply (MCP_PLAN.md §3.1)
NOT_OFFERED: Tuple[str, ...] = (
    "propose_fix",
    "propose_frame_edit",
    "propose_load_edit",
    "propose_combination_edit",
    "propose_undo",
)
