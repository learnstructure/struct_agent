"""
The MCP server's work folder and its policy for file paths (``MCP_PLAN.md`` §2.5, details decided 10 December 2026).
The client's model can invent a path, and the engineer's ``.s2k``, ``.e2k``, and drawings must not be overwritten:

- the path arguments are a closed mapping, tool by tool (:data:`WRITTEN_PATHS`, :data:`READ_PATHS`, and
  :data:`RECORD_PATHS` for a ``ground_motion`` that names a record file by the tools' own rule,
  ``tools.dynamics.is_record_file``);
- a relative path resolves against the work folder, and the tool gets the resolved absolute path;
- a read path may lie outside the work folder;
- a written path is resolved (``..``, symbolic links, and junctions) and refused outside the work folder, and refused
  when the file exists and this process did not write it. The set of written files lives only in this process, so
  a new server never overwrites the files of an earlier one.

No ``mcp`` package is needed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Set, Tuple

from ..tools.base import AgentError, ToolResult
from ..tools.dynamics import is_record_file

# Paths a tool writes (tool -> parameter); every tool of class F (toolsets.WRITES_FILE) has one
WRITTEN_PATHS: Dict[str, str] = {
    "export_to_sap2000": "output_path",
    "export_to_etabs": "output_path",
    "generate_drawings": "output_path",
    "export_model_check_report": "path",
    "save_project": "path",
}
# Paths a tool reads (tool -> parameter)
READ_PATHS: Dict[str, str] = {
    "import_from_sap2000": "s2k_path",
    "import_from_etabs": "e2k_path",
    "open_project": "path",
}
# Read paths only when the argument names a record file (tools.dynamics.is_record_file); a built-in event name or an
# array passes unchanged
RECORD_PATHS: Dict[str, str] = {
    "run_time_history": "ground_motion",
    "run_response_spectrum": "ground_motion",
}

PATH_NOT_ALLOWED = "path_not_allowed"  # error_type of a refused path


class PathNotAllowed(ValueError):
    """A written path outside the work folder, or onto a file this process did not write."""


class WorkFolder:
    """The work folder (``--work-dir``) and the files this server process wrote in it."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder).resolve()
        self._written: Set[str] = set()

    def prepare(self, tool: str, arguments: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[ToolResult]]:
        """The arguments with every mapped path resolved to an absolute path, or a refusal (a failed result)."""
        prepared = dict(arguments)
        for parameter, written in _mapped_paths(tool, arguments):
            value = arguments[parameter]
            if not isinstance(value, str):
                return prepared, ToolResult.failure(tool, AgentError(
                    error_type="invalid_arguments",
                    message=f"Argument {parameter!r} of {tool} must be a file path (a string); got {value!r}."))
            try:
                prepared[parameter] = str(self.writable(tool, parameter, value) if written else self.resolve(value))
            except PathNotAllowed as exc:
                return prepared, ToolResult.failure(tool, AgentError(error_type=PATH_NOT_ALLOWED, message=str(exc)))
        return prepared, None

    def record(self, tool: str, arguments: Dict[str, Any], result: ToolResult) -> None:
        """After a call: the file a successful writing tool wrote joins the files this process wrote. ``arguments``
        are the prepared ones, so the path is the resolved one the tool received."""
        if result.ok and tool in WRITTEN_PATHS and WRITTEN_PATHS[tool] in arguments:
            self.record_file(Path(arguments[WRITTEN_PATHS[tool]]))

    def record_file(self, path: Path) -> None:
        self._written.add(_key(path))

    def resolve(self, value: str) -> Path:
        """``value`` as an absolute path with links resolved; a relative one is taken from the work folder."""
        path = Path(value)
        return (path if path.is_absolute() else self.folder / path).resolve()

    def writable(self, tool: str, parameter: str, value: str) -> Path:
        """The resolved path of a file to write, or :class:`PathNotAllowed` when it lies outside the work folder or
        names a file this process did not write."""
        path = self.resolve(value)
        if not self.contains(path):
            raise PathNotAllowed(
                f"{tool} writes only inside the work folder {self.folder}, and {parameter}={value!r} resolves to "
                f"{path}, outside it. Choose a new file name inside the work folder (a relative name such as "
                f"'model.s2k' is taken from the work folder).")
        if os.path.lexists(path) and _key(path) not in self._written:
            raise PathNotAllowed(
                f"{path} ({parameter} of {tool}) already exists, and this server did not write it. The server never "
                f"overwrites a file it did not write, such as the engineer's models and drawings. Choose a new file "
                f"name inside the work folder {self.folder}.")
        return path

    def contains(self, path: Path) -> bool:
        """Whether the resolved ``path`` lies inside the work folder (not the folder itself)."""
        folder, target = _key(self.folder), _key(path)
        try:
            return target != folder and os.path.commonpath([folder, target]) == folder
        except ValueError:  # paths on different drives
            return False


def _mapped_paths(tool: str, arguments: Dict[str, Any]) -> Iterator[Tuple[str, bool]]:
    """The path parameters of ``tool`` present in ``arguments``, each with whether the tool writes it."""
    if tool in WRITTEN_PATHS and WRITTEN_PATHS[tool] in arguments:
        yield WRITTEN_PATHS[tool], True
    if tool in READ_PATHS and READ_PATHS[tool] in arguments:
        yield READ_PATHS[tool], False
    if tool in RECORD_PATHS and is_record_file(arguments.get(RECORD_PATHS[tool])):
        yield RECORD_PATHS[tool], False


def _key(path: Path) -> str:
    """A path as compared: case-folded and with Windows separators on Windows (``os.path.normcase``)."""
    return os.path.normcase(str(path))
