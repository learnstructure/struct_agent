"""
The configuration that ``struct-agent-mcp --print-config`` prints (``MCP_PLAN.md`` §2.1, milestone M5a): the
command, arguments, and environment with which an MCP client starts this server.

- The command is the absolute path of the running interpreter (``sys.executable``): the ``python.exe`` of the
  release folder, or of a developer's environment. A client starts it directly, as ``python.exe -m``, which runs on
  computers that refuse new unsigned executables (``MCP_PLAN.md`` §1.3).
- The arguments are ``-m struct_agent.mcp_server --toolset <name> --work-dir <folder>``.
- A conda environment (``conda-meta`` in ``sys.prefix``) needs its library folders on ``PATH``, without which its
  ``python.exe`` crashes on import; the client does not activate the environment, so the configuration gives
  ``PATH``. Any other interpreter, the release's embedded one included, needs no environment variable.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict

# The folders of a conda environment on Windows that activation puts on PATH, in its order ("" is the prefix)
CONDA_PATH_FOLDERS = ("", "Library/mingw-w64/bin", "Library/usr/bin", "Library/bin", "Scripts")


def is_conda_environment(prefix: Path) -> bool:
    """Whether ``prefix`` is the folder of a conda environment."""
    return (prefix / "conda-meta").is_dir()


def conda_environment(prefix: Path) -> Dict[str, str]:
    """The environment variables a client must set to start the ``python.exe`` of the conda environment
    ``prefix``: ``PATH`` with the environment's folders."""
    return {"PATH": os.pathsep.join(str(prefix / folder) if folder else str(prefix) for folder in CONDA_PATH_FOLDERS)}


def launch_config(toolset: str, work_dir: Path) -> Dict[str, Any]:
    """The client configuration of a server with ``toolset`` and the (resolved) ``work_dir``: ``command``,
    ``args``, and ``env`` (empty outside conda)."""
    prefix = Path(sys.prefix)
    return {
        "command": str(Path(sys.executable).absolute()),
        "args": ["-m", "struct_agent.mcp_server", "--toolset", toolset, "--work-dir", str(work_dir)],
        "env": conda_environment(prefix) if is_conda_environment(prefix) else {},
    }
