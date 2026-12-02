"""
Attach to the engineer's SAP2000 or ETABS for an edit. A change list is bound to one process (``MODEL_EDITS_PLAN.md``
§4.1): without a process ID, exactly one instance of the program must be running.
"""

from __future__ import annotations

from typing import Any, Optional, Tuple

from struct_link.backends.csi.com import program_pids
from struct_link.registry import get_live_session

PROGRAM_KEYS = {"SAP2000": "sap2000", "ETABS": "etabs"}


class EditRefused(RuntimeError):
    """An edit that is not proposed or not applied, with the reason for the engineer. Nothing was changed."""


def program_key(program: str) -> str:
    """'sap2000' or 'etabs' for the program name a read report states."""
    if program not in PROGRAM_KEYS:
        raise EditRefused(f"Edits are made only in SAP2000 and ETABS, not in {program!r}.")
    return PROGRAM_KEYS[program]


def resolve_process(image_name: str, program: str, process_id: Optional[int]) -> int:
    """The process ID to attach to: ``process_id`` when that process runs, else the only running instance."""
    running = program_pids(image_name)
    if process_id is not None:
        if process_id not in running:
            raise EditRefused(f"No {program} process with ID {process_id} is running.")
        return process_id
    if len(running) != 1:
        raise EditRefused(f"{len(running)} {program} instances are running; give the process_id of the one with the "
                          f"model.")
    return next(iter(running))


def attach(program: str, process_id: Optional[int]) -> Tuple[Any, int]:
    """(an attached live session, its process ID). The caller closes the session, which leaves the program open."""
    session = get_live_session(program_key(program))
    pid = resolve_process(session.IMAGE_NAME, program, process_id)
    session.attach(pid=pid)
    return session, pid
