"""
The MCP server's binding to one SAP2000 or ETABS instance (``MCP_PLAN.md`` §2.5, details decided 10 December 2026).
Without a process ID, ``import_open_model`` attaches to whichever instance COM calls active, which may not hold the
engineer's chosen model. Before the runner's call, as ``work_folder.py`` does for paths:

- ``import_open_model`` and ``import_open_results`` without ``process_id``: the instances of the named program are
  counted by process ID (``program_pids``, which attaches to nothing). Exactly one: its ID is filled in. None, or
  several: the call is refused; several are listed as structured data, each counted process read with
  ``read_instance`` (the other program's instances are not attached to). A call that names ``process_id`` passes
  unchanged.
- After a successful read, the binding is the program key and the process ID that the server passed to the read
  (the call's own arguments, never a message; rule 13), replaced by the next successful read.
- ``select_objects`` without ``process_id`` gets the bound ID. Without a binding, or with another ID, it is refused
  until that model is read with ``import_open_model``.

Every refusal is a failed result with its own ``error_type`` and a message that says what to do. The binding lives
only in this server process and is not saved. The instances are counted and listed through the module
``struct_link.backends.csi.instances``: the list holds exactly the counted process IDs. No ``mcp``
package is needed.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, Optional, Tuple

import struct_link.backends.csi.instances as csi_instances

from ..llm.schemas import normalize_tool_arguments
from ..tools.base import AgentError, ToolResult
from ..tools.model_check import attach_args

READS = ("import_open_model", "import_open_results")  # the reads that set the binding
BOUND = ("select_objects",)                            # the calls that act on the bound process

# error_type of each refusal
NO_INSTANCE = "no_program_instance"              # no instance of the named program runs
SEVERAL_INSTANCES = "several_program_instances"  # several run, and the call names no process_id
NO_MODEL_READ = "no_model_read"                  # select_objects before any successful read
PROCESS_NOT_READ = "process_not_read"            # select_objects names a process whose model was not read


class Binding:
    """The program key and process ID of the last successful ``import_open_model`` or ``import_open_results``."""

    def __init__(self) -> None:
        self.bound: Optional[Tuple[str, int]] = None

    def prepare(self, tool: str, arguments: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[ToolResult]]:
        """The arguments with ``process_id`` filled in where the binding sets it, or a refusal (a failed result).
        Arguments the runner would refuse (a malformed ``program`` or ``process_id``) pass unchanged, so that the
        runner and the tool give their own refusal."""
        if tool not in READS and tool not in BOUND:
            return dict(arguments), None
        # As the runner decodes them: "null" or "" for process_id means omitted, "1234" is 1234
        normalized, problem = normalize_tool_arguments(tool, arguments)
        if problem:
            return dict(arguments), None
        process_id = normalized.get("process_id")  # absent means omitted, as in the tool's signature
        if tool in READS:
            return self._read(tool, normalized, process_id)
        return self._bound(tool, normalized, process_id)

    def record(self, tool: str, arguments: Dict[str, Any], result: ToolResult) -> None:
        """After a call: a successful read binds the server to the program and process the server passed to it.
        ``arguments`` are the prepared ones, whose ``program`` is the program key and ``process_id`` is set."""
        if tool in READS and result.ok:
            self.bound = (arguments["program"], arguments["process_id"])

    def _read(self, tool: str, arguments: Dict[str, Any],
              process_id: Any) -> Tuple[Dict[str, Any], Optional[ToolResult]]:
        args = attach_args(tool, arguments.get("program"), process_id)  # a missing program is the tool's refusal
        if isinstance(args, ToolResult):
            return arguments, None  # the tool refuses the same arguments with its own message
        key, session, _ = args
        prepared = {**arguments, "program": key}
        if process_id is not None:
            return prepared, None
        running = sorted(csi_instances.program_pids(session.IMAGE_NAME))
        if len(running) == 1:
            return {**prepared, "process_id": running[0]}, None
        if not running:
            return prepared, ToolResult.failure(tool, AgentError(
                error_type=NO_INSTANCE,
                message=(f"No {session.PROGRAM} instance is running, so there is no open model to read. Ask the "
                         f"engineer to open the model in {session.PROGRAM}, then call {tool} again.")))
        found = [asdict(csi_instances.read_instance(key, pid)) for pid in running]  # exactly the counted ones
        return prepared, ToolResult.failure(tool, AgentError(
            error_type=SEVERAL_INSTANCES,
            message=(f"{len(running)} {session.PROGRAM} instances are running (process IDs "
                     f"{', '.join(str(pid) for pid in running)}); the server does not choose one. They are listed in "
                     f"data.instances with each one's model file. Ask the engineer which model to read, then call "
                     f"{tool} again with program='{key}' and that instance's process_id.")),
            data={"program": key, "instances": found})

    def _bound(self, tool: str, arguments: Dict[str, Any],
               process_id: Any) -> Tuple[Dict[str, Any], Optional[ToolResult]]:
        if self.bound is None:
            return arguments, ToolResult.failure(tool, AgentError(
                error_type=NO_MODEL_READ,
                message=(f"No model has been read in this server session, so {tool} has no program to act on. Read "
                         f"the model first with import_open_model (program and, when several instances run, "
                         f"process_id; list_programs lists them), then call {tool} again.")))
        key, bound_pid = self.bound
        if process_id is None:
            return {**arguments, "process_id": bound_pid}, None
        if process_id != bound_pid:
            return arguments, ToolResult.failure(tool, AgentError(
                error_type=PROCESS_NOT_READ,
                message=(f"process_id={process_id!r} is not the instance whose model this server read ({key}, "
                         f"process ID {bound_pid}). Read that model first with import_open_model(program=..., "
                         f"process_id={process_id!r}), then call {tool} again, or omit process_id to act on process "
                         f"{bound_pid}.")))
        return arguments, None
