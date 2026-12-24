"""
Serialization of a tool result for an MCP client (``MCP_PLAN.md`` §2.3 and §2.6). The result is serialized as the
agent's runner serializes it for its language model (``serialize_tool_result``), then encoded as strict JSON: a
non-finite number, which ``json.dumps`` would write as the invalid tokens ``NaN`` or ``Infinity``, becomes the string
``"NaN"``, ``"Infinity"``, or ``"-Infinity"``.

A client may cut or refuse a long result, and the server never truncates silently: above :data:`OUTPUT_LIMIT`
characters of JSON text, :func:`limit_output` writes the full JSON to ``<work-dir>/mcp_results/`` and returns a
summary with the file's path (§2.6, details decided 10 December 2026).
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..llm.runner import serialize_tool_result
from ..tools.base import ToolResult
from .work_folder import PathNotAllowed, WorkFolder

# Characters of the JSON text the server sends, about 10 000 tokens (MCP_PLAN.md §2.6, Q6)
OUTPUT_LIMIT = 40_000
# Folder of the full results above the limit, inside the work folder
RESULTS_FOLDER = "mcp_results"
# Keys of a result's data kept whole above the limit, because the engineer must see them (P14, rule 13: a closed set
# of key names, never text matching)
KEPT_KEYS: Tuple[str, ...] = (
    "defaults_applied", "not_checked", "not_read", "messages", "warnings", "notes", "governing_remedy",
    "section_columns", "section_results",
)
# The arguments that narrow a tool's result (tool -> parameters), named in the summary
FILTER_ARGUMENTS: Dict[str, Tuple[str, ...]] = {
    "inspect_analysis_results": ("element_ids", "stories", "member_types", "max_items"),
    "inspect_design_results": ("element_ids", "stories", "member_types", "max_items"),
    "inspect_detailing_results": ("element_ids", "stories", "member_types", "max_items"),
}


def json_safe(value: Any) -> Any:
    """``value`` with every non-finite float replaced by its name as a string."""
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            return "NaN"
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    return value


def encode_tool_result(result: ToolResult, host_notes: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], str]:
    """The result as a JSON object (the MCP ``structuredContent``) and as its strict JSON text (the text content).
    Pending host notes (``long_calls.py``), if any, join it as the top-level ``host_notes``."""
    data = json_safe(serialize_tool_result(result.to_dict()))
    if host_notes:
        data["host_notes"] = json_safe(host_notes)
    return data, _dumps(data)


def limit_output(tool: str, data: Dict[str, Any], text: str, work_folder: WorkFolder) -> Tuple[Dict[str, Any], str]:
    """The encoded result (``encode_tool_result``) unchanged when its text has at most :data:`OUTPUT_LIMIT`
    characters. Above it: the full JSON goes to a new file in the work folder, recorded as written by the server, and
    the reply is :func:`summarize`, or :func:`counts_only` when even the summary is above the limit."""
    if len(text) <= OUTPUT_LIMIT:
        return data, text
    try:
        path = write_full_result(tool, text, work_folder)
    except (OSError, PathNotAllowed) as exc:
        summary = {**counts_only(tool, data, len(text), None),
                   "error": {"error_type": "result_not_saved",
                             "message": f"The result of {tool} has {len(text)} characters, above the limit of "
                                        f"{OUTPUT_LIMIT}, and the server could not write it to the work folder: "
                                        f"{exc}. Narrow the call with its filter arguments.",
                             "possible_causes": []}}
        return summary, _dumps(summary)
    summary = summarize(tool, data, len(text), path)
    summary_text = _dumps(summary)
    if len(summary_text) > OUTPUT_LIMIT:
        summary = counts_only(tool, data, len(text), path)
        summary_text = _dumps(summary)
    return summary, summary_text


def write_full_result(tool: str, text: str, work_folder: WorkFolder) -> Path:
    """Write ``text`` to ``<work-dir>/mcp_results/<tool>_<YYYYMMDD-HHMMSS-ffffff>.json``, always a new file (a name
    taken is never overwritten: the time steps by one microsecond), and record it as written by the server."""
    folder = work_folder.resolve(RESULTS_FOLDER)
    if not work_folder.contains(folder):  # e.g. a junction to another folder
        raise PathNotAllowed(f"{folder} lies outside the work folder {work_folder.folder}.")
    folder.mkdir(exist_ok=True)
    stamp = datetime.now()
    while True:
        path = folder / f"{tool}_{stamp:%Y%m%d-%H%M%S-%f}.json"
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            stamp += timedelta(microseconds=1)
            continue
        work_folder.record_file(path)
        return path


def summarize(tool: str, data: Dict[str, Any], size: int, path: Path) -> Dict[str, Any]:
    """The reply above the limit: the result's top-level fields other than ``data``, whole; the scalars of ``data``
    and its :data:`KEPT_KEYS`, whole; every other entry of ``data`` by its key, item count, and characters
    (``omitted``); and the tool's :data:`FILTER_ARGUMENTS`."""
    payload = data["data"]
    summary = {key: value for key, value in data.items() if key != "data"}
    summary.update(output_too_large=True, size=size, limit=OUTPUT_LIMIT, path=str(path))
    summary["data"] = {key: value for key, value in payload.items() if _kept(key, value)}
    summary["omitted"] = [_counts(key, value) for key, value in payload.items() if not _kept(key, value)]
    if tool in FILTER_ARGUMENTS:
        summary["filter_arguments"] = list(FILTER_ARGUMENTS[tool])
    return summary


def counts_only(tool: str, data: Dict[str, Any], size: int, path: Optional[Path]) -> Dict[str, Any]:
    """The reply when even :func:`summarize` is above the limit: the path, the counts of every entry of ``data``,
    the filter arguments, the error, if any, and the host notes, if any."""
    summary: Dict[str, Any] = {"output_too_large": True, "size": size, "limit": OUTPUT_LIMIT,
                               "path": None if path is None else str(path),
                               "omitted": [_counts(key, value) for key, value in data["data"].items()]}
    if tool in FILTER_ARGUMENTS:
        summary["filter_arguments"] = list(FILTER_ARGUMENTS[tool])
    if data["error"] is not None:
        summary["error"] = data["error"]
    if "host_notes" in data:
        summary["host_notes"] = data["host_notes"]
    return summary


def _kept(key: str, value: Any) -> bool:
    return key in KEPT_KEYS or not isinstance(value, (dict, list))


def _counts(key: str, value: Any) -> Dict[str, Any]:
    counts: Dict[str, Any] = {"key": key, "characters": len(_dumps(value))}
    if isinstance(value, (dict, list)):
        counts["items"] = len(value)
    return counts


def _dumps(value: Any) -> str:
    return json.dumps(value, allow_nan=False)
