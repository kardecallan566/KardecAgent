import io
import json
import threading
import time

import pytest

from kardecagent import cancellation, studio_protocol
from kardecagent.cancellation import TaskCancelled, cancellable, run_cancellable


def test_cancel_stops_waiting_for_a_slow_model_call():
    release = threading.Event()
    with cancellable():
        threading.Timer(0.3, cancellation.request_cancel).start()
        started = time.monotonic()
        with pytest.raises(TaskCancelled):
            run_cancellable(lambda: release.wait(10))
        assert time.monotonic() - started < 3
    release.set()


def test_cancel_without_a_task_is_ignored():
    assert not cancellation.request_cancel()
    assert run_cancellable(lambda: 7) == 7


def test_recovery_code_cannot_swallow_a_cancel():
    assert not issubclass(TaskCancelled, Exception)


def test_cancel_command_is_consumed_and_other_commands_pass(monkeypatch):
    lines = [{"type": "task.cancel"}, {"type": "skills.list"}]
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(json.dumps(x) + "\n" for x in lines)))
    assert studio_protocol._read_message() == {"type": "skills.list"}
    with pytest.raises(EOFError):
        studio_protocol._read_message()
    with pytest.raises(EOFError):
        studio_protocol._read_message()
