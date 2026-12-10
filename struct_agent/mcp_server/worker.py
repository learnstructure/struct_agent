"""
The single worker thread of the MCP server (``MCP_PLAN.md`` §2.4). Every tool call runs on it, one at a time, in
arrival order, inside a COM single-threaded apartment (``struct_link.backends.csi.instances.com_apartment``), so that
no COM object of SAP2000 or ETABS crosses threads, as in ``struct_gui``. The server awaits each call through
``long_calls.CallQueue`` (progress and cancellation, milestone M4).
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import Future
from typing import Any, Callable, Optional

from struct_link.backends.csi.instances import com_apartment


class ToolWorker:
    """One thread that runs the submitted calls in submission order, with COM initialized on it."""

    def __init__(self, name: str = "struct-agent-mcp-tools") -> None:
        self._queue: "queue.SimpleQueue[Optional[tuple]]" = queue.SimpleQueue()
        self._ready = threading.Event()
        self._start_error: Optional[BaseException] = None
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._start_error is not None:
            raise RuntimeError(f"The tool thread could not initialize COM: {self._start_error}") from self._start_error

    @property
    def thread_id(self) -> Optional[int]:
        return self._thread.ident

    def submit(self, fn: Callable[..., Any], *args: Any) -> Future:
        """Queue ``fn(*args)`` behind every call submitted before it. A call whose future is cancelled before it
        starts never runs."""
        future: Future = Future()
        self._queue.put((future, fn, args))
        return future

    def shutdown(self, timeout: float) -> bool:
        """Finish the calls already queued, then leave the COM apartment and end the thread. Waits at most
        ``timeout`` seconds, because a running call cannot be interrupted; returns whether the thread ended. A
        thread that has not ended is a daemon and ends with the process."""
        self._queue.put(None)
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        try:
            with com_apartment():
                self._ready.set()
                self._serve()
        except BaseException as exc:  # COM could not be initialized: __init__ raises it
            self._start_error = exc
            self._ready.set()

    def _serve(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            future, fn, args = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = fn(*args)
            except BaseException as exc:  # the thread must survive any call, or every later call would wait forever
                future.set_exception(exc)
            else:
                future.set_result(result)
