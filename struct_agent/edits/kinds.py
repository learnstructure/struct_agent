"""
The program calls of each edit kind (``MODEL_EDITS_PLAN.md`` §5), a closed mapping: a kind outside it is an error.
E1: the loads of a response spectrum case (the RC02 scale factor). E2: the section, property modifiers, and end
releases of a frame object. E3: an added load pattern (with its linear static case), the distributed loads of one
pattern on a frame object, the loads of a linear static case, and a load combination.

A write that deletes an added pattern, case, or combination runs only while nothing else names it
(:func:`deletion_users`, MODEL_EDITS_PLAN.md §4.5): the programs delete such items without an error.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List

from struct_core import EditTarget
from struct_link.backends.csi.com import CsiApiError
from struct_link.backends.csi.edits import (
    case_users,
    combination_users,
    load_pattern_deletion_users,
    read_combination,
    read_frame_distributed_loads,
    read_frame_modifiers,
    read_frame_releases,
    read_frame_section,
    read_load_pattern,
    read_rsa_loads,
    read_static_loads,
    write_combination,
    write_frame_distributed_loads,
    write_frame_modifiers,
    write_frame_releases,
    write_frame_section,
    write_load_pattern,
    write_rsa_loads,
    write_static_loads,
)

State = Dict[str, Any]


@dataclass(frozen=True)
class KindCalls:
    read: Callable[[Any, EditTarget], State]                # (sap_model, target) -> complete state
    write: Callable[[Any, EditTarget, State, str], None]    # (sap_model, target, complete state, program)


def _by_name(read: Callable[[Any, str], State], write: Callable[[Any, str, State], None]) -> KindCalls:
    """The calls of a kind whose state belongs to the target's program name alone."""
    return KindCalls(read=lambda m, t: read(m, t.name), write=lambda m, t, s, _p: write(m, t.name, s))


def _pattern(target: EditTarget) -> str:
    if target.load_pattern is None:
        raise ValueError(f"Frame {target.name}: a distributed load row names no load pattern.")
    return target.load_pattern


KINDS: Dict[str, KindCalls] = {
    "rsa_scale_factor": _by_name(read_rsa_loads, write_rsa_loads),
    "frame_section": _by_name(read_frame_section, write_frame_section),
    "frame_modifiers": _by_name(read_frame_modifiers, write_frame_modifiers),
    "frame_releases": _by_name(read_frame_releases, write_frame_releases),
    "load_pattern": KindCalls(
        read=lambda m, t: read_load_pattern(m, t.name),
        write=lambda m, t, s, program: write_load_pattern(m, t.name, s, program)),
    "frame_distributed_loads": KindCalls(
        read=lambda m, t: read_frame_distributed_loads(m, t.name, _pattern(t)),
        write=lambda m, t, s, _p: write_frame_distributed_loads(m, t.name, _pattern(t), s)),
    "static_case_loads": _by_name(read_static_loads, write_static_loads),
    "combination": _by_name(read_combination, write_combination),
}


def _calls(edit_kind: str) -> KindCalls:
    if edit_kind not in KINDS:
        raise ValueError(f"Edit kind {edit_kind!r} has no program calls; known kinds: {sorted(KINDS)}.")
    return KINDS[edit_kind]


def read_state(m: Any, edit_kind: str, target: EditTarget) -> State:
    """The complete state of program object ``target`` that an edit of ``edit_kind`` changes."""
    return _calls(edit_kind).read(m, target)


def deletion_users(m: Any, program: str, edit_kind: str, target: EditTarget, state: State) -> List[str]:
    """What names the pattern, case, or combination that writing ``state`` would delete; empty when the write deletes
    nothing or nothing names it."""
    if edit_kind == "load_pattern":
        now = read_load_pattern(m, target.name)
        if state["pattern"] is not None:
            return []
        deletes_case = state["linear_static_case"] is None and now["linear_static_case"] is not None
        if now["pattern"] is not None:
            return load_pattern_deletion_users(m, program, target.name, deletes_case)
        return case_users(m, target.name) if deletes_case else []
    if edit_kind == "combination":
        if state["combination"] is not None or read_combination(m, target.name)["combination"] is None:
            return []
        return combination_users(m, program, target.name)
    return []


def write_state(m: Any, program: str, edit_kind: str, target: EditTarget, state: State) -> None:
    """Write ``state``; a write that would delete an item that something names raises :class:`CsiApiError`."""
    if edit_kind != "load_pattern":  # write_load_pattern checks load_pattern_deletion_users itself
        users = deletion_users(m, program, edit_kind, target, state)
        if users:
            raise CsiApiError(f"{target.kind.replace('_', ' ')} '{target.name}' is not deleted: {'; '.join(users)} "
                              "name it.")
    _calls(edit_kind).write(m, target, state, program)
