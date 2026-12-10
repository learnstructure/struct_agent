"""
Filters of the result inspectors (``inspect_analysis_results``, ``inspect_design_results``,
``inspect_detailing_results``; MCP_PLAN.md §2.6, milestone M2a).

A result lists at most ``max_items`` members, the governing ones first, chosen by member IDs, stories, and member
types. Its ``filter`` record states what was applied, how many members matched, how many were left out (by member
type, and how many of those fail where the result has a pass/fail), and how to ask for the rest. Nothing is left out
without saying so.

Stories follow ``describe_model``'s rule (``model_check._query_helpers.STORY_ASSIGNMENT_RULE``): a frame member
belongs to the story of its higher end, so a column belongs to the story level at its top and a beam to the level it
frames. A footing (a design or detailing result that is not a model element) belongs to the lowest level, the base.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import classify_frame_members

from .. import defaults
from ..model_check._query_helpers import _StoryResolver
from .base import AgentError

# Closed sets of the ``member_types`` argument: frame members by orientation (struct_core MemberRole) and the other
# element types for analysis results; the member types aci318 designs for design and detailing results
ANALYSIS_MEMBER_TYPES: Tuple[str, ...] = ("beam", "column", "brace", "truss", "spring")
DESIGN_MEMBER_TYPES: Tuple[str, ...] = ("beam", "column", "footing")
# Quantity of ``sort_by`` -> ElementResult field of inspect_analysis_results
ANALYSIS_SORT_FIELDS: Dict[str, str] = {"moment": "max_moment", "shear": "max_shear", "axial": "max_axial"}


def member_index(project: Any, ids: Sequence[str], result_types: Optional[Dict[str, Any]] = None
                 ) -> Dict[str, Tuple[Optional[str], str]]:
    """``{id: (member_type, story)}`` for the members ``ids`` of a result.

    ``result_types``: the member type each id has in a design or detailing result (``member_type``); without it, the
    type of a model element is its orientation class (``classify_frame_members``) or, for a truss or spring, its
    element type. An id that is not a model element (a footing) belongs to the base level.
    """
    model = project.model
    resolver = _StoryResolver.from_model(model, None)
    base = resolver.levels[0][0] if resolver.levels else "Unassigned"
    elements = {str(e.id): e for e in model.elements}
    roles = {str(k): v for k, v in classify_frame_members(model).items()}
    out: Dict[str, Tuple[Optional[str], str]] = {}
    for eid in ids:
        el = elements.get(eid)
        if result_types is not None:
            mtype = result_types[eid]
        else:
            mtype = roles[eid] if eid in roles else (el.type if el is not None else None)
        out[eid] = (mtype, resolver.story_of_frame(el) if el is not None else base)
    return out


def filter_refusal(tool: str, index: Dict[str, Tuple[Optional[str], str]], element_ids: Optional[List[str]],
                   stories: Optional[List[str]], max_items: Optional[int]) -> Optional[AgentError]:
    """Why the filter arguments cannot be applied (an ID or story the result does not have, or ``max_items`` below 1),
    else None."""
    if max_items is not None and (isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1):
        return AgentError(error_type="invalid_input", message=f"{tool}: max_items must be an integer of at least 1; "
                                                              f"got {max_items!r}.")
    unknown = [str(e) for e in element_ids or [] if str(e) not in index]
    if unknown:
        return AgentError(error_type="invalid_input",
                          message=f"{tool}: the result has no member(s) {unknown[:10]}"
                                  f"{f' and {len(unknown) - 10} more' if len(unknown) > 10 else ''}.")
    present = sorted({story for _t, story in index.values()})
    missing = [s for s in stories or [] if s not in present]
    if missing:
        return AgentError(error_type="invalid_input",
                          message=f"{tool}: the result has no member in the stories {missing}; its stories are "
                                  f"{present}.")
    return None


def select_members(index: Dict[str, Tuple[Optional[str], str]], order: List[str], element_ids: Optional[List[str]],
                   stories: Optional[List[str]], member_types: Optional[List[str]], max_items: Optional[int],
                   order_rule: str, failing: Optional[Dict[str, bool]] = None) -> Tuple[List[str], Dict[str, Any]]:
    """The members to list, in ``order`` (governing first), and the ``filter`` record of the result.

    ``failing``: ``{id: True}`` for members that fail, where the result has a pass/fail; the record then counts the
    failing members left out.
    """
    limit = defaults.INSPECTOR_MAX_ITEMS if max_items is None else max_items
    wanted_ids = None if element_ids is None else {str(e) for e in element_ids}
    matching = [eid for eid in order
                if (wanted_ids is None or eid in wanted_ids)
                and (stories is None or index[eid][1] in stories)
                and (member_types is None or index[eid][0] in member_types)]
    kept, left_out = matching[:limit], matching[limit:]
    by_type: Dict[str, int] = {}
    for eid in left_out:
        key = str(index[eid][0])
        by_type[key] = by_type.get(key, 0) + 1
    record: Dict[str, Any] = {
        "element_ids": None if element_ids is None else [str(e) for e in element_ids],
        "stories": stories,
        "member_types": member_types,
        "max_items": limit,
        "max_items_is_default": max_items is None,
        "order": order_rule,
        "n_members": len(index),
        "n_matching": len(matching),
        "n_returned": len(kept),
        "n_left_out": len(left_out),
        "left_out_by_member_type": dict(sorted(by_type.items())),
    }
    if failing is not None:
        record["n_left_out_failing"] = sum(1 for eid in left_out if failing.get(eid))
    if left_out:
        record["how_to_see_more"] = (
            f"{len(left_out)} matching member(s) were left out. Pass max_items={len(matching)} to list them all, or "
            f"narrow the selection with element_ids, stories (of {sorted({s for _t, s in index.values()})}), or "
            f"member_types.")
    return kept, record
