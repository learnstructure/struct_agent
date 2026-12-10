"""
The MCP server of the struct_agent tools (``MCP_PLAN.md`` §2, milestone M1): a stdio server on the SDK's low-level
``Server``, one toolset per process (``--toolset``), and a required work folder (``--work-dir``).

The tools come from the agent's registry and from the server's own tools (``host_tools.py``): the tool list is the
toolset's members with their schemas from ``get_tool_schemas`` and ``HOST_TOOL_SCHEMAS``, and every call goes through
``AgentRunner.apply_tool_call`` on one worker thread, so a new registry tool needs no server code. Path arguments
follow the work-folder policy (``work_folder.py``), and a result above the size limit goes to a file (``output.py``).
stdout carries only the protocol; every other output goes to stderr.

Start it with ``struct-agent-mcp --toolset design --work-dir <folder>`` or
``python -m struct_agent.mcp_server --toolset design --work-dir <folder>``.
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import sys
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional, Sequence

from .. import __version__
from ..llm import AgentRunner, BaseLLMProvider, get_tool_schemas
from .host_tools import HOST_TOOL_SCHEMAS, HOST_TOOLS
from .toolsets import READS, REPLACES_PROJECT, TOOL_CLASSES, TOOLSETS
from .work_folder import WorkFolder

try:  # the optional extra struct_agent[mcp] (MCP_PLAN.md §2.2); main() reports its absence
    import anyio
    import mcp_types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    from .output import encode_tool_result, limit_output
    from .worker import ToolWorker
except ImportError as exc:  # pragma: no cover - only without the extra
    _MCP_IMPORT_ERROR: Optional[ImportError] = exc
else:
    _MCP_IMPORT_ERROR = None

logger = logging.getLogger(__name__)

SERVER_NAME = "struct-agent"

_HOW_TO_SET = (
    "Set both in the arguments of this server in the MCP client's configuration, for example\n"
    '  "args": ["--toolset", "design", "--work-dir", "C:\\\\Users\\\\<name>\\\\Documents\\\\structures"]\n'
    "  --toolset   assistant: reads and checks the model open in SAP2000 or ETABS;\n"
    "              design: modeling, analysis, design, and exchange on the server's own project.\n"
    "  --work-dir  an existing folder for the files the server reads and writes. There is no default folder.\n"
)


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
    to one toolset; the work folder with the files this process wrote; and the worker thread that runs every call."""

    def __init__(self, toolset: str, work_dir: Path) -> None:
        if toolset not in TOOLSETS:
            raise ValueError(f"Unknown toolset {toolset!r}; choose one of {', '.join(sorted(TOOLSETS))}.")
        self.toolset = toolset
        self.work_folder = WorkFolder(work_dir)
        self.runner = AgentRunner(provider=_NoLanguageModel())
        self.runner.add_host_tools(HOST_TOOLS)
        schemas = {**{t["function"]["name"]: t for t in get_tool_schemas()}, **HOST_TOOL_SCHEMAS}
        # apply_tool_call refuses every other tool with tool_not_available, also when a client calls it by name
        self.runner.tools = [schemas[name] for name in TOOLSETS[toolset]]
        self.worker = ToolWorker()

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

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> "types.CallToolResult":
        """Run one call through the runner (on the worker thread) and return it as an MCP result. The paths of a tool
        the toolset offers are resolved or refused first (``work_folder.py``); a tool it does not offer is left to the
        runner's ``tool_not_available``."""
        arguments, refusal = (self.work_folder.prepare(name, arguments) if name in TOOLSETS[self.toolset]
                              else (dict(arguments), None))
        result = refusal if refusal is not None else self.runner.apply_tool_call(name, arguments)
        self.work_folder.record(name, arguments, result)
        data, text = limit_output(name, *encode_tool_result(result), self.work_folder)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)],
            structured_content=data,
            is_error=not result.ok,
        )

    def close(self) -> None:
        self.worker.shutdown()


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
        return await host.worker.run(host.call_tool, params.name, params.arguments or {})

    return Server(
        SERVER_NAME,
        version=__version__,
        title=f"Structural engineering tools ({host.toolset})",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    """The command line. ``--toolset`` and ``--work-dir`` are required, and the work folder must exist (Q7);
    otherwise the program exits with status 2 and a message on stderr that says how to set them."""
    parser = argparse.ArgumentParser(
        prog="struct-agent-mcp",
        description="MCP server of the struct_agent tools (stdio).",
        epilog=_HOW_TO_SET,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--toolset", choices=sorted(TOOLSETS), help="the one toolset this server offers")
    parser.add_argument("--work-dir", help="the existing folder for the files the server reads and writes")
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
    if _MCP_IMPORT_ERROR is not None:
        print(f"struct-agent-mcp needs the optional mcp package ({_MCP_IMPORT_ERROR}). Install it with\n"
              '  pip install "struct_agent[mcp]"', file=sys.stderr)
        return 1
    wire = divert_stdout()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = ToolHost(args.toolset, args.work_dir)
    try:
        anyio.run(serve_stdio, build_server(host), wire)
    finally:
        host.close()
    return 0
