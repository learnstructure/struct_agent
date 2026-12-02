"""
The edit log and the edit folder of a model (``MODEL_EDITS_PLAN.md`` §4.5, §9 Q3): one log per model file,
``<model folder>/struct_agent_edits/<stem>_edit_log.json``, beside the copies ``<stem>_<YYYYMMDD-HHMMSS>/``. The
folder name is the approved default ``EDIT_FOLDER_NAME``. The log is replaced atomically after every step.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from struct_core import EditLog

from ..defaults import EDIT_FOLDER_NAME


def same_file(a: object, b: object) -> bool:
    """True when two paths name the same file (Windows paths compare without case)."""
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def edit_folder(model_file: Path) -> Path:
    return Path(model_file).parent / str(EDIT_FOLDER_NAME.value)


def log_path(model_file: Path) -> Path:
    return edit_folder(model_file) / f"{Path(model_file).stem}_edit_log.json"


def copy_folder(model_file: Path, when: datetime) -> Path:
    """The folder of a copy made at ``when``: ``<stem>_<YYYYMMDD-HHMMSS>``."""
    return edit_folder(model_file) / f"{Path(model_file).stem}_{when.strftime('%Y%m%d-%H%M%S')}"


def load_log(model_file: Path) -> EditLog:
    """The edit log of ``model_file``, empty when none was written. A log that names another model is an error."""
    path = log_path(model_file)
    if not path.is_file():
        return EditLog(model_file=str(model_file))
    log = EditLog.model_validate_json(path.read_text(encoding="utf-8"))
    if not same_file(log.model_file, model_file):
        raise ValueError(f"The edit log {path} belongs to the model {log.model_file}, not to {model_file}.")
    return log


def write_log(log: EditLog) -> Path:
    """Write ``log`` beside its model, replacing the file in one step (a crash leaves the old or the new log)."""
    path = log_path(Path(log.model_file))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(log.model_dump_json(indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def unsaved_edit_time(model_file: Path) -> Optional[str]:
    """The time of the latest log entry that changed the model after its file was last written, or None. ETABS is
    read from the ``.$et`` of its last save, which does not hold such edits (MODEL_EDITS_PLAN.md §4.4)."""
    log = load_log(model_file)
    if not log.entries or not Path(model_file).is_file():
        return None
    saved = datetime.fromtimestamp(Path(model_file).stat().st_mtime).astimezone()
    times = [datetime.fromisoformat(e.finished_time or e.confirmed_time) for e in log.entries]
    latest = max(times)
    return latest.isoformat(timespec="seconds") if latest > saved else None
