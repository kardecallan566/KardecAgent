from __future__ import annotations

from pathlib import Path
import shutil
from typing import Iterable


# This registry deliberately describes checks; it never executes project code.
# Command-backed checks are advisory until the caller applies its execution policy.
_VALIDATORS = {
    ".py": ("python", "syntax", "ast.parse"),
    ".pyi": ("python", "syntax", "ast.parse"),
    ".json": ("json", "syntax", "json.loads"),
    ".toml": ("toml", "syntax", "tomllib.loads"),
    ".js": ("javascript", "syntax", "node --check"),
    ".mjs": ("javascript", "syntax", "node --check"),
    ".cjs": ("javascript", "syntax", "node --check"),
    ".ts": ("typescript", "project", "tsc --noEmit"),
    ".tsx": ("typescript", "project", "tsc --noEmit"),
    ".rs": ("rust", "project", "cargo check"),
    ".go": ("go", "format", "gofmt -d"),
    ".sh": ("shell", "lint", "shellcheck"),
    ".html": ("html", "project", "registered static-html validator"),
    ".css": ("css", "format", "prettier --check"),
    ".md": ("markdown", "format", "prettier --check"),
}


def _safe_changed_path(root: Path, raw_path: str) -> Path:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("changed file paths must be non-empty strings")
    relative = Path(raw_path.replace("\\", "/"))
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"changed file path escapes workspace: {raw_path}")
    candidate = root / relative
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"changed file path contains a symbolic link: {raw_path}")
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"changed file path escapes workspace: {raw_path}") from exc
    return resolved


def plan_changed_file_validation(root: Path, changed_paths: Iterable[str]) -> dict:
    """Build a deterministic, non-executing validation plan for changed files.

    Unknown extensions and unavailable tools remain explicit in the result.
    This function never installs dependencies, invokes a shell, or executes
    project-defined scripts.
    """
    workspace = Path(root).resolve()
    if not workspace.is_dir():
        raise NotADirectoryError(str(workspace))

    files = []
    seen: set[str] = set()
    for raw_path in changed_paths:
        path = _safe_changed_path(workspace, raw_path)
        relative = path.relative_to(workspace).as_posix()
        if relative in seen:
            continue
        seen.add(relative)
        suffix = path.suffix.lower()
        definition = _VALIDATORS.get(suffix)
        if definition is None:
            files.append({
                "path": relative,
                "language": "unknown",
                "checks": [],
                "status": "unsupported",
                "reason": "no validator is registered for this file extension",
            })
            continue

        language, scope, command = definition
        tool_name = {
            "javascript": "node",
            "typescript": "tsc",
            "rust": "cargo",
            "go": "gofmt",
            "shell": "shellcheck",
            "css": "prettier",
            "markdown": "prettier",
        }.get(language)
        available = True if tool_name is None else shutil.which(tool_name) is not None
        if language == "typescript":
            available = available and (
                (workspace / "node_modules" / ".bin" / "tsc").exists()
                or shutil.which("tsc") is not None
            )
        if language in {"css", "markdown"}:
            available = (
                (workspace / "node_modules" / ".bin" / "prettier").exists()
                or shutil.which("prettier") is not None
            )
        files.append({
            "path": relative,
            "language": language,
            "checks": [{
                "scope": scope,
                "validator": command,
                "available": available,
                "status": "planned" if available else "unavailable",
            }],
            "status": "planned" if available else "unavailable",
            "reason": None if available else f"required validator is not installed: {tool_name}",
        })

    counts = {
        "total": len(files),
        "planned": sum(item["status"] == "planned" for item in files),
        "unavailable": sum(item["status"] == "unavailable" for item in files),
        "unsupported": sum(item["status"] == "unsupported" for item in files),
    }
    return {
        "available": bool(files) and counts["planned"] > 0,
        "verified": False,
        "execution_performed": False,
        "files": files,
        "summary": counts,
    }
