"""
Autonomous agent runner and multi-turn execution loop.

Coordinates the conversation between the LLM brain and the deterministic
structural engineering tool layer.
"""

from __future__ import annotations

import difflib
import inspect
import json
import logging
import re
from typing import Any, Callable, Dict, Generator, List, Optional, Union

logger = logging.getLogger(__name__)

# A server that cannot parse the model's tool call answers 500 (Ollama: "XML syntax error ..." from its qwen parser)
_UNPARSED_TOOL_CALL = re.compile(r"status 500:.*(?:XML syntax error|error parsing tool call)", re.I | re.S)

from struct_core import Project
from struct_link.backends.csi.com import COMError

from ..state.project_state import ProjectState, StageTransitionError, WorkflowStage
from ..tools import (
    apply_gravity_loads,
    apply_seismic_loads,
    apply_aci_stiffness_modifiers,
    apply_self_weight,
    apply_wind_loads,
    apply_roof_loads,
    distribute_area_loads,
    check_model,
    check_results,
    create_frame_model,
    create_model_from_plan_draft,
    create_project,
    define_mass_source,
    define_modal_analysis,
    define_response_spectrum_analysis,
    define_response_spectrum_function,
    define_rigid_diaphragms,
    delete_analysis_case,
    delete_response_spectrum_function,
    fill_seismic_definition_from_criteria,
    analysis_case_statuses,
    describe_edits,
    describe_model,
    describe_results,
    export_model_check_report,
    export_to_etabs,
    export_to_sap2000,
    generate_drawings,
    generate_load_combinations,
    select_design_combinations,
    import_from_etabs,
    import_from_sap2000,
    import_open_model,
    import_open_results,
    inspect_analysis_results,
    inspect_design_results,
    inspect_detailing_results,
    inspect_project,
    modify_project,
    preliminary_sizing,
    propose_combination_edit,
    propose_fix,
    propose_frame_edit,
    propose_load_edit,
    propose_undo,
    run_analysis,
    run_time_history,
    run_response_spectrum,
    select_objects,
    split_section,
    inspect_dynamic_results,
    run_design,
    set_load_pattern_types,
    set_project_units,
    set_bar_coating,
    set_beam_support_moment,
    set_deflection_preferences,
    set_second_order_method,
    set_seismic_criteria,
    verify_with_csi,
)
from ..edits import EditSession, change_list_lines, entry_lines
from ..tools.base import AgentError, ToolResult
from ..validation.model import validate_model
from ..vision.encoding import build_multimodal_message
from .events import (
    CompleteEvent,
    EditProposalEvent,
    ErrorEvent,
    LLMEvent,
    StateUpdateEvent,
    TextChunkEvent,
    ThoughtEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from .prompts import DEFAULT_SYSTEM_PROMPT, build_system_prompt
from .providers import BaseLLMProvider, get_provider
from .schemas import get_tool_schemas, normalize_tool_arguments


def serialize_tool_result(obj: Any) -> Any:
    """A tool result (or part of one) as JSON-ready data, as the language model receives it: objects by their
    ``to_dict``, pydantic models by ``model_dump``, a ``project`` as a one-line summary, and a ``read_report`` as
    counts and its dropped items. Every host of the tools (the agent's runner, the MCP server) serializes with it."""
    if hasattr(obj, "to_dict"):
        return serialize_tool_result(obj.to_dict())
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            if k == "project" and hasattr(v, "metadata"):
                title = getattr(v.metadata, "title", "Untitled")
                n_nodes = len(getattr(v.model, "nodes", []))
                n_elems = len(getattr(v.model, "elements", []))
                cleaned[k] = f"Project(title={title!r}, nodes={n_nodes}, elements={n_elems})"
            elif k == "read_report" and hasattr(v, "inventory") and hasattr(v, "model_dump"):
                inv = v.inventory
                counts_by_kind: Dict[str, int] = {}
                serialized_drops: List[Dict[str, Any]] = []
                for item in v.dropped_items:
                    if hasattr(item, "kind") and hasattr(item, "label"):
                        counts_by_kind[item.kind] = counts_by_kind.get(item.kind, 0) + 1
                        serialized_drops.append(
                            {
                                "kind": item.kind,
                                "label": item.label,
                                "object_ids": list(item.object_ids),
                            }
                        )
                    else:
                        serialized_drops.append({"kind": "unknown", "label": str(item), "object_ids": []})
                cleaned[k] = {
                    "program": v.program,
                    "version": v.version,
                    "model_file": v.model_file,
                    "units": v.units,
                    "n_dropped_items": len(v.dropped_items),
                    "dropped_counts_by_kind": dict(sorted(counts_by_kind.items())),
                    "dropped_items": serialized_drops,
                    "messages": list(v.messages),
                    "object_label_counts": {kind: len(entries) for kind, entries in v.object_labels.items()},
                    "inventory_counts": {
                        "load_patterns": len(inv.load_patterns),
                        "analysis_cases": len(inv.analysis_cases),
                        "combinations": len(inv.combinations),
                        "mass_sources": len(inv.mass_sources),
                        "diaphragms": len(inv.diaphragms),
                    },
                }
            else:
                cleaned[k] = serialize_tool_result(v)
        return cleaned
    if isinstance(obj, list):
        return [serialize_tool_result(x) for x in obj]
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, (int, float, str, bool, type(None))):
        return obj
    return str(obj)


def _unknown_argument_refusal(tool_name: str, valid: List[str], arguments: Dict[str, Any]) -> Optional[ToolResult]:
    """The refusal of a call whose arguments name anything but the offered schema's properties ``valid``
    (``MCP_PLAN.md`` §3.3, P18), or None. A parameter of the tool function that the schema does not offer (for example
    ``verify_with_csi``'s ``program_path``, or ``project`` itself) stays for direct Python calls only, and a function's
    ``**kwargs`` takes only the schema's properties. The hint and the parameter list come from the schema."""
    unknown = [key for key in arguments if key not in valid]
    if not unknown:
        return None
    names = []
    for key in unknown:
        close = difflib.get_close_matches(key.lower(), valid, n=1, cutoff=0.6)
        names.append(repr(key) + (f" (did you mean {close[0]!r}?)" if close else ""))
    return ToolResult.failure(
        tool_name,
        AgentError(
            error_type="invalid_arguments",
            message=(
                f"Tool {tool_name!r} has no parameter {', '.join(names)}, so the call was not executed. "
                + (f"Its parameters are: {', '.join(valid)}." if valid else "It takes no parameters.")
            ),
        ),
    )


# Tools that change the sections of the members, left out with ``allow_resizing=False``
RESIZING_TOOLS = ("modify_project", "split_section")


class AgentRunner:
    """
    Autonomous Structural Engineering Agent orchestrator.

    Runs an event-driven multi-turn loop where the LLM reasons, calls tools,
    inspects results, self-corrects on failures, and completes structural designs.
    """

    def __init__(
        self,
        provider: Union[str, BaseLLMProvider] = "auto",
        model: str = "gpt-4o",
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        base_url: Optional[str] = None,
        custom_instructions: str = "",
        max_turns: int = 20,
        temperature: float = 0.0,
        seed: Optional[int] = None,
        timeout: Optional[float] = None,
        allow_model_recreation: bool = True,
        allow_resizing: bool = True,
        max_tokens: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
    ):
        self.allow_model_recreation = allow_model_recreation
        self.allow_resizing = allow_resizing

        target_base = base_url or api_base
        if isinstance(provider, BaseLLMProvider):
            self.provider = provider
        else:
            self.provider = get_provider(
                provider,
                model=model,
                api_key=api_key,
                api_base=target_base,
                timeout=timeout,
            )

        if max_tokens:
            self.provider.max_tokens = max_tokens
        if reasoning_effort:
            self.provider.reasoning_effort = reasoning_effort

        self.max_turns = max_turns
        self.temperature = temperature
        self.seed = seed
        self.system_prompt = build_system_prompt(
            custom_instructions=custom_instructions,
            allow_resizing=allow_resizing,
        )

        self.tools = [
            t
            for t in get_tool_schemas()
            if allow_resizing or t["function"]["name"] not in RESIZING_TOOLS
        ]

        self.project = None
        self.read_report = None
        self.state = ProjectState()
        # Change lists of the edit tools, applied only through confirm_edit (MODEL_EDITS_PLAN.md §4.1)
        self.edit_session = EditSession()
        # outcomes of confirm_edit and reject_edit, and the host's notes (queue_host_note), for the model's next turn
        self._host_messages: List[str] = []

        self.messages = [
            {"role": "system", "content": self.system_prompt}
        ]
        self._last_results = {}
        self.repeated_calls = 0
        self.rejected_tool_calls = 0

        self._tool_map = {
            "create_frame_model": create_frame_model,
            "create_model_from_plan_draft": create_model_from_plan_draft,
            "create_project": create_project,
            "inspect_project": inspect_project,
            "modify_project": modify_project,
            "split_section": split_section,
            "set_project_units": set_project_units,
            "define_mass_source": define_mass_source,
            "define_modal_analysis": define_modal_analysis,
            "define_response_spectrum_analysis": define_response_spectrum_analysis,
            "define_response_spectrum_function": define_response_spectrum_function,
            "delete_response_spectrum_function": delete_response_spectrum_function,
            "fill_seismic_definition_from_criteria": fill_seismic_definition_from_criteria,
            "delete_analysis_case": delete_analysis_case,
            "analysis_case_statuses": analysis_case_statuses,
            "define_rigid_diaphragms": define_rigid_diaphragms,
            "set_seismic_criteria": set_seismic_criteria,
            "preliminary_sizing": preliminary_sizing,
            "apply_gravity_loads": apply_gravity_loads,
            "apply_seismic_loads": apply_seismic_loads,
            "apply_wind_loads": apply_wind_loads,
            "apply_roof_loads": apply_roof_loads,
            "distribute_area_loads": distribute_area_loads,
            "apply_aci_stiffness_modifiers": apply_aci_stiffness_modifiers,
            "apply_self_weight": apply_self_weight,
            "set_load_pattern_types": set_load_pattern_types,
            "generate_load_combinations": generate_load_combinations,
            "select_design_combinations": select_design_combinations,
            "set_beam_support_moment": set_beam_support_moment,
            "set_bar_coating": set_bar_coating,
            "set_deflection_preferences": set_deflection_preferences,
            "set_second_order_method": set_second_order_method,
            "validate_model": validate_model,
            "run_analysis": run_analysis,
            "inspect_analysis_results": inspect_analysis_results,
            "run_time_history": run_time_history,
            "run_response_spectrum": run_response_spectrum,
            "inspect_dynamic_results": inspect_dynamic_results,
            "run_design": run_design,
            "inspect_design_results": inspect_design_results,
            "inspect_detailing_results": inspect_detailing_results,
            "generate_drawings": generate_drawings,
            "import_from_sap2000": import_from_sap2000,
            "export_to_sap2000": export_to_sap2000,
            "import_from_etabs": import_from_etabs,
            "export_to_etabs": export_to_etabs,
            "verify_with_csi": verify_with_csi,
            "import_open_model": import_open_model,
            "import_open_results": import_open_results,
            "check_model": check_model,
            "describe_model": describe_model,
            "check_results": check_results,
            "describe_results": describe_results,
            "export_model_check_report": export_model_check_report,
            "propose_fix": propose_fix,
            "propose_frame_edit": propose_frame_edit,
            "propose_load_edit": propose_load_edit,
            "propose_combination_edit": propose_combination_edit,
            "propose_undo": propose_undo,
            "describe_edits": describe_edits,
            "select_objects": select_objects,
        }

    def add_host_tools(self, functions: Dict[str, Callable[..., ToolResult]]) -> None:
        """Tools of one host for this runner instance only (the MCP server's ``save_project`` and ``open_project``,
        ``MCP_PLAN.md`` §2.5). They run through :meth:`apply_tool_call` with the registry tools' checks; the host
        offers one by adding its schema to ``tools``, and a call to one it does not offer is ``tool_not_available``.
        A registry name is refused: a host tool never replaces a registry tool."""
        taken = sorted(set(functions) & set(self._tool_map))
        if taken:
            raise ValueError(f"Host tools {taken} have the names of tools already registered.")
        self._tool_map.update(functions)

    def reset(self) -> None:
        self.project = None
        self.read_report = None
        self.state = ProjectState()
        self.edit_session = EditSession()
        self._host_messages = []
        self.messages = [
            {"role": "system", "content": self.system_prompt}
        ]
        self._last_results = {}
        self.repeated_calls = 0
        self.rejected_tool_calls = 0

    def apply_tool_call(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        arguments, problem = normalize_tool_arguments(tool_name, arguments)
        if problem:
            result = ToolResult.failure(
                tool_name,
                AgentError(error_type="invalid_input", message=problem),
            )
        else:
            result = self._execute_tool(tool_name, arguments)

        self.state.log_tool(
            tool_name,
            status="success" if result.ok else "failed",
            payload=result.data if result.ok else None,
        )

        if result.ok and isinstance(result.data, dict) and "change_list" in result.data:
            # Held as pending; only the host applies it, after a person confirms (confirm_edit)
            change_list = self.edit_session.register(result.data["change_list"])
            result.data["change_list"] = change_list
            result.data["change_list_lines"] = change_list_lines(change_list)

        if result.ok and isinstance(result.data, dict) and "project" in result.data:
            self.project = result.data["project"]
            self.read_report = result.data["read_report"] if "read_report" in result.data else None

        if result.ok and result.next_suggested_stage:
            try:
                self.state.advance_to(WorkflowStage(result.next_suggested_stage))
            except (ValueError, KeyError, StageTransitionError) as e:
                logger.warning("Could not advance to suggested stage '%s': %s", result.next_suggested_stage, e)

        return result

    def _execute_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        fn = self._tool_map.get(tool_name)
        if not fn:
            return ToolResult.failure(
                tool_name,
                AgentError(
                    error_type="unknown_tool",
                    message=f"Tool {tool_name!r} is not registered in struct_agent.",
                ),
            )

        offered = {t["function"]["name"]: t["function"] for t in self.tools}
        if tool_name not in offered:
            return ToolResult.failure(
                tool_name,
                AgentError(
                    error_type="tool_not_available",
                    message=f"Tool {tool_name!r} is not available in this run.",
                ),
            )

        resizing_tools = frozenset({
            "preliminary_sizing",
            "create_model_from_plan_draft",
            "create_project",
            "import_from_etabs",
            "import_from_sap2000",
            "import_open_model",
            "import_open_results",
            "create_frame_model",
        })

        if not self.allow_model_recreation and tool_name in resizing_tools:
            has_run_design = any(
                entry.get("tool") == "run_design" and entry.get("status") == "success"
                for entry in getattr(self.state, "tool_log", [])
            )
            if has_run_design:
                return ToolResult.failure(
                    tool_name,
                    AgentError(
                        error_type="ablation_guard",
                        message=(
                            f"Tool {tool_name!r} is blocked: re-creating or resizing the model "
                            "is prohibited in ablated (single-pass) mode after design checks have been performed."
                        ),
                    ),
                )

        refusal = _unknown_argument_refusal(tool_name, list(offered[tool_name]["parameters"]["properties"]), arguments)
        if refusal is not None:
            return refusal

        params = inspect.signature(fn).parameters
        call_args = dict(arguments)
        if "project" in params and "project" not in call_args:
            call_args["project"] = self.project

        try:
            return fn(**call_args)
        except Exception as exc:
            return ToolResult.failure(
                tool_name,
                AgentError(
                    error_type="tool_execution_error",
                    message=(
                        f"Execution of tool '{tool_name}' failed: {exc}. "
                        "Please verify the arguments against the tool schema."
                    ),
                ),
            )

    def run_stream(
        self,
        user_prompt: str,
        attachments: Optional[List[str]] = None,
    ) -> Generator[LLMEvent, None, str]:
        user_msg = build_multimodal_message(user_prompt, attachments)
        self.messages.append(user_msg)
        turn_count = 0
        final_answer = ""
        governing_dcr = None
        passed = None
        concluded = False

        while turn_count < self.max_turns:
            turn_count += 1
            self._flush_host_messages()

            gen_kwargs = {
                "messages": self.messages,
                "tools": self.tools,
                "temperature": self.temperature,
            }
            if self.seed is not None:
                gen_kwargs["seed"] = self.seed

            try:
                llm_response = self.provider.generate(**gen_kwargs)
            except Exception as exc:
                if _UNPARSED_TOOL_CALL.search(str(exc)):
                    # The model wrote a tool call the server could not parse; like a call with invalid
                    # arguments, it is refused back to the model and costs the turn.
                    self.rejected_tool_calls += 1
                    self.messages.append({
                        "role": "user",
                        "content": (
                            "Your previous response contained a tool call that the server could not parse "
                            f"({exc}), so it was not executed. Re-issue the call with well-formed arguments."
                        ),
                    })
                    continue
                yield ErrorEvent(f"LLM Provider error: {exc}")
                return f"Error during generation: {exc}"

            assistant_msg = {"role": "assistant"}
            if llm_response.content:
                assistant_msg["content"] = llm_response.content
                yield TextChunkEvent(llm_response.content)

            if llm_response.has_tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments),
                        },
                    }
                    for tc in llm_response.tool_calls
                ]
                if llm_response.reasoning:
                    assistant_msg["reasoning"] = llm_response.reasoning

            self.messages.append(assistant_msg)

            if not llm_response.has_tool_calls:
                final_answer = llm_response.content or ""
                concluded = True
                break

            for tool_call in llm_response.tool_calls:
                t_name = tool_call.name
                t_args = normalize_tool_arguments(t_name, tool_call.arguments or {})[0]
                t_id = tool_call.id

                yield ToolCallEvent(tool_name=t_name, call_id=t_id, arguments=t_args)

                result = self.apply_tool_call(t_name, t_args)

                if result.ok and isinstance(result.data, dict):
                    if result.data.get("governing_dcr") is not None:
                        governing_dcr = float(result.data["governing_dcr"])
                    if "passed" in result.data:
                        passed = bool(result.data["passed"])

                err_msg = result.error.message if (not result.ok and result.error) else None

                yield ToolResultEvent(
                    tool_name=t_name,
                    call_id=t_id,
                    ok=result.ok,
                    data=result.data,
                    error_message=err_msg,
                    next_stage=result.next_suggested_stage,
                )

                if result.ok and isinstance(result.data, dict) and "change_list" in result.data:
                    yield EditProposalEvent(result.data["change_list"], result.data["change_list_lines"])

                if self.project is not None:
                    yield StateUpdateEvent(
                        project=self.project,
                        stage=self.state.stage.value,
                    )

                content = json.dumps(serialize_tool_result(result.to_dict()))
                signature = f"{t_name}:{json.dumps(t_args, sort_keys=True, default=str)}"

                if self._last_results.get(signature) == content:
                    self.repeated_calls += 1
                    content = json.dumps({
                        "repeated_call_notice": (
                            f"This {t_name} call repeats an earlier call with the same arguments "
                            "and returned the same result, so it changed nothing. Do not repeat it; "
                            "continue with the next workflow step or report the results."
                        ),
                        "result": json.loads(content),
                    })
                else:
                    self._last_results[signature] = content

                self.messages.append({
                    "role": "tool",
                    "tool_call_id": t_id,
                    "content": content,
                })

        if not concluded:
            self._flush_host_messages()
            self.messages.append({
                "role": "user",
                "content": (
                    "The tool-call budget for this task is exhausted. Do not call any more tools. "
                    "Report the requested results from the tool outputs above, and state what remains unfinished."
                ),
            })

            wrap_kwargs = {
                "messages": self.messages,
                "tools": None,
                "temperature": self.temperature,
            }
            if self.seed is not None:
                wrap_kwargs["seed"] = self.seed

            try:
                wrap_up = self.provider.generate(**wrap_kwargs)
                final_answer = wrap_up.content or ""
                self.messages.append({"role": "assistant", "content": final_answer})
                if final_answer:
                    yield TextChunkEvent(final_answer)
            except Exception as exc:
                yield ErrorEvent(f"LLM Provider error during the final report: {exc}")

        yield CompleteEvent(
            final_message=final_answer,
            total_turns=turn_count,
            governing_dcr=governing_dcr,
            passed=passed,
            project=self.project,
            turn_limit_reached=not concluded,
        )

        return final_answer

    # ── host side of edits (MODEL_EDITS_PLAN.md §4.1): called by the GUI button or the command-line prompt ──

    def confirm_edit(self, change_list_id: str, digest: str, host: str) -> Any:
        """A person confirmed change list ``change_list_id`` (with the ``digest`` the host showed) through ``host``
        ('gui' or 'cli'): apply it and tell the model the outcome. Returns the logged entry; raises
        :class:`struct_agent.edits.EditRefused` (or the program's error) when nothing was applied. Never a tool."""
        try:
            self.edit_session.confirm(change_list_id, digest, host)
            entry = self.edit_session.apply(change_list_id)
        except (RuntimeError, ValueError, OSError, COMError) as exc:  # EditRefused, CsiApiError: RuntimeErrors
            self._host_messages.append(
                f"The engineer confirmed change list {change_list_id}, but it was not applied: {exc}")
            raise
        self._host_messages.append("\n".join(entry_lines(entry)))
        return entry

    def reject_edit(self, change_list_id: str) -> Any:
        """A person rejected a pending change list: it is dropped, and the model is told. Never a tool."""
        change_list = self.edit_session.reject(change_list_id)
        self._host_messages.append(f"The engineer rejected change list {change_list_id}; nothing was changed.")
        return change_list

    def queue_host_note(self, text: str) -> None:
        """A note from the host for the model's next turn, e.g. what the host's window shows that no tool result of
        the conversation holds (``struct_gui`` assistant window: the findings of its Check buttons and the finding
        the engineer selected). It joins the confirm and reject outcomes and is given as one ``[host]`` message.
        Call it only while no turn runs. Never a tool."""
        if not text.strip():
            raise ValueError("A host note needs text.")
        self._host_messages.append(text)

    def _flush_host_messages(self) -> None:
        """Give the model the host's outcomes before its next turn: after the tool messages of the turn in which the
        host acted, because a message between a tool call and its result breaks the conversation's order."""
        for text in self._host_messages:
            self.messages.append({"role": "user", "content": f"[host] {text}"})
        self._host_messages = []

    def run(self, user_prompt: str) -> str:
        generator = self.run_stream(user_prompt)
        last_result = ""
        for event in generator:
            if isinstance(event, CompleteEvent):
                last_result = event.final_message
        return last_result
