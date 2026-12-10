"""
Serialization of a tool result for an MCP client (``MCP_PLAN.md`` §2.3). The result is serialized as the agent's
runner serializes it for its language model (``serialize_tool_result``), then encoded as strict JSON: a non-finite
number, which ``json.dumps`` would write as the invalid tokens ``NaN`` or ``Infinity``, becomes the string ``"NaN"``,
``"Infinity"``, or ``"-Infinity"``. The size limit of §2.6 is milestone M2.
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, Tuple

from ..llm.runner import serialize_tool_result
from ..tools.base import ToolResult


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


def encode_tool_result(result: ToolResult) -> Tuple[Dict[str, Any], str]:
    """The result as a JSON object (the MCP ``structuredContent``) and as its strict JSON text (the text content)."""
    data = json_safe(serialize_tool_result(result.to_dict()))
    return data, json.dumps(data, allow_nan=False)
