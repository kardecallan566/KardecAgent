from __future__ import annotations

import base64
import difflib
import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..project.context import IGNORED_DIRS, iter_project_files


@dataclass(frozen=True)
class FileSnapshot:
    path: str
    exists: bool
    is_regular_file: bool
    is_symlink: bool
    data: bytes | None
    digest: str | None


class WorkspaceSnapshot:
    """Exact byte-level snapshot used to detect and safely remediate changes."""

    def __init__(self, root: Path, paths: set[str]) -> None:
        self.root = root.resolve()
        self.files = {path: self._capture(path) for path in sorted(paths)}

    @classmethod
    def for_git_repo(cls, root: Path) -> "WorkspaceSnapshot":
        root = root.resolve()
        paths = _git_tracked_paths(root)
        paths.update(_git_changed_paths(root))
        return cls(root, paths)

    @classmethod
    def for_project(cls, root: Path) -> "WorkspaceSnapshot":
        """Snapshot all regular project files, excluding generated/dependency trees."""
        root = root.resolve()
        paths = {p.relative_to(root).as_posix() for p in iter_project_files(root)}
        return cls(root, paths)

    def _capture(self, raw: str) -> FileSnapshot:
        path = _safe_existing_path(self.root, raw)
        if path.is_symlink():
            return FileSnapshot(raw, True, False, True, None, None)
        if not path.exists():
            return FileSnapshot(raw, False, False, False, None, None)
        if not path.is_file():
            return FileSnapshot(raw, True, False, False, None, None)
        data = path.read_bytes()
        return FileSnapshot(raw, True, True, False, data, hashlib.sha256(data).hexdigest())

    def changed_paths(self, other: "WorkspaceSnapshot") -> set[str]:
        """Return paths whose existence/type/content differs between snapshots."""
        if self.root != other.root:
            raise ValueError("cannot compare snapshots from different roots")
        paths = set(self.files) | set(other.files)
        changed: set[str] = set()
        for path in paths:
            a = self.files.get(path)
            b = other.files.get(path)
            a_state = (a.exists, a.is_regular_file, a.is_symlink, a.digest) if a else (False, False, False, None)
            b_state = (b.exists, b.is_regular_file, b.is_symlink, b.digest) if b else (False, False, False, None)
            if a_state != b_state:
                changed.add(path)
        return changed

    def restore(self, paths: set[str]) -> list[str]:
        """Restore selected paths byte-for-byte, refusing symlink/special-file remediation."""
        restored: list[str] = []
        for raw in sorted(paths):
            snapshot = self.files.get(raw, FileSnapshot(raw, False, False, False, None, None))
            target = _safe_remediation_path(self.root, raw)
            if target.is_symlink():
                raise RuntimeError(f"refusing remediation through symlink: {raw}")

            if not snapshot.exists:
                if target.exists() or target.is_symlink():
                    if not target.is_file() or target.is_symlink():
                        raise RuntimeError(f"refusing removal of non-regular path: {raw}")
                    target.unlink()
                    restored.append(raw)
                continue

            if snapshot.is_symlink or not snapshot.is_regular_file or snapshot.data is None:
                raise RuntimeError(f"refusing automatic remediation for special path: {raw}")

            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".kardecagent-restore")
            if temporary.exists() or temporary.is_symlink():
                raise RuntimeError(f"unsafe restore target exists: {temporary}")
            temporary.write_bytes(snapshot.data)
            os.replace(temporary, target)
            restored.append(raw)
        return restored


def _safe_existing_path(root: Path, raw: str) -> Path:
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"invalid project-relative path: {raw}")
    candidate = root / path
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"path escapes project root: {raw}") from exc
    return candidate


def _safe_remediation_path(root: Path, raw: str) -> Path:
    candidate = _safe_existing_path(root, raw)
    current = candidate
    while current != root:
        if current.is_symlink():
            raise RuntimeError(f"refusing remediation through symlink: {raw}")
        current = current.parent
    return candidate


def _git_tracked_paths(root: Path) -> set[str]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True, stdin=subprocess.DEVNULL)
    return {item.decode("utf-8").replace("\\", "/") for item in result.stdout.split(b"\0") if item}


def _git_changed_paths(root: Path) -> set[str]:
    result = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=root, capture_output=True, check=True,
     stdin=subprocess.DEVNULL)
    paths: set[str] = set()
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        if len(line) < 4:
            continue
        status_path = line[3:]
        if " -> " in status_path:
            old, new = status_path.split(" -> ", 1)
            paths.update({old, new})
        else:
            paths.add(status_path)
    return {path.replace("\\", "/") for path in paths}


def git_has_rename_or_copy(root: Path) -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=root, capture_output=True, check=True,
     stdin=subprocess.DEVNULL)
    return any(
        (len(line) >= 3 and line[1] in {"R", "C"}) or
        (len(line) >= 2 and line[0] in {"R", "C"})
        for line in result.stdout.decode("utf-8", errors="replace").splitlines()
    )


def rollback_file_change(root: Path, change: dict) -> None:
    """Safely reverse one audited file change, only if its current hash matches the recorded after-state."""
    raw = str(change["path"])
    target = _safe_remediation_path(root.resolve(), raw)
    expected_after = change.get("sha256_after")
    before_exists = bool(change.get("exists_before"))
    before_b64 = change.get("before_data_b64")

    if target.is_symlink():
        raise RuntimeError(f"refusing rollback through symlink: {raw}")
    if target.exists() and not target.is_file():
        raise RuntimeError(f"refusing rollback of non-regular path: {raw}")

    current_digest = None
    if target.is_file():
        current_digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if current_digest != expected_after:
        raise RuntimeError(
            f"rollback conflict for {raw}: current SHA-256 does not match audited after-state"
        )

    if not before_exists:
        if target.exists():
            target.unlink()
        return

    if not isinstance(before_b64, str):
        raise RuntimeError(f"missing audited before-state for {raw}")
    data = base64.b64decode(before_b64.encode("ascii"), validate=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".kardecagent-rollback")
    if temporary.exists() or temporary.is_symlink():
        raise RuntimeError(f"unsafe rollback target exists: {temporary}")
    temporary.write_bytes(data)
    os.replace(temporary, target)




def _restore_change_payload(change: dict) -> tuple[str, bool, bytes | None, str | None]:
    """Validate and decode the immutable before-image of one recorded file change."""
    raw = change.get("path")
    if not isinstance(raw, str) or not raw or raw in {".", "./"}:
        raise ValueError("restore change must contain a non-empty file path")
    normalized = raw.replace("\\", "/")
    path = Path(normalized)
    if path.is_absolute() or ":" in path.parts[0] or ".." in path.parts:
        raise ValueError(f"invalid project-relative path: {raw}")
    exists_before = change.get("exists_before")
    if not isinstance(exists_before, bool):
        raise ValueError(f"missing before-state existence flag for {raw}")
    before_b64 = change.get("before_data_b64")
    if exists_before:
        if not isinstance(before_b64, str):
            raise RuntimeError(f"missing audited before-state for {raw}")
        try:
            before_data = base64.b64decode(before_b64.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError) as exc:
            raise RuntimeError(f"invalid audited before-state for {raw}") from exc
        expected_before = hashlib.sha256(before_data).hexdigest()
        recorded_before = change.get("sha256_before")
        if recorded_before is not None and recorded_before != expected_before:
            raise RuntimeError(f"audited before-state fingerprint is invalid for {raw}")
    else:
        if before_b64 not in (None, "") or change.get("sha256_before") is not None:
            raise RuntimeError(f"inconsistent absent before-state for {raw}")
        before_data = None
    after_digest = change.get("sha256_after")
    if after_digest is not None and (
        not isinstance(after_digest, str)
        or len(after_digest) != 64
        or any(char not in "0123456789abcdef" for char in after_digest.lower())
    ):
        raise ValueError(f"invalid audited after-state fingerprint for {raw}")
    if isinstance(change.get("exists_after"), bool) and (
        change["exists_after"] != (after_digest is not None)
    ):
        raise RuntimeError(f"inconsistent audited after-state for {raw}")
    return normalized, exists_before, before_data, after_digest


def preview_file_change_restore(root: Path, change: dict) -> dict:
    """Build a non-mutating restore preview and report stale-file conflicts."""
    root = root.resolve()
    raw, before_exists, before_data, expected_after = _restore_change_payload(change)
    target = _safe_remediation_path(root, raw)
    if target.is_symlink():
        raise RuntimeError(f"refusing restore through symlink: {raw}")
    if target.exists() and not target.is_file():
        raise RuntimeError(f"refusing restore of non-regular path: {raw}")

    current_data = target.read_bytes() if target.is_file() else None
    actual_digest = hashlib.sha256(current_data).hexdigest() if current_data is not None else None
    conflict = actual_digest != expected_after
    diff_available = (
        (current_data is None or b"\0" not in current_data)
        and (before_data is None or b"\0" not in before_data)
    )
    diff_text = None
    if diff_available:
        current_lines = (current_data or b"").decode("utf-8", errors="replace").splitlines(keepends=True)
        target_lines = (before_data or b"").decode("utf-8", errors="replace").splitlines(keepends=True)
        rendered_diff = "".join(difflib.unified_diff(
            current_lines, target_lines,
            fromfile=f"current/{raw}" if current_data is not None else "/dev/null",
            tofile=f"restore/{raw}" if before_exists else "/dev/null",
        ))
        diff_text = rendered_diff[:30000]
        diff_truncated = len(rendered_diff) > 30000
    else:
        diff_truncated = False
    return {
        "path": raw,
        "can_restore": not conflict,
        "conflict": conflict,
        "status": "conflict" if conflict else "ready",
        "expected_current_sha256": expected_after,
        "actual_current_sha256": actual_digest,
        "restore_sha256": hashlib.sha256(before_data).hexdigest() if before_data is not None else None,
        "current_exists": current_data is not None,
        "restore_exists": before_exists,
        "diff_available": diff_available,
        "diff_truncated": diff_truncated,
        "diff": diff_text,
    }


def _atomic_restore_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    original_mode = target.stat().st_mode if target.exists() else None
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".kardecagent-restore-tmp", dir=target.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if original_mode is not None:
            os.chmod(temporary, original_mode)
        os.replace(temporary, target)
        if target.read_bytes() != data:
            raise IOError(f"restore verification failed for {target.name}")
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def restore_file_change(root: Path, change: dict, *, approved: bool = False) -> dict:
    """Restore one recorded change after explicit approval; return a guarded undo record."""
    if approved is not True:
        raise PermissionError("explicit user approval is required before restoring a file")
    root = root.resolve()
    preview = preview_file_change_restore(root, change)
    if preview["conflict"]:
        raise RuntimeError(
            f"restore conflict for {preview['path']}: current SHA-256 no longer matches the recorded after-state"
        )

    raw, restore_exists, restore_data, _ = _restore_change_payload(change)
    target = _safe_remediation_path(root, raw)
    # Capture the exact state being replaced so the restore itself can be undone.
    previous_data = target.read_bytes() if target.is_file() else None
    previous_exists = previous_data is not None
    previous_digest = hashlib.sha256(previous_data).hexdigest() if previous_data is not None else None

    # Re-check immediately before mutation. The filesystem API cannot lock out
    # arbitrary external writers, but this closes the preview/approval stale-state window.
    current_digest = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
    if current_digest != preview["actual_current_sha256"]:
        raise RuntimeError(f"restore conflict for {raw}: file changed after preview")

    if restore_exists:
        assert restore_data is not None
        _atomic_restore_bytes(target, restore_data)
        restored_digest = hashlib.sha256(target.read_bytes()).hexdigest()
    else:
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise RuntimeError(f"refusing restore of non-regular path: {raw}")
        if target.is_file():
            target.unlink()
        if target.exists():
            raise IOError(f"restore deletion verification failed for {raw}")
        restored_digest = None

    return {
        "path": raw,
        "exists_before": previous_exists,
        "before_data_b64": base64.b64encode(previous_data).decode("ascii") if previous_data is not None else None,
        "sha256_before": previous_digest,
        "exists_after": restore_exists,
        "sha256_after": restored_digest,
        "operation": "restore_file_change",
        "undo_of": change.get("change_id"),
    }


def verify_recorded_changes(root: Path, changes: list[dict]) -> dict:
    """Independently compare audited after-state fingerprints with current disk state."""
    root = root.resolve()
    results = []
    for change in changes:
        raw = str(change.get("path", ""))
        try:
            target = _safe_remediation_path(root, raw)
        except (ValueError, RuntimeError) as exc:
            results.append({
                "path": raw,
                "status": "unsafe_path",
                "expected_exists": bool(change.get("exists_after", True)),
                "actual_exists": None,
                "expected_sha256": change.get("sha256_after"),
                "actual_sha256": None,
                "error": str(exc),
            })
            continue
        if target.is_symlink():
            actual_exists, actual_digest = True, None
            status = "unsafe_symlink"
        elif target.exists() and not target.is_file():
            actual_exists, actual_digest = True, None
            status = "unsafe_special_file"
        elif target.is_file():
            data = target.read_bytes()
            actual_exists = True
            actual_digest = hashlib.sha256(data).hexdigest()
            status = "verified" if (
                change.get("exists_after", True)
                and actual_digest == change.get("sha256_after")
            ) else "mismatch"
        else:
            actual_exists, actual_digest = False, None
            status = "verified" if not change.get("exists_after", True) else "missing"
        results.append({
            "path": raw,
            "status": status,
            "expected_exists": bool(change.get("exists_after", True)),
            "actual_exists": actual_exists,
            "expected_sha256": change.get("sha256_after"),
            "actual_sha256": actual_digest,
        })
    return {
        "verified": all(item["status"] == "verified" for item in results),
        "files": results,
        "checked": len(results),
    }


def validate_rollback_file_change(root: Path, change: dict) -> None:
    """Preflight one rollback without mutating the workspace."""
    raw = str(change["path"])
    target = _safe_remediation_path(root.resolve(), raw)
    if target.is_symlink():
        raise RuntimeError(f"refusing rollback through symlink: {raw}")
    if target.exists() and not target.is_file():
        raise RuntimeError(f"refusing rollback of non-regular path: {raw}")
    current_digest = (
        hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
    )
    if current_digest != change.get("sha256_after"):
        raise RuntimeError(
            f"rollback conflict for {raw}: current SHA-256 does not match audited after-state"
        )
    if change.get("exists_before") and not isinstance(change.get("before_data_b64"), str):
        raise RuntimeError(f"missing audited before-state for {raw}")
    if isinstance(change.get("before_data_b64"), str):
        base64.b64decode(change["before_data_b64"].encode("ascii"), validate=True)


def rollback_file_changes(root: Path, changes: list[dict]) -> list[str]:
    """Preflight an entire audited transaction before restoring any of its files."""
    seen = set()
    for change in changes:
        raw = str(change["path"])
        if raw in seen:
            raise RuntimeError(f"duplicate path in rollback transaction: {raw}")
        seen.add(raw)
        validate_rollback_file_change(root, change)
    restored = []
    for change in reversed(changes):
        rollback_file_change(root, change)
        restored.append(str(change["path"]))
    return restored
