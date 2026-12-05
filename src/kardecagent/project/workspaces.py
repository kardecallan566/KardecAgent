from __future__ import annotations

from pathlib import Path

IGNORED_WORKSPACE_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "vendor",
    "dist", "build", "target", ".next", ".expo", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".cache",
    ".kardecagent", ".turbo", ".yarn",
}
MAX_WORKSPACE_DEPTH = 5
MAX_WORKSPACE_DIRECTORIES = 2000


def discover_project_workspaces(root: Path) -> list[dict[str, str]]:
    """Find bounded, manifest-backed project roots without following symlinks.

    The returned paths are workspace-relative. The root is always considered,
    even when it has no manifest, so callers can preserve root-level checks.
    """
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Workspace root must be a directory.")

    discovered: dict[str, dict[str, str]] = {}

    def add(path: Path) -> None:
        relative = path.relative_to(root).as_posix()
        if relative == ".":
            relative = ""
        manifests = []
        if (path / "package.json").is_file():
            manifests.append("node")
        if (path / "pyproject.toml").is_file() or (path / "requirements.txt").is_file():
            manifests.append("python")
        if (path / "Cargo.toml").is_file():
            manifests.append("rust")
        if not manifests and relative:
            return
        discovered[relative] = {
            "path": relative,
            "name": path.name if relative else root.name,
            "languages": ",".join(manifests) if manifests else "root",
        }

    add(root)
    visited = 0
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack and visited < MAX_WORKSPACE_DIRECTORIES:
        current, depth = stack.pop()
        if depth >= MAX_WORKSPACE_DEPTH:
            continue
        try:
            children = sorted(current.iterdir(), key=lambda item: item.name.casefold(), reverse=True)
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.is_symlink() or child.name in IGNORED_WORKSPACE_DIRS:
                continue
            visited += 1
            if visited > MAX_WORKSPACE_DIRECTORIES:
                break
            if any((child / marker).is_file() for marker in (
                "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml"
            )):
                add(child)
            stack.append((child, depth + 1))

    return [discovered[key] for key in sorted(discovered)]
