"""Run a changed script once, so errors that only appear at run time reach the model."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from ..tools.terminal import command_environment
from .test_gate import is_test_path

_TIMEOUT = 15
_STDIN = "1\n" * 5


def enabled() -> bool:
    return os.getenv("KARDECAGENT_SMOKE_RUN", "1").strip().lower() not in {"0", "false", "no"}


def smoke_targets(root: Path, changed: list[str]) -> list[str]:
    """Changed files that are meant to be run directly."""
    result = []
    for name in changed:
        path = root / name
        if is_test_path(name) or path.is_symlink() or not path.is_file():
            continue
        if path.suffix == ".py":
            text = path.read_text(encoding="utf-8", errors="replace")
            if "__name__" in text and "__main__" in text:
                result.append(name)
    return result[:2]


def run_script(root: Path, name: str) -> dict | None:
    """A check report, or None when the run proves nothing (no interpreter, still running)."""
    python = shutil.which("python") or shutil.which("python3") or shutil.which("py")
    if not python:
        return None
    try:
        done = subprocess.run(
            [python, "-B", name], cwd=root, input=_STDIN, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=_TIMEOUT,
            env={**command_environment(), "PYTHONUTF8": "1"})
    except (subprocess.TimeoutExpired, OSError):
        return None
    # Running out of simulated input is not a bug in the program.
    failed = done.returncode != 0 and "EOFError" not in done.stderr and "Traceback" in done.stderr
    return {
        "kind": "run", "available": True, "passed": not failed, "status": "failed" if failed else "passed",
        "command": f"python {name}  (entrada simulada: 1)",
        "summary": f"{name}: " + ("parou com erro" if failed else "executou sem erro"),
        "output_tail": (done.stderr or done.stdout)[-1500:],
    }
