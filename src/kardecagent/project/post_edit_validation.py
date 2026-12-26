from __future__ import annotations

import ast
import json
import tomllib
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _safe_changed_file(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise ValueError("changed file path must be a non-empty relative path")
    normalized = relative.replace("\\", "/")
    candidate = Path(normalized)
    if candidate.is_absolute() or ".." in candidate.parts or (
        candidate.parts and ":" in candidate.parts[0]
    ):
        raise ValueError("changed file path escapes workspace")
    target = root
    for part in candidate.parts:
        if part in {"", "."}:
            continue
        target = target / part
        if target.is_symlink():
            raise ValueError("symbolic links are not supported for post-edit validation")
    resolved = target.resolve(strict=True)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError("changed file path escapes workspace") from exc
    if not resolved.is_file():
        raise ValueError("changed path is not a regular file")
    return resolved


def _external_checker(suffix: str, target: Path) -> list[str] | None:
    """A parse-only command from an installed toolchain; none of these runs the code."""
    tool, args = {".js": ("node", ["--check"]), ".mjs": ("node", ["--check"]), ".cjs": ("node", ["--check"]),
                  ".go": ("gofmt", ["-e", "-l"]), ".php": ("php", ["-l"]), ".rb": ("ruby", ["-c"])}.get(suffix, (None, []))
    program = shutil.which(tool) if tool else None
    if not program:
        return None
    # `node --check` cannot know whether a plain .js file is an ES module.
    if suffix == ".js" and re.search(r"^\s*(import|export)\b|<[A-Za-z]", target.read_text(encoding="utf-8", errors="replace"), re.M):
        return None
    return [program, *args, str(target)]


def validate_changed_files(root: Path, paths: list[str]) -> dict[str, Any]:
    """Run deterministic, read-only syntax/format parsers for supported changed files.

    Unsupported languages are reported as skipped, never as passed. This
    function deliberately does not execute project code or invoke shell commands.
    """
    workspace = root.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("workspace root must be a directory")
    if not isinstance(paths, list) or not paths:
        return {
            "available": False,
            "verified": False,
            "files": [],
            "summary": {"total": 0, "passed": 0, "failed": 0, "skipped": 0},
        }

    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for relative in paths:
        try:
            target = _safe_changed_file(workspace, relative)
            key = target.relative_to(workspace).as_posix()
            if key in seen:
                continue
            seen.add(key)
            suffix = target.suffix.lower()
            raw = target.read_bytes()
            if suffix in {".py", ".pyi"}:
                ast.parse(raw.decode("utf-8"), filename=key)
                results.append({"path": key, "language": "python", "status": "passed",
                                "check": "python_ast", "message": "Python syntax is valid."})
            elif suffix == ".json":
                json.loads(raw.decode("utf-8"))
                results.append({"path": key, "language": "json", "status": "passed",
                                "check": "json_parse", "message": "JSON is valid."})
            elif suffix == ".toml":
                tomllib.loads(raw.decode("utf-8"))
                results.append({"path": key, "language": "toml", "status": "passed",
                                "check": "toml_parse", "message": "TOML is valid."})
            elif _external_checker(suffix, target):
                done = subprocess.run(
                    _external_checker(suffix, target), capture_output=True, text=True, timeout=20,
                    encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
                if done.returncode != 0:
                    raise SyntaxError((done.stderr or done.stdout).strip()[:600])
                results.append({"path": key, "language": suffix.lstrip("."), "status": "passed",
                                "check": "syntax"})
            elif suffix in {".md", ".markdown", ".txt", ".css", ".js", ".jsx", ".ts", ".tsx",
                            ".rs", ".go", ".java", ".html", ".yaml", ".yml", ".sql"}:
                results.append({"path": key, "language": suffix.lstrip("."), "status": "skipped",
                                "check": "tool_required",
                                "message": "No safe built-in parser is registered; use an installed project validator."})
            else:
                results.append({"path": key, "language": "unknown", "status": "skipped",
                                "check": "unsupported",
                                "message": "No post-edit validator is registered for this file type."})
        except FileNotFoundError:
            results.append({"path": str(relative), "language": Path(str(relative)).suffix.lstrip("."),
                            "status": "skipped", "check": "missing_at_verification",
                            "message": "File is no longer present; deletion/integrity evidence must be checked separately."})
        except (OSError, UnicodeError, SyntaxError, ValueError, json.JSONDecodeError,
                tomllib.TOMLDecodeError) as exc:
            results.append({"path": str(relative), "language": Path(str(relative)).suffix.lstrip("."),
                            "status": "failed", "check": "parse",
                            "message": str(exc)[:500]})

    passed = sum(item["status"] == "passed" for item in results)
    failed = sum(item["status"] == "failed" for item in results)
    skipped = sum(item["status"] == "skipped" for item in results)
    available = passed + failed > 0
    return {
        "available": available,
        "verified": available and failed == 0 and skipped == 0,
        "files": results,
        "summary": {"total": len(results), "passed": passed, "failed": failed, "skipped": skipped},
    }
