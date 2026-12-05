from __future__ import annotations

import json
import shutil
from pathlib import Path

from .detector import detect_project


def _discover_language_commands_for_root(root: Path) -> list[dict[str, str]]:
    """Discover optional, installed validators using static project metadata.

    Only fixed command templates are returned. No project script is evaluated
    during discovery, no package is installed, and unavailable tools are omitted.
    """
    root = root.resolve()
    profile = detect_project(root)
    commands: list[dict[str, str]] = []
    configured = profile.commands

    package_path = root / "package.json"
    if package_path.is_file():
        try:
            package = json.loads(package_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            package = {}
        scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if not isinstance(scripts, dict):
            scripts = {}
        if (
            "typecheck" not in configured
            and "typecheck" not in scripts
            and (root / "tsconfig.json").is_file()
            and shutil.which("tsc")
        ):
            commands.append({
                "language": "typescript", "kind": "typecheck",
                "command": "tsc --noEmit",
            })
        eslint_config = any((root / name).exists() for name in (
            "eslint.config.js", "eslint.config.mjs", "eslint.config.cjs",
            ".eslintrc", ".eslintrc.json", ".eslintrc.js",
        ))
        if (
            "lint" not in configured
            and "lint" not in scripts
            and eslint_config
            and shutil.which("eslint")
        ):
            commands.append({
                "language": "javascript", "kind": "lint", "command": "eslint .",
            })

    python_project = (root / "pyproject.toml").is_file() or (root / "requirements.txt").is_file()
    if python_project:
        pyproject = ""
        try:
            pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            pass
        ruff_config = any((root / name).exists() for name in (
            "ruff.toml", ".ruff.toml",
        )) or "[tool.ruff" in pyproject
        if "lint" not in configured and ruff_config and shutil.which("ruff"):
            commands.append({
                "language": "python", "kind": "lint", "command": "ruff check .",
            })
        mypy_config = any((root / name).exists() for name in (
            "mypy.ini", ".mypy.ini",
        )) or "[tool.mypy" in pyproject
        if "typecheck" not in configured and mypy_config and shutil.which("mypy"):
            commands.append({
                "language": "python", "kind": "typecheck", "command": "mypy .",
            })

    cargo_manifest = root / "Cargo.toml"
    if cargo_manifest.is_file() and shutil.which("cargo"):
        commands.extend([
            {"language": "rust", "kind": "typecheck", "command": "cargo check --offline"},
            {"language": "rust", "kind": "test", "command": "cargo test --offline"},
        ])
        if shutil.which("rustfmt"):
            commands.append({
                "language": "rust", "kind": "lint",
                "command": "cargo fmt --all -- --check",
            })

    # Do not repeat commands already selected by the project's own scripts.
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for item in commands:
        identity = (item["language"], item["command"])
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(item)
    return unique



def discover_language_commands(root: Path) -> list[dict[str, str]]:
    """Discover validators in root and nested projects with explicit working dirs."""
    from .workspaces import discover_project_workspaces

    root = root.resolve()
    commands: list[dict[str, str]] = []
    for workspace in discover_project_workspaces(root):
        relative = workspace["path"]
        workspace_root = root / relative if relative else root
        for item in _discover_language_commands_for_root(workspace_root):
            entry = dict(item)
            if relative:
                entry["working_directory"] = relative
            commands.append(entry)
    return commands
