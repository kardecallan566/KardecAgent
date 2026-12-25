"""Cooperative cancellation of the running task.

TaskCancelled derives from BaseException so that retry, recovery and model
fallback code, which catches Exception, cannot swallow the user's request.
"""
from __future__ import annotations

import contextlib
import threading

_requested = threading.Event()
_running = threading.Event()


class TaskCancelled(BaseException):
    pass


@contextlib.contextmanager
def cancellable():
    _requested.clear()
    _running.set()
    try:
        yield
    finally:
        _running.clear()
        _requested.clear()


def request_cancel() -> bool:
    """Cancel the running task. Returns False when nothing is running."""
    if not _running.is_set():
        return False
    _requested.set()
    return True


def requested() -> bool:
    return _requested.is_set()


def raise_if_cancelled() -> None:
    if _requested.is_set():
        raise TaskCancelled()


def run_cancellable(function, poll_seconds: float = 0.2):
    """Run a blocking call, but stop waiting for it as soon as a cancel arrives."""
    if not _running.is_set():
        return function()
    raise_if_cancelled()
    outcome: dict = {}
    done = threading.Event()

    def work() -> None:
        try:
            outcome["value"] = function()
        except BaseException as exc:  # re-raised in the caller's thread
            outcome["error"] = exc
        finally:
            done.set()

    threading.Thread(target=work, daemon=True).start()
    while not done.wait(poll_seconds):
        raise_if_cancelled()
    raise_if_cancelled()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]
