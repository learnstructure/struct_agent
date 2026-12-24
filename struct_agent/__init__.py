"""
struct_agent - AI orchestration layer for the Structural Engineering Ecosystem.

This package provides a thin, framework-independent tool layer on top of
``struct_core``, ``fem2d``, ``aci318``, and ``struct_draw``. It performs no
engineering calculations itself.

Public entry points:
- :class:`StructAgent`         — top-level orchestrator (deterministic, no LLM)
- :func:`create_project`        — Model tool
- :func:`inspect_project`       — Model tool
- :func:`modify_project`        — Model tool
- :func:`split_section`         — Model tool
- :func:`validate_model`        — Model validation tool
- :func:`run_analysis`          — Analysis tool (fem2d → struct_core)
- :func:`inspect_analysis_results`
- :func:`run_design`            — Design tool (aci318 → struct_core)
- :func:`inspect_design_results`
- :func:`generate_drawings`     — Drawing tool (struct_draw)
- :class:`WorkflowStage`        — Workflow state machine
- :class:`ToolResult`           — Structured tool return type
- :class:`AgentError`           — Engineered, machine-readable errors
"""

from .agent import StructAgent
from .state.project_state import (
    WorkflowStage,
    ProjectState,
    StageTransitionError,
)
from .tools.base import ToolResult, AgentError
from .tools.model import (
    create_project,
    create_frame_model,
    create_model_from_plan_draft,
    inspect_project,
    modify_project,
    set_project_units,
    save_project,
    load_project,
)
from .tools.analysis import (
    run_analysis,
    set_second_order_method,
    inspect_analysis_results,
)
from .tools.dynamics import (
    run_time_history,
    inspect_dynamic_results,
)
from .tools.design import (
    run_design,
    inspect_design_results,
    inspect_detailing_results,
)
from .tools.generated_loads import recompute_generated_loads
from .tools.load_patterns import set_load_pattern_types
from .tools.design_bars import set_bar_coating
from .tools.design_beams import set_beam_support_moment
from .tools.design_deflection import set_deflection_preferences
from .tools.design_selection import check_selected_design, describe_design_combinations
from .tools.combination_evaluation import evaluate_combination
from .tools.section_split import split_section
from .tools.loads import (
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
from .tools.analysis_cases import analysis_case_statuses, define_modal_analysis, delete_analysis_case
from .tools.modifiers import apply_aci_stiffness_modifiers
from .tools.rsa_cases import define_response_spectrum_analysis
from .tools.seismic_definitions import fill_seismic_definition_from_criteria
from .tools.spectrum_functions import define_response_spectrum_function, delete_response_spectrum_function
from .tools.diaphragms import define_rigid_diaphragms
from .tools.seismic_criteria import set_seismic_criteria
from .tools.sizing import preliminary_sizing
from .tools.drawing import generate_drawings, generate_framing_drawings
from .tools.link import (
    import_from_sap2000,
    export_to_sap2000,
    import_from_etabs,
    export_to_etabs,
    verify_with_csi,
)
from .tools.model_check import (
    check_model,
    check_results,
    describe_model,
    describe_results,
    export_model_check_report,
    import_open_model,
    import_open_results,
)
from .tools.model_edit import (
    describe_edits,
    propose_combination_edit,
    propose_fix,
    propose_frame_edit,
    propose_load_edit,
    propose_undo,
)
from .tools.selection import select_objects
from .validation.model import validate_model
from .llm import (
    AgentRunner,
    LLMEvent,
    ThoughtEvent,
    ToolCallEvent,
    ToolResultEvent,
    StateUpdateEvent,
    TextChunkEvent,
    CompleteEvent,
    EditProposalEvent,
    ErrorEvent,
    BaseLLMProvider,
    LLMResponse,
    ToolCallRequest,
    get_provider,
)

__version__ = "0.1.0"

__all__ = [
    "StructAgent",
    "AgentRunner",
    "LLMEvent",
    "ThoughtEvent",
    "ToolCallEvent",
    "ToolResultEvent",
    "StateUpdateEvent",
    "TextChunkEvent",
    "CompleteEvent",
    "ErrorEvent",
    "BaseLLMProvider",
    "LLMResponse",
    "ToolCallRequest",
    "get_provider",
    "WorkflowStage",
    "ProjectState",
    "StageTransitionError",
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
    "save_project",
    "load_project",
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
    "analysis_case_statuses",
    "set_load_pattern_types",
    "generate_load_combinations",
    "select_design_combinations",
    "describe_design_combinations",
    "check_selected_design",
    "evaluate_combination",
    "validate_model",
    "run_analysis",
    "set_beam_support_moment",
    "set_bar_coating",
    "set_deflection_preferences",
    "set_second_order_method",
    "inspect_analysis_results",
    "run_time_history",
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
    "EditProposalEvent",
]
