"""
The MCP server of the struct_agent tools (``MCP_PLAN.md`` §2, milestone M1): a stdio server on the SDK's low-level
``Server``, one toolset per process (``--toolset``), and a required work folder (``--work-dir``).

The tools come from the agent's registry and from the server's own tools (``host_tools.py``): the tool list is the
toolset's members with their schemas from ``get_tool_schemas`` and ``HOST_TOOL_SCHEMAS``, and every call goes through
``AgentRunner.apply_tool_call`` on one worker thread, so a new registry tool needs no server code. Path arguments
follow the work-folder policy (``work_folder.py``), the open-model calls follow the binding to one SAP2000 or ETABS
instance (``binding.py``), and a result above the size limit goes to a file (``output.py``). The server sends short
instructions at initialization and offers one prompt per toolset (``MCP_PLAN.md`` §3.3, milestone M3). Long calls
report progress, a cancelled call leaves a host note (``long_calls.py``), and the SAP2000 or ETABS instances that the
server starts are closed at shutdown (``started.py``; milestone M4). stdout carries only the protocol; every other
output goes to stderr.

Start it with ``struct-agent-mcp --toolset design --work-dir <folder>`` or
``python -m struct_agent.mcp_server --toolset design --work-dir <folder>``. With ``--print-config`` it prints the
configuration with which a client starts it (``launch_config.py``) and exits.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Sequence, Tuple

from .. import __version__
from ..llm import AgentRunner, BaseLLMProvider, get_tool_schemas
from ..llm.prompts import (
    BINDING_RULE,
    NO_INVENTED_NUMBERS,
    NUMBERS_FROM_TOOLS,
    NO_INVENTED_STORIES,
    NO_SIZING_WHEN_GIVEN,
    READ_WITHOUT_CHANGE,
    SLAB_TYPE_RULE,
    build_assistant_prompt,
    build_system_prompt,
)
from .binding import Binding
from .host_tools import HOST_TOOL_SCHEMAS, HOST_TOOLS
from .launch_config import launch_config
from .started import StartedRecord, install_console_handler, kill_started, report_left_running
from .toolsets import READS, REPLACES_PROJECT, TOOL_CLASSES, TOOLSETS
from .work_folder import WorkFolder

try:  # the optional extra struct_agent[mcp] (MCP_PLAN.md §2.2); main() reports its absence
    import anyio
    import mcp_types as types
    from mcp.server.lowlevel import Server
    from mcp.shared.exceptions import MCPError
    from mcp.server.stdio import stdio_server

    from .long_calls import CallOutcome, CallQueue, HostNotes
    from .output import encode_tool_result, limit_output
    from .worker import ToolWorker
except ImportError as exc:  # pragma: no cover - only without the extra
    _MCP_IMPORT_ERROR: Optional[ImportError] = exc
else:
    _MCP_IMPORT_ERROR = None

logger = logging.getLogger(__name__)

SERVER_NAME = "struct-agent"
# Seconds that the shutdown waits for a running call to end after the started instances were killed (a solver cannot
# be interrupted); the worker thread is a daemon and ends with the process
SHUTDOWN_WAIT_S = 10.0

_HOW_TO_SET = (
    "Set both in the arguments of this server in the MCP client's configuration, for example\n"
    '  "args": ["--toolset", "design", "--work-dir", "C:\\\\Users\\\\<name>\\\\Documents\\\\structures"]\n'
    "  --toolset   assistant: reads and checks the model open in SAP2000 or ETABS;\n"
    "              design: modeling, analysis, design, and exchange on the server's own project.\n"
    "  --work-dir  an existing folder for the files the server reads and writes. There is no default folder.\n"
)


# The server's instructions, sent at initialization (MCP_PLAN.md §3.3, decided 10 December 2026): short, per toolset,
# built from the lines the agent's system prompt also uses (llm/prompts.py), never copies of them
INSTRUCTIONS: Dict[str, str] = {
    "design": "\n".join((
        "Modeling, analysis, design, and exchange on the server's own project.",
        f"- {NO_INVENTED_NUMBERS} {NUMBERS_FROM_TOOLS}",
        f"- {SLAB_TYPE_RULE}",
        f"- Floor plans (create_model_from_plan_draft): {NO_INVENTED_STORIES}",
        f"- {NO_SIZING_WHEN_GIVEN}",
        "The full workflow is the MCP prompt 'design'.",
    )),
    "assistant": "\n".join((
        "Reads and checks the model that the engineer has open in SAP2000 or ETABS.",
        f"- {NO_INVENTED_NUMBERS} {NUMBERS_FROM_TOOLS}",
        f"- {READ_WITHOUT_CHANGE}",
        f"- {BINDING_RULE}",
        "The full guidance is the MCP prompt 'assistant'.",
    )),
}

# One MCP prompt per toolset, named as the toolset: (description, text builder)
PROMPTS: Dict[str, Tuple[str, Callable[[], str]]] = {
    "design": ("The agent's system prompt: the workflow from model creation to design, drawings, and export.",
               build_system_prompt),
    "assistant": ("Guidance for reading, checking, and querying the model open in SAP2000 or ETABS.",
                  build_assistant_prompt),
}


class _NoLanguageModel(BaseLLMProvider):
    """The provider of the server's runner: the client's model plans the calls, so this one never generates."""

    def __init__(self) -> None:
        super().__init__(model="mcp-client")

    def generate(self, *args: Any, **kwargs: Any):
        raise RuntimeError("The MCP server runs tools only; the MCP client's model plans the calls.")

    def generate_stream(self, *args: Any, **kwargs: Any):
        raise RuntimeError("The MCP server runs tools only; the MCP client's model plans the calls.")


class ToolHost:
    """The server's state (``MCP_PLAN.md`` §2.5): one ``AgentRunner``, whose project persists between calls, limited
    to one toolset; the work folder with the files this process wrote; the binding to one SAP2000 or ETABS instance;
    the worker thread that runs every call, with its queue and the pending host notes (§2.7); and the record file of
    the instances this process started (§3.4)."""

    def __init__(self, toolset: str, work_dir: Path) -> None:
        if toolset not in TOOLSETS:
            raise ValueError(f"Unknown toolset {toolset!r}; choose one of {', '.join(sorted(TOOLSETS))}.")
        self.toolset = toolset
        self.work_folder = WorkFolder(work_dir)
        self.binding = Binding()
        self.runner = AgentRunner(provider=_NoLanguageModel())
        self.runner.add_host_tools(HOST_TOOLS)
        schemas = {**{t["function"]["name"]: t for t in get_tool_schemas()}, **HOST_TOOL_SCHEMAS}
        # apply_tool_call refuses every other tool with tool_not_available, also when a client calls it by name
        self.runner.tools = [schemas[name] for name in TOOLSETS[toolset]]
        self.worker = ToolWorker()
        self.notes = HostNotes()
        self.calls = CallQueue(self.worker, self.notes)
        self.started = StartedRecord(self.work_folder)

    def list_tools(self) -> List["types.Tool"]:
        """The toolset's tools: the registry's name, description, and parameters, with the hints of §3.2."""
        return [
            types.Tool(
                name=t["function"]["name"],
                description=t["function"]["description"],
                input_schema=t["function"]["parameters"],
                annotations=tool_annotations(t["function"]["name"]),
            )
            for t in self.runner.tools
        ]

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> "CallOutcome":
        """Run one call through the runner (on the worker thread) and return it with its MCP result. For a tool the
        toolset offers, the process ID is filled in or the call refused first (``binding.py``), then the paths are
        resolved or refused (``work_folder.py``); a tool it does not offer is left to the runner's
        ``tool_not_available``. The result carries the pending host notes (``long_calls.py``)."""
        arguments, refusal = dict(arguments), None
        if name in TOOLSETS[self.toolset]:
            arguments, refusal = self.binding.prepare(name, arguments)
            if refusal is None:
                arguments, refusal = self.work_folder.prepare(name, arguments)
        result = refusal if refusal is not None else self.runner.apply_tool_call(name, arguments)
        self.work_folder.record(name, arguments, result)
        self.binding.record(name, arguments, result)
        notes = self.notes.take()
        data, text = limit_output(name, *encode_tool_result(result, notes), self.work_folder)
        reply = types.CallToolResult(
            content=[types.TextContent(type="text", text=text)],
            structured_content=data,
            is_error=not result.ok,
        )
        return CallOutcome(result=result, reply=reply, notes=notes, binding=self.binding.bound)

    def close(self) -> None:
        """End the worker thread (waiting at most :data:`SHUTDOWN_WAIT_S` for a running call) and stop recording."""
        if not self.worker.shutdown(SHUTDOWN_WAIT_S):
            logger.warning("A tool call was still running %.0f s after shutdown began; the server exits without it.",
                           SHUTDOWN_WAIT_S)
        self.started.close()


def tool_annotations(name: str) -> "types.ToolAnnotations":
    """MCP hints of a tool (``MCP_PLAN.md`` §3.2, Q8): read-only for class R only; destructive for the tools that
    replace the server's project; never open-world."""
    return types.ToolAnnotations(
        read_only_hint=TOOL_CLASSES[name] == READS,
        destructive_hint=name in REPLACES_PROJECT,
        open_world_hint=False,
    )


def build_server(host: ToolHost) -> "Server":
    """The low-level MCP server over ``host``. The SDK does not check arguments against the schema;
    ``apply_tool_call`` does (§2.2)."""

    async def on_list_tools(ctx: Any, params: Any) -> "types.ListToolsResult":
        return types.ListToolsResult(tools=host.list_tools())

    async def on_call_tool(ctx: Any, params: "types.CallToolRequestParams") -> "types.CallToolResult":
        outcome = await host.calls.run(params.name, host.call_tool, (params.name, params.arguments or {}),
                                       ctx.session.report_progress)
        return outcome.reply

    async def on_list_prompts(ctx: Any, params: Any) -> "types.ListPromptsResult":
        description, _ = PROMPTS[host.toolset]
        return types.ListPromptsResult(prompts=[types.Prompt(name=host.toolset, description=description)])

    async def on_get_prompt(ctx: Any, params: "types.GetPromptRequestParams") -> "types.GetPromptResult":
        return toolset_prompt(host.toolset, params.name, params.arguments)

    return Server(
        SERVER_NAME,
        version=__version__,
        title=f"Structural engineering tools ({host.toolset})",
        instructions=INSTRUCTIONS[host.toolset],
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        on_list_prompts=on_list_prompts,
        on_get_prompt=on_get_prompt,
    )


def toolset_prompt(toolset: str, name: str, arguments: Optional[Dict[str, str]]) -> "types.GetPromptResult":
    """The prompt of the server's toolset as one user message. Another name, or any argument (the prompt takes
    none), is a protocol error with code ``INVALID_PARAMS``."""
    if name != toolset:
        raise MCPError(types.INVALID_PARAMS, f"Unknown prompt {name!r}: this {toolset} server offers the prompt "
                                             f"{toolset!r} only.")
    if arguments:
        raise MCPError(types.INVALID_PARAMS, f"The prompt {name!r} takes no arguments; got {sorted(arguments)}.")
    description, build = PROMPTS[toolset]
    return types.GetPromptResult(description=description, messages=[
        types.PromptMessage(role="user", content=types.TextContent(type="text", text=build()))])


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    """The command line. ``--toolset`` and ``--work-dir`` are required, also with ``--print-config``, and the work
    folder must exist (Q7); otherwise the program exits with status 2 and a message on stderr that says how to set
    them."""
    parser = argparse.ArgumentParser(
        prog="struct-agent-mcp",
        description="MCP server of the struct_agent tools (stdio).",
        epilog=_HOW_TO_SET,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--toolset", choices=sorted(TOOLSETS), help="the one toolset this server offers")
    parser.add_argument("--work-dir", help="the existing folder for the files the server reads and writes")
    parser.add_argument("--print-config", action="store_true",
                        help="print the command, arguments, and environment with which an MCP client starts this "
                             "server (JSON), and exit")
    args = parser.parse_args(argv)
    missing = [flag for flag, value in (("--toolset", args.toolset), ("--work-dir", args.work_dir)) if not value]
    if missing:
        parser.exit(2, f"struct-agent-mcp: the server did not start: {' and '.join(missing)} "
                       f"{'is' if len(missing) == 1 else 'are'} required.\n{_HOW_TO_SET}")
    work_dir = Path(args.work_dir).expanduser().resolve()
    if not work_dir.is_dir():
        parser.exit(2, f"struct-agent-mcp: the server did not start: --work-dir {args.work_dir!r} is not an "
                       f"existing folder. Create the folder, or name an existing one.\n{_HOW_TO_SET}")
    args.work_dir = work_dir
    return args


def divert_stdout() -> BinaryIO:
    """Keep a duplicate of file descriptor 1 for the protocol and point descriptor 1 and ``sys.stdout`` to stderr
    (``MCP_PLAN.md`` §2.4), so that a ``print`` in a core package, or native output, never reaches the stdio
    stream. Returns the protocol's stream."""
    sys.stdout.flush()
    wire = os.dup(1)
    os.dup2(2, 1)
    if sys.platform == "win32":  # also the Win32 standard handle, which os.dup2 leaves unchanged
        from mcp.os.win32.utilities import rebind_std_handle_to_fd

        rebind_std_handle_to_fd(1)
    sys.stdout = sys.stderr
    return os.fdopen(wire, "wb")


async def serve_stdio(server: "Server", wire: BinaryIO) -> None:
    """Serve one client over stdin and the protocol stream until the client closes stdin."""
    stdout = anyio.wrap_file(io.TextIOWrapper(wire, encoding="utf-8", newline="\n", write_through=True))
    async with stdio_server(stdout=stdout) as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.print_config:
        print(json.dumps(launch_config(args.toolset, args.work_dir), indent=2))
        return 0
    if _MCP_IMPORT_ERROR is not None:
        print(f"struct-agent-mcp needs the optional mcp package ({_MCP_IMPORT_ERROR}). Install it with\n"
              '  pip install "struct_agent[mcp]"', file=sys.stderr)
        return 1
    wire = divert_stdout()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = ToolHost(args.toolset, args.work_dir)
    report_left_running(host.work_folder)
    console_handler = install_console_handler()  # noqa: F841  registered with Windows: kept until main returns
    try:
        anyio.run(serve_stdio, build_server(host), wire)
    finally:
        shut_down(host)
    return 0


def shut_down(host: ToolHost) -> None:
    """The stdio stream closed (or Ctrl+C reached Python): kill the instances this server started, without COM
    (``started.py``), end the worker thread, and kill again any instance that a start still running at the first
    kill recorded since."""
    kill_started()
    host.close()
    kill_started()
