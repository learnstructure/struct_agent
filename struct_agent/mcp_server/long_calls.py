"""
Long calls of the MCP server: progress and cancellation (``MCP_PLAN.md`` §2.7, milestone M4).

Every call runs on the one worker thread (``worker.py``). While the client awaits it:

- **Progress.** Every :data:`PROGRESS_INTERVAL_S` seconds the handler reports the elapsed seconds as progress, with no
  total, and a message: ``"verify_with_csi: running, 45 s"``, or ``"inspect_project: waiting for verify_with_csi,
  12 s"`` while the call waits in the queue. It uses the SDK's ``report_progress``, which sends nothing when the
  request carried no progress token.
- **Cancellation.** The SDK cancels the handler when the client cancels the request (``notifications/cancelled`` on
  stdio), and the server sends no response for it (specification 2026-07-28, "Cancellation"). A call that still waits
  in the queue is removed and never runs. A running call cannot be stopped safely (COM calls and numerical solvers do
  not stop midway, and the COM objects belong to the worker thread), so it runs to its end, and everything after the
  call runs as for any call: the runner's project, the binding, the work folder's record, and the overflow file. Only
  its result is discarded.
- **Host notes.** The next result the client receives, from any tool, carries one note per cancelled call in its
  ``host_notes``: the tool, whether it ran, when it finished, its status and ``error_type``, and a sentence. A note is
  given once.

No ``mcp`` package is imported here; ``anyio`` comes with it.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, wait
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import anyio

from ..tools.base import ToolResult
from .binding import READS as BINDING_READS
from .worker import ToolWorker

# Seconds between two progress notifications of a call (MCP_PLAN.md §2.7): a protocol timing, not an engineering value
PROGRESS_INTERVAL_S = 5.0

# kind of a host note
CANCELLED_CALL_FINISHED = "cancelled_call_finished"  # a cancelled call ran to its end
CANCELLED_CALL_NOT_RUN = "cancelled_call_not_run"    # a cancelled call left the queue before it ran
SERVER_EXCEPTION = "server_exception"                # error_type of a call whose server code raised

ReportProgress = Callable[[float, Optional[float], Optional[str]], Awaitable[None]]


@dataclass
class CallOutcome:
    """What one call on the worker thread gives back: the tool's result, the MCP reply built from it, the host notes
    the reply carries, and the binding after the call."""

    result: ToolResult
    reply: Any                             # mcp_types.CallToolResult
    notes: List[Dict[str, Any]]
    binding: Optional[Tuple[str, int]]     # Binding.bound after the call


class HostNotes:
    """The host notes not yet given to the client, in the order they arose. Thread-safe: notes arise on the worker
    thread and on the event loop's thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._notes: List[Dict[str, Any]] = []

    def add(self, note: Dict[str, Any]) -> None:
        with self._lock:
            self._notes.append(note)

    def put_back(self, notes: List[Dict[str, Any]]) -> None:
        """Notes that a discarded reply carried: they come first again."""
        with self._lock:
            self._notes[:0] = notes

    def take(self) -> List[Dict[str, Any]]:
        """Every pending note, once: the queue is empty afterwards."""
        with self._lock:
            notes, self._notes = self._notes, []
        return notes


class CallQueue:
    """Submits calls to the worker thread and awaits them with progress, and turns a cancelled call into a note."""

    def __init__(self, worker: ToolWorker, notes: HostNotes) -> None:
        self.worker = worker
        self.notes = notes
        self._names: Dict[Future, str] = {}  # the tool of each call not yet finished

    async def run(self, name: str, fn: Callable[..., CallOutcome], args: Tuple[Any, ...],
                  report_progress: ReportProgress) -> CallOutcome:
        """``fn(*args)`` on the worker thread, as tool ``name``. Raises the handler's cancellation (or any other
        exception of the handler) after the call is removed from the queue or left to finish (:meth:`_abandon`)."""
        future = self.worker.submit(fn, *args)
        self._names[future] = name
        future.add_done_callback(self._forget)
        started = time.monotonic()
        try:
            while not await anyio.to_thread.run_sync(_finished, future, PROGRESS_INTERVAL_S, abandon_on_cancel=True):
                elapsed = time.monotonic() - started
                await report_progress(elapsed, None, self.progress_message(name, future, elapsed))
        except BaseException:
            self._abandon(name, future)
            raise
        return future.result()

    def progress_message(self, name: str, future: Future, elapsed: float) -> str:
        """``"<tool>: running, <s> s"``, or, in the queue, ``"<tool>: waiting for <running tool>, <s> s"``."""
        if future.running():
            return f"{name}: running, {elapsed:.0f} s"
        running = [tool for f, tool in list(self._names.items()) if f.running()]  # a snapshot: calls end meanwhile
        ahead = f"waiting for {running[0]}" if running else "waiting in the queue"
        return f"{name}: {ahead}, {elapsed:.0f} s"

    def _abandon(self, name: str, future: Future) -> None:
        """The client will not receive this call's result. Still queued: it leaves the queue and never runs. Running
        (or done): it finishes as any call does, and its note joins the pending notes."""
        if future.cancel():
            self.notes.add(not_run_note(name))
            return
        future.add_done_callback(lambda done: self._finished(name, done))

    def _finished(self, name: str, future: Future) -> None:
        try:
            outcome = future.result()
        except BaseException as exc:  # a fault of the server's own code: the note names it
            self.notes.add(finished_note(name, None, None, exc))
            return
        self.notes.put_back(outcome.notes)  # notes the discarded reply carried were never given
        self.notes.add(finished_note(name, outcome.result, outcome.binding, None))

    def _forget(self, future: Future) -> None:
        self._names.pop(future, None)


def _finished(future: Future, timeout: float) -> bool:
    wait([future], timeout=timeout)
    return future.done()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def not_run_note(name: str) -> Dict[str, Any]:
    """The note of a call cancelled while it waited in the queue."""
    return {
        "kind": CANCELLED_CALL_NOT_RUN, "tool": name, "cancelled_at": _now(),
        "message": (f"The cancelled call {name} was removed from the server's queue before it ran. It changed "
                    f"nothing."),
    }


def finished_note(name: str, result: Optional[ToolResult], binding: Optional[Tuple[str, int]],
                  exc: Optional[BaseException]) -> Dict[str, Any]:
    """The note of a cancelled call that ran to its end: ``result`` is its tool result, or ``exc`` the exception the
    server's own code raised."""
    finished_at = _now()
    note: Dict[str, Any] = {"kind": CANCELLED_CALL_FINISHED, "tool": name, "finished_at": finished_at}
    if exc is not None:
        note.update(status="failed", error_type=SERVER_EXCEPTION,
                    message=(f"The cancelled call {name} could not be stopped; it ended at {finished_at} with an "
                             f"error of the server ({type(exc).__name__}: {exc}). Its result was discarded."))
        return note
    if not result.ok:
        note.update(status="failed", error_type=result.error.error_type,
                    message=(f"The cancelled call {name} could not be stopped; it failed at {finished_at} "
                             f"({result.error.error_type}). Its result was discarded."))
        return note
    note.update(status="success", error_type=None,
                message=(f"The cancelled call {name} could not be stopped; it finished at {finished_at} and "
                         f"succeeded. Its changes took effect as for any call of {name}: the server's project, the "
                         f"binding to a program instance, and the files it writes in the work folder are as it left "
                         f"them. Only its result was discarded."))
    if binding is not None and name in BINDING_READS:
        note["binding"] = {"program": binding[0], "process_id": binding[1]}
        note["message"] += f" The server is bound to {binding[0]} process {binding[1]}."
    return note
