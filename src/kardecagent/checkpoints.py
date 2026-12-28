"""One restore point per task: the original content of every file the agent edits.

Only the file editing tools are covered. Changes made by commands or Git
operations are not recorded and are not undone.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import time
import uuid
from pathlib import Path

from . import history

_MAX_FILE_BYTES = 2 * 1024 * 1024
_KEEP = 15
_current: "Checkpoint | None" = None


class CheckpointError(RuntimeError):
    pass


def _home(root: Path) -> Path:
    path = root / ".kardecagent" / "checkpoints"
    if path.parent.is_symlink() or path.is_symlink():
        raise CheckpointError(".kardecagent cannot be a symbolic link.")
    return path


def _inside(root: Path, relative: str) -> Path:
    base = root.resolve()
    path = base / relative
    if path.is_symlink() or base not in path.resolve().parents:
        raise CheckpointError(f"Unsafe path in checkpoint: {relative}")
    return path


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


class Checkpoint:
    def __init__(self, root: Path, task: str) -> None:
        self.root = root.resolve()
        self.id = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        self.folder = _home(self.root) / self.id
        self.status = "interrompida"
        self.data = {"id": self.id, "task": " ".join(task.split())[:160], "created": time.time(), "files": {}}

    def capture(self, relative: str) -> None:
        """Remember a file before its first change in this task."""
        path = _inside(self.root, relative)
        key = path.relative_to(self.root).as_posix()
        if key in self.data["files"] or (path.is_file() and path.stat().st_size > _MAX_FILE_BYTES):
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        ignore = self.folder.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
        entry = {"blob": None, "after": None}
        if path.is_file():
            entry["blob"] = f"{len(self.data['files'])}.bin"
            shutil.copyfile(path, self.folder / entry["blob"])
        self.data["files"][key] = entry
        self._write()

    def seal(self) -> None:
        """Record how the task left each file, to detect later manual edits."""
        changed = {}
        for key, entry in self.data["files"].items():
            entry["after"] = _digest(self.root / key)
            original = _digest(self.folder / entry["blob"]) if entry["blob"] else None
            if entry["after"] != original:
                changed[key] = entry
        self.data["files"] = changed
        if changed:
            self._write()
        elif self.folder.exists():
            shutil.rmtree(self.folder, ignore_errors=True)

    def _write(self) -> None:
        (self.folder / "manifest.json").write_text(json.dumps(self.data), encoding="utf-8")


@contextlib.contextmanager
def session(root: Path, task: str):
    global _current
    previous, _current = _current, Checkpoint(root, task)
    try:
        yield _current
    finally:
        finished, _current = _current, previous
        with contextlib.suppress(OSError, CheckpointError):
            finished.seal()
            history.record(finished.root, task, finished.status, sorted(finished.data["files"]))
            for old in sorted(_home(finished.root).glob("*/"), reverse=True)[_KEEP:]:
                shutil.rmtree(old, ignore_errors=True)


def capture(root: Path, paths: list[str]) -> None:
    """Called by the editing tools. Does nothing outside a task session."""
    if _current is None or _current.root != root.resolve():
        return
    for relative in paths:
        if relative:
            _current.capture(str(relative))


def _load(root: Path, identifier: str) -> tuple[Path, dict]:
    if not identifier or Path(identifier).name != identifier or identifier.startswith("."):
        raise CheckpointError("Invalid restore point.")
    folder = _home(root) / identifier
    try:
        return folder, json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CheckpointError("Restore point not found.") from exc


def available(root: Path) -> list[dict]:
    result = []
    for folder in sorted(_home(root).glob("*/"), reverse=True)[:_KEEP]:
        with contextlib.suppress(CheckpointError):
            data = _load(root, folder.name)[1]
            result.append({"id": data["id"], "task": data["task"], "created": data["created"],
                           "files": sorted(data["files"])})
    return result


def restore(root: Path, identifier: str) -> list[str]:
    """Put every file back, or nothing if any of them changed after the task."""
    folder, data = _load(root, identifier)
    plan = [(key, _inside(root, key), entry) for key, entry in data["files"].items()]
    conflicts = [key for key, path, entry in plan if _digest(path) != entry["after"]]
    if conflicts:
        raise CheckpointError("Changed after the task, nothing was restored: " + ", ".join(conflicts[:5]))
    for key, path, entry in plan:
        if entry["blob"] is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / Path(entry["blob"]).name, path)
    shutil.rmtree(folder, ignore_errors=True)
    return [key for key, _, _ in plan]
