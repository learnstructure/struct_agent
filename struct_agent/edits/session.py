"""
The confirmation state machine of edits (``MODEL_EDITS_PLAN.md`` §4.1).

A change list is *pending* when a ``propose_*`` tool made it and the runner registered it; *confirmed* only through
:meth:`EditSession.confirm`, which the host calls when a person presses *Apply* (``AgentRunner.confirm_edit``); and
applied only by :meth:`EditSession.apply`, which refuses any list that is not confirmed. No tool the language model
can call reaches ``confirm`` or ``apply``: the tools return change lists, and only the runner holds the session.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from struct_core import ChangeList, EditLogEntry
from struct_link.backends.csi.edits import model_files

from ..defaults import EDIT_FOLDER_NAME
from .apply import apply_change_list
from .attach import EditRefused, attach
from .log import copy_folder
from .proposals import now_iso

HOSTS = ("gui", "cli")  # the host controls that confirm (MODEL_EDITS_PLAN.md §9 Q1)


@dataclass
class _Pending:
    change_list: ChangeList
    confirmed_by: Optional[str] = None
    confirmed_time: Optional[str] = None


def _key(model_file: str) -> str:
    return str(Path(model_file).resolve()).lower()


class EditSession:
    """Pending change lists and the copies made in this session (one per model file, before its first applied
    list)."""

    def __init__(self) -> None:
        self._pending: Dict[str, _Pending] = {}
        self._copied: Dict[str, str] = {}  # model file key -> copy folder

    def pending(self) -> List[ChangeList]:
        return [p.change_list for p in self._pending.values()]

    def register(self, cl: ChangeList) -> ChangeList:
        """Complete a tool's change list with the save and copy of this session and its digest, and hold it as the
        pending list of its model: it replaces an older pending list of the same model, whose confirmation is then
        refused. The model is saved and copied unless this session copied it already."""
        key = _key(cl.model_file)
        for old in [i for i, p in self._pending.items() if _key(p.change_list.model_file) == key]:
            del self._pending[old]
        effects = cl.side_effects.model_copy(update={"save_and_copy": False, "copy_folder": None, "copy_files": [],
                                                     "copy_bytes": 0})
        defaults = list(cl.defaults_applied)
        if key not in self._copied:
            files = model_files(Path(cl.model_file))
            effects = effects.model_copy(update={
                "save_and_copy": True, "copy_folder": str(copy_folder(Path(cl.model_file), datetime.now())),
                "copy_files": [f.name for f in files], "copy_bytes": sum(f.stat().st_size for f in files)})
            defaults.append(EDIT_FOLDER_NAME.record(applies_to=Path(cl.model_file).name))
        final = cl.model_copy(update={"side_effects": effects, "defaults_applied": defaults}).with_digest()
        self._pending[final.id] = _Pending(final)
        return final

    def confirm(self, change_list_id: str, digest: str, host: str) -> None:
        """Mark a pending list confirmed by a person through ``host`` ('gui' or 'cli'). ``digest`` is the one the
        host showed: a list that differs from it is refused."""
        if host not in HOSTS:
            raise EditRefused(f"Only a host control confirms an edit ({', '.join(HOSTS)}), not {host!r}.")
        if change_list_id not in self._pending:
            raise EditRefused(f"No pending change list {change_list_id!r}.")
        item = self._pending[change_list_id]
        if digest != item.change_list.digest:
            raise EditRefused(f"Change list {change_list_id} differs from the one shown (digest); it was not applied.")
        item.confirmed_by, item.confirmed_time = host, now_iso()

    def reject(self, change_list_id: str) -> ChangeList:
        if change_list_id not in self._pending:
            raise EditRefused(f"No pending change list {change_list_id!r}.")
        return self._pending.pop(change_list_id).change_list

    def apply(self, change_list_id: str) -> EditLogEntry:
        """Apply a confirmed list (``apply.apply_change_list``) and forget it. An unconfirmed list is refused."""
        if change_list_id not in self._pending:
            raise EditRefused(f"No pending change list {change_list_id!r}.")
        item = self._pending[change_list_id]
        if item.confirmed_by is None or item.confirmed_time is None:
            raise EditRefused(f"Change list {change_list_id} is not confirmed by a person; it was not applied.")
        cl = item.change_list
        key = _key(cl.model_file)
        if not cl.side_effects.save_and_copy and key not in self._copied:  # the copy comes before the first edit
            self._pending.pop(change_list_id)
            raise EditRefused(f"Change list {cl.id} states no copy, but this session has not copied the model; "
                              "propose the edit again.")
        del self._pending[change_list_id]
        session, _ = attach(cl.program, cl.process_id)
        try:
            entry = apply_change_list(session, cl, item.confirmed_by, item.confirmed_time)
        finally:
            session.close()
        if entry.copy_made is not None:
            self._copied[key] = entry.copy_made.folder
        return entry
