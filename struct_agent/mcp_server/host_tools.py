"""
Tools of the MCP server that are not in the agent's registry (``MCP_PLAN.md`` §2.5, Q5): ``save_project`` and
``open_project``, because the server's project lives in memory and is lost when the client stops the server. They are
built on ``tools/model.py`` ``save_project`` and ``load_project``. The server registers them on its runner
(``AgentRunner.add_host_tools``), so each call goes through ``apply_tool_call`` like a registry call. The agent's tool
list does not change. Their paths follow the work-folder policy (``work_folder.py``): ``save_project`` writes,
``open_project`` reads. ``list_programs`` (milestone M3) lists the running SAP2000 and ETABS instances, so that the
engineer and the client's model see them before a read (``binding.py``). Data and functions only: no ``mcp`` package
is needed.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable, Dict

import struct_link.backends.csi.instances as csi_instances

from ..tools.base import AgentError, ToolResult
from ..tools.model import load_project, save_project as save_project_file


def save_project(project: Any, path: str) -> ToolResult:
    """Save the server's project as a JSON file (``tools/model.py`` ``save_project``)."""
    if project is None:
        return ToolResult.failure(
            "save_project",
            AgentError(error_type="missing_input",
                       message="There is no project to save: create, import, or open one first."),
        )
    return save_project_file(project, path)


def open_project(path: str) -> ToolResult:
    """Open a project saved by ``save_project`` (``tools/model.py`` ``load_project``); it replaces the server's
    project."""
    result = load_project(path)
    result.tool = "open_project"
    return result


def list_programs() -> ToolResult:
    """The running SAP2000 and ETABS instances (``struct_link`` ``list_instances``): each is attached to, read, and
    released, and one that cannot be read is listed with its problem. Nothing is changed."""
    return ToolResult.success("list_programs", data={
        "instances": [asdict(instance) for instance in csi_instances.list_instances()]})


HOST_TOOLS: Dict[str, Callable[..., ToolResult]] = {
    "save_project": save_project,
    "open_project": open_project,
    "list_programs": list_programs,
}


def _schema(name: str, description: str, path: str) -> Dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": path}},
                "required": ["path"],
            },
        },
    }


# The schemas in the registry's format (get_tool_schemas), so that the server lists them as it lists registry tools
HOST_TOOL_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "save_project": _schema(
        "save_project",
        "Save the server's current project (model, loads, and stored results) as a JSON file, so that "
        "open_project can restore it after the server restarts. The file must lie inside the server's work "
        "folder; a relative path is taken from the work folder. The server never overwrites a file it did not "
        "write in this session: choose a new file name.",
        "JSON file to write, e.g. 'office_frame.json' (relative to the work folder)",
    ),
    "open_project": _schema(
        "open_project",
        "Open a project saved with save_project. It replaces the server's current project. A relative path is "
        "taken from the work folder.",
        "JSON file of a saved project, e.g. 'office_frame.json' (relative to the work folder)",
    ),
    "list_programs": {
        "type": "function",
        "function": {
            "name": "list_programs",
            "description": (
                "List the running SAP2000 and ETABS instances: for each, the program, its key for import_open_model "
                "('sap2000' or 'etabs'), the version, the process ID, the model file (null when the model was never "
                "saved), and the problem when the instance could not be read (for example, a dialog is open). Each "
                "instance is read without any change. Call it before import_open_model or import_open_results, and "
                "pass the chosen instance's process_id when several instances of the program run."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
}
