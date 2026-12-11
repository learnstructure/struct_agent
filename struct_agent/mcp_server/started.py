"""
The SAP2000 and ETABS instances that this server starts (``MCP_PLAN.md`` §3.4, milestone M4). Only
``verify_with_csi`` starts one, and the tool closes it when it finishes. If the client stops the server during the
call, the hidden instance would be left running, so:

- ``struct_link`` records the process ID of every instance a session of this process started and has not closed
  (``started_processes``). A start that finds no single new process ID records nothing; the server logs that it
  cannot close that instance, and never falls back to the image name.
- While a recorded process runs, :class:`StartedRecord` keeps ``<work-dir>/mcp_started_processes/server_<pid>.json``
  equal to the record, with each process's executable name and creation time, and deletes the file when the record
  is empty.
- At shutdown (the stdio stream closed, or a console control event: Ctrl+C, Ctrl+Break, the window closed, log-off,
  or system shutdown), :func:`kill_started` kills the process tree of each recorded process that still runs as the
  recorded one (same executable name and creation time), and nothing else. It makes no COM call, because the worker
  thread may be blocked inside one.
- At the next start, :func:`left_running` lists on stderr each process recorded by a server that no longer runs, if
  the same process still runs. It is not killed: the engineer decides.

A hard kill of the server (Task Manager's *End task*, or a client that terminates it) runs none of this; the file
remains, and the next start lists the instance.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import struct_link.backends.csi.com as csi_com
import struct_link.backends.csi.live_session as csi_live
from struct_link.backends.csi.live_session import UNIDENTIFIED, StartedProcess

from .work_folder import WorkFolder

logger = logging.getLogger(__name__)

RECORD_FOLDER = "mcp_started_processes"  # inside the work folder
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
# Console control events (Win32 SetConsoleCtrlHandler)
CONSOLE_EVENTS = {0: "Ctrl+C", 1: "Ctrl+Break", 2: "console window closed", 5: "log-off", 6: "system shutdown"}


def runs_as_recorded(pid: int, image_name: str, start_time: Optional[int]) -> bool:
    """Whether process ``pid`` runs and is the recorded process: same executable name and creation time. A record
    without a creation time (the process had ended when it was read) matches no running process."""
    identity = csi_com.process_identity(pid)
    return (identity is not None and start_time is not None and identity[0].lower() == image_name.lower()
            and identity[1] == start_time)


def start_time_text(start_time: Optional[int]) -> Optional[str]:
    """A creation time (100-nanosecond intervals since 1601, UTC) as local ISO 8601 text, as Task Manager shows it."""
    if start_time is None:
        return None
    return (_FILETIME_EPOCH + timedelta(microseconds=start_time // 10)).astimezone().isoformat(timespec="seconds")


def kill_started() -> List[StartedProcess]:
    """Kill, with its process tree, each recorded process that still runs as the recorded one; returns them. Only
    ``struct_link``'s record is read, and no COM call is made."""
    killed = []
    for process in csi_live.started_processes():
        if runs_as_recorded(process.pid, process.image_name, process.start_time):
            csi_com.kill_process_tree(process.pid)
            logger.warning("Shutdown: killed %s (process ID %d), which this server started and had not closed.",
                           process.program, process.pid)
            killed.append(process)
    return killed


def on_console_event(event: int) -> bool:
    """The console control handler: kill the started instances, then let the next handler act (Python's Ctrl+C
    handler, or the default handler that ends the process). Returns False for that reason."""
    logger.warning("Console event %s: closing the instances this server started.",
                   CONSOLE_EVENTS[event] if event in CONSOLE_EVENTS else event)
    kill_started()
    return False


def install_console_handler() -> Optional[Any]:
    """Register :func:`on_console_event` with Windows (``SetConsoleCtrlHandler``). Returns the registered routine,
    which the caller keeps for the life of the process, or None outside Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    routine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(on_console_event)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetConsoleCtrlHandler.argtypes = (ctypes.c_void_p, wintypes.BOOL)
    if not kernel32.SetConsoleCtrlHandler(ctypes.cast(routine, ctypes.c_void_p), True):
        logger.warning("The console control handler could not be registered (Win32 error %d); a console event will "
                       "not close the instances this server started.", ctypes.get_last_error())
    return routine


def _process_entry(pid: int, image_name: str, start_time: Optional[int]) -> Dict[str, Any]:
    return {"pid": pid, "image_name": image_name, "start_time": start_time,
            "started_at": start_time_text(start_time)}


class StartedRecord:
    """Keeps this server's record file equal to ``struct_link``'s record of started processes while one runs."""

    def __init__(self, work_folder: WorkFolder) -> None:
        self.work_folder = work_folder
        self.folder = work_folder.folder / RECORD_FOLDER
        self.path = self.folder / f"server_{os.getpid()}.json"
        identity = csi_com.process_identity(os.getpid())  # None only outside Windows, where no program starts
        self.server = (_process_entry(os.getpid(), *identity) if identity
                       else _process_entry(os.getpid(), Path(sys.executable).name, None))
        self._lock = threading.Lock()
        self._unwatch = csi_live.watch_started_processes(self._changed)

    def close(self) -> None:
        self._unwatch()

    def _changed(self, kind: str, program: str, process: Optional[StartedProcess]) -> None:
        """A watcher of ``struct_link``'s record, called on the session's thread inside ``start()`` or ``close()``.
        A file that cannot be written is logged; the tool goes on."""
        if kind == UNIDENTIFIED:
            logger.warning("%s was started, but its process ID is unknown (another %s started at the same moment). "
                           "If this server stops before the tool closes it, the server cannot close it.",
                           program, program)
        try:
            self.write(csi_live.started_processes())
        except OSError as exc:
            logger.error("The record of started instances could not be written to %s: %s", self.path, exc)

    def write(self, processes: tuple) -> None:
        """Write the record file (atomically), or delete it when nothing is recorded."""
        with self._lock:
            if not processes:
                if self.path.exists():
                    self.path.unlink()
                return
            if not self.work_folder.contains(self.folder.resolve()):  # e.g. a junction to another folder
                raise OSError(f"{self.folder} lies outside the work folder {self.work_folder.folder}")
            self.folder.mkdir(exist_ok=True)
            record = {"server": self.server,
                      "processes": [{**_process_entry(p.pid, p.image_name, p.start_time), "program": p.program}
                                    for p in processes]}
            partial = self.path.with_suffix(".json.partial")
            partial.write_text(json.dumps(record, indent=2), encoding="utf-8")
            os.replace(partial, self.path)


def _read_record(path: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """The server entry and the process entries of a record file, with every field that :func:`left_running` and
    :func:`report_left_running` read. Raises ``KeyError``, ``TypeError``, or ``ValueError`` for a file that lacks
    one or gives it the wrong type, and ``OSError`` for a file that cannot be read."""
    record = json.loads(path.read_text(encoding="utf-8"))
    server, processes = record["server"], record["processes"]
    _check_entry(server, ())
    if not isinstance(processes, list):
        raise TypeError(f"'processes' is {type(processes).__name__}, not a list")
    for process in processes:
        _check_entry(process, ("program", "started_at"))
    return server, processes


def _check_entry(entry: Any, text_fields: Tuple[str, ...]) -> None:
    """Check one entry: an integer ``pid``, a text ``image_name``, an integer or null ``start_time``, and the text
    (or null ``started_at``) of ``text_fields``."""
    if not isinstance(entry, dict):
        raise TypeError(f"an entry is {type(entry).__name__}, not an object")
    checks = {"pid": (int,), "image_name": (str,), "start_time": (int, type(None)), "program": (str,),
              "started_at": (str, type(None))}
    for field in ("pid", "image_name", "start_time", *text_fields):
        if isinstance(entry[field], bool) or not isinstance(entry[field], checks[field]):
            raise TypeError(f"'{field}' is {type(entry[field]).__name__} in {entry}")


def left_running(work_folder: WorkFolder) -> List[Dict[str, Any]]:
    """The processes recorded by servers that no longer run, if the same process still runs (same executable name
    and creation time), each with the file that records it. A file whose processes have all ended is deleted. A
    file of a server that still runs (another server on the same work folder) is left alone. Called at start,
    before this server writes its own file."""
    folder = work_folder.folder / RECORD_FOLDER
    found: List[Dict[str, Any]] = []
    for path in sorted(folder.glob("server_*.json")) if folder.is_dir() else ():
        try:
            server, processes = _read_record(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("The record file %s could not be read (%s); it is left as it is.", path, exc)
            continue
        if runs_as_recorded(server["pid"], server["image_name"], server["start_time"]):
            continue
        running = [{**p, "record_file": str(path)} for p in processes
                   if runs_as_recorded(p["pid"], p["image_name"], p["start_time"])]
        if running:
            found.extend(running)
        else:
            path.unlink()
    return found


def report_left_running(work_folder: WorkFolder) -> List[Dict[str, Any]]:
    """Log on stderr each process of :func:`left_running`, and how to recognise it; returns them."""
    found = left_running(work_folder)
    for p in found:
        logger.warning(
            "%s (process ID %d, %s, started %s) was started by an earlier struct-agent-mcp server that did not close "
            "it (record: %s). It may still run hidden, without a window. It is not closed automatically: check it "
            "in Task Manager (Details: the process ID and the start time), save anything you need, and end it "
            "there.", p["program"], p["pid"], p["image_name"], p["started_at"], p["record_file"])
    return found
