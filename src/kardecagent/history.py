"""What the agent did in each project, kept across restarts.

It is shown to the user and never fed back into planning: old requests made
small models edit unrelated files.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

_KEEP = 100


def _path(root: Path) -> Path:
    return root / ".kardecagent" / "history.jsonl"


def record(root: Path, task: str, status: str, files: list[str]) -> None:
    path = _path(root)
    if path.is_symlink() or path.parent.is_symlink():
        return
    entry = {"at": time.time(), "task": " ".join(task.split())[:160], "status": status, "files": files[:20]}
    lines = path.read_text(encoding="utf-8").splitlines()[-(_KEEP - 1):] if path.is_file() else []
    path.parent.mkdir(parents=True, exist_ok=True)
    # Your requests stay out of commits. Project skills in this folder are not affected.
    ignore = path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("history.jsonl\ncheckpoints/\n.gitignore\n", encoding="utf-8")
    path.write_text("\n".join([*lines, json.dumps(entry, ensure_ascii=False)]) + "\n", encoding="utf-8")


def recent(root: Path, limit: int = 10) -> list[dict]:
    try:
        lines = _path(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    result = []
    for line in reversed(lines):
        try:
            result.append(json.loads(line))
        except ValueError:
            continue
        if len(result) >= limit:
            break
    return result
