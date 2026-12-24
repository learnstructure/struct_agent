"""
struct_agent.tools - High-level engineering operations exposed to the agent.

Each tool is a small, explicit, strongly-typed function that wraps the
underlying engineering libraries (struct_core, fem2d, aci318, struct_draw).
Tools return structured :class:`ToolResult` objects and never invent
engineering data.

Internal modules (units_input, seismic_criteria, model_state, materials, frame_stability)
provide domain-specific physics engines, cryptographic state stamps, and input
range checks invoked internally by tools; they are not directly exposed as agent actions.
"""

from .base import ToolResult, AgentError
from .model import (
    create_project,
    create_frame_model,
    create_model_from_plan_draft,
    inspect_project,
    modify_project,
    set_project_units,
)
from ..validation.model import validate_model
from .diaphragms import define_rigid_diaphragms
from .seismic_criteria import set_seismic_criteria
from .section_split import split_section
from .sizing import preliminary_sizing
from .load_patterns import set_load_pattern_types
from .loads import (
    apply_gravity_loads,
    apply_roof_loads,
    apply_seismic_loads,
    apply_self_weight,
    apply_wind_loads,
    define_mass_source,
    distribute_area_loads,
    generate_load_combinations,
    select_design_combinations,
)
from .analysis_cases import analysis_case_statuses, define_modal_analysis, delete_analysis_case
from .modifiers import apply_aci_stiffness_modifiers
from .rsa_cases import define_response_spectrum_analysis
from .seismic_definitions import fill_seismic_definition_from_criteria
from .spectrum_functions import define_response_spectrum_function, delete_response_spectrum_function
from .generated_loads import recompute_generated_loads
from .analysis import run_analysis, inspect_analysis_results, set_second_order_method
from .dynamics import run_time_history, run_response_spectrum, inspect_dynamic_results
from .design_bars import set_bar_coating
from .design_beams import set_beam_support_moment
from .design_deflection import set_deflection_preferences
from .design import run_design, inspect_design_results, inspect_detailing_results
from .drawing import generate_drawings, generate_framing_drawings
from .link import (
    import_from_sap2000,
    export_to_sap2000,
    import_from_etabs,
    export_to_etabs,
    verify_with_csi,
)
from .model_edit import (
    describe_edits,
    propose_combination_edit,
    propose_fix,
    propose_frame_edit,
    propose_load_edit,
    propose_undo,
)
from .selection import select_objects
from .model_check import (
    check_model,
    check_results,
    describe_model,
    describe_results,
    export_model_check_report,
    import_open_model,
    import_open_results,
)

__all__ = [
    "ToolResult",
    "AgentError",
    "create_project",
    "create_frame_model",
    "create_model_from_plan_draft",
    "inspect_project",
    "modify_project",
    "split_section",
    "set_project_units",
    "define_rigid_diaphragms",
    "set_seismic_criteria",
    "validate_model",
    "preliminary_sizing",
    "apply_gravity_loads",
    "apply_seismic_loads",
    "apply_wind_loads",
    "recompute_generated_loads",
    "apply_roof_loads",
    "distribute_area_loads",
    "apply_aci_stiffness_modifiers",
    "apply_self_weight",
    "define_mass_source",
    "define_modal_analysis",
    "define_response_spectrum_analysis",
    "define_response_spectrum_function",
    "delete_response_spectrum_function",
    "fill_seismic_definition_from_criteria",
    "delete_analysis_case",
    "set_load_pattern_types",
    "generate_load_combinations",
    "select_design_combinations",
    "run_analysis",
    "set_beam_support_moment",
    "set_bar_coating",
    "set_deflection_preferences",
    "set_second_order_method",
    "inspect_analysis_results",
    "run_time_history",
    "run_response_spectrum",
    "inspect_dynamic_results",
    "run_design",
    "inspect_design_results",
    "inspect_detailing_results",
    "generate_drawings",
    "generate_framing_drawings",
    "import_from_sap2000",
    "export_to_sap2000",
    "import_from_etabs",
    "export_to_etabs",
    "verify_with_csi",
    "import_open_model",
    "import_open_results",
    "check_model",
    "check_results",
    "describe_model",
    "describe_results",
    "export_model_check_report",
    "propose_fix",
    "propose_frame_edit",
    "propose_load_edit",
    "propose_combination_edit",
    "propose_undo",
    "describe_edits",
    "select_objects",
]
