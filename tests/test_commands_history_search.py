import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from kardecagent import cancellation, checkpoints, history
from kardecagent.cancellation import TaskCancelled, cancellable
from kardecagent.tools import terminal
from kardecagent.tools.code_search import search_code

# Starts a child that would create a file later if it survived.
SPAWN = """import subprocess, sys, time
subprocess.Popen([sys.executable, '-c', "import time,pathlib; time.sleep(2); pathlib.Path('orfao').touch()"])
time.sleep(30)
"""


def _run(root: Path, script: str, **kwargs):
    (root / "s.py").write_text(script, encoding="utf-8")
    name = Path(sys.executable).name
    return terminal.run_command(root, f"{name} s.py", allowed_commands={name}, **kwargs) if name in {"python", "python3"} \
        else terminal.run_command(root, "python s.py", **kwargs)


def test_timeout_stops_the_whole_process_tree(tmp_path: Path):
    result = _run(tmp_path, SPAWN, timeout=0.5)
    assert result.timed_out
    time.sleep(2.5)
    assert not (tmp_path / "orfao").exists()


def test_cancel_stops_a_running_command(tmp_path: Path):
    with cancellable():
        threading.Timer(0.5, cancellation.request_cancel).start()
        started = time.monotonic()
        with pytest.raises(TaskCancelled):
            _run(tmp_path, "import time\ntime.sleep(30)\n")
        assert time.monotonic() - started < 5


def test_endless_output_is_cut(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(terminal, "MAX_OUTPUT_BYTES", 100_000)
    result = _run(tmp_path, "while True: print('x' * 1000)\n", timeout=30)
    assert result.returncode != 0 and "grande demais" in result.stderr and not result.timed_out


def test_tasks_are_remembered_per_project(tmp_path: Path):
    with checkpoints.session(tmp_path, "criar a.py") as point:
        checkpoints.capture(tmp_path, ["a.py"])
        (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
        point.status = "completed"
    item = history.recent(tmp_path)[0]
    assert (item["task"], item["status"], item["files"]) == ("criar a.py", "completed", ["a.py"])


@pytest.mark.parametrize("name, source", [
    ("a.go", "func (s *Loja) Total() int {\n"), ("a.rs", "pub fn Total() -> u32 {\n"),
    ("a.ts", "export async function Total() {}\n"), ("a.py", "def Total():\n    pass\n")])
def test_search_leads_to_the_definition(tmp_path: Path, name: str, source: str):
    (tmp_path / "aaa_usa.py").write_text("Total()\nTotal()\n", encoding="utf-8")
    (tmp_path / name).write_text(source, encoding="utf-8")
    assert search_code(tmp_path, "Total")["results"][0]["path"] == name


def test_history_never_shows_up_in_git(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    history.record(tmp_path, "pedido privado", "completed", [])
    status = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=tmp_path, capture_output=True, text=True)
    assert status.stdout == ""
