"""
The program calls of each edit kind (``MODEL_EDITS_PLAN.md`` §5), a closed mapping: a kind outside it is an error.
E1 has one kind, the loads of a response spectrum case (the RC02 scale factor).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict

from struct_link.backends.csi.edits import read_rsa_loads, write_rsa_loads


@dataclass(frozen=True)
class KindCalls:
    read: Callable[[Any, str], Dict[str, Any]]          # (sap_model, program name) -> complete state
    write: Callable[[Any, str, Dict[str, Any]], None]   # (sap_model, program name, complete state)


KINDS: Dict[str, KindCalls] = {
    "rsa_scale_factor": KindCalls(read=read_rsa_loads, write=write_rsa_loads),
}


def _calls(edit_kind: str) -> KindCalls:
    if edit_kind not in KINDS:
        raise ValueError(f"Edit kind {edit_kind!r} has no program calls; known kinds: {sorted(KINDS)}.")
    return KINDS[edit_kind]


def read_state(m: Any, edit_kind: str, name: str) -> Dict[str, Any]:
    """The complete state of program object ``name`` that an edit of ``edit_kind`` changes."""
    return _calls(edit_kind).read(m, name)


def write_state(m: Any, edit_kind: str, name: str, state: Dict[str, Any]) -> None:
    _calls(edit_kind).write(m, name, state)
