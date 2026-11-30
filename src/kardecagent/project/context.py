from collections import Counter
import heapq
import re
from pathlib import Path

IGNORED_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules",
    "dist", "build", ".next", ".expo", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".cache",
    "coverage", "htmlcov", ".kardecagent",
}


def iter_project_files(root: Path):
    """Yield project files without traversing generated or internal state folders."""
    root = root.resolve()
    for path in root.rglob("*"):
        if any(part in IGNORED_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            yield path


def project_snapshot(root: Path, limit: int = 500) -> list[str]:
    """Return a deterministic, bounded list of workspace-relative file paths."""
    if limit <= 0:
        return []
    files = (p.relative_to(root).as_posix() for p in iter_project_files(root))
    return sorted(files)[:limit]


_IMPORTANT_ROOT_FILES = {
    "readme.md": 30, "pyproject.toml": 50, "package.json": 50,
    "package-lock.json": 20, "pnpm-lock.yaml": 20, "yarn.lock": 20,
    "cargo.toml": 50, "go.mod": 50, "go.work": 30,
    "requirements.txt": 40, "poetry.lock": 20, "pipfile": 30,
    "composer.json": 40, "gemfile": 40, "dockerfile": 25,
    "makefile": 25, "justfile": 25, "tsconfig.json": 30,
    "vite.config.ts": 30, "vite.config.js": 30,
    "pytest.ini": 25, "tox.ini": 20, ".editorconfig": 15,
}
_SOURCE_DIRS = {"src", "app", "lib", "packages", "cmd", "internal", "server", "client"}
_TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs"}
_DOC_DIRS = {"docs", "doc", "documentation"}


_PATH_TOKEN = re.compile(r"[a-zA-Z0-9_+-]{2,}")


def _path_terms(path: str) -> set[str]:
    return {
        token.casefold()
        for token in _PATH_TOKEN.findall(path.replace(".", " "))
    }


def _project_file_score(path: str, task_terms: set[str]) -> int:
    parts = Path(path).parts
    name = parts[-1].casefold()
    score = _IMPORTANT_ROOT_FILES.get(name, 0) if len(parts) == 1 else 0
    directories = {part.casefold() for part in parts[:-1]}

    if directories & _SOURCE_DIRS:
        score += 24
    if directories & _TEST_DIRS:
        score += 12
    if directories & _DOC_DIRS:
        score += 8
    if len(parts) == 1:
        score += 10

    # Exact path-term overlap is a cheap, deterministic relevance signal.
    # It never reads file contents or asks a model to rank the workspace.
    score += 8 * len(task_terms & _path_terms(path))
    return score


def project_inventory(
    root: Path,
    *,
    task: str = "",
    limit: int = 120,
) -> dict:
    """Build a compact, deterministic project map for bounded model context.

    The full workspace is indexed as path metadata only. The returned file list
    is relevance-ranked and bounded; omitted paths remain discoverable through
    native list/search tools and are never treated as nonexistent.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be a non-negative integer")

    if not isinstance(task, str):
        raise ValueError("task must be a string")

    root = root.resolve()
    task_terms = {
        token.casefold()
        for token in re.findall(r"[a-zA-Z0-9_+-]{2,}", task)
    }
    total_files = 0
    extensions = Counter()
    top_level = set()
    for file_path in iter_project_files(root):
        relative = file_path.relative_to(root).as_posix()
        total_files += 1
        extensions[Path(relative).suffix.casefold() or "[no extension]"] += 1
        parts = Path(relative).parts
        if len(parts) > 1:
            top_level.add(parts[0])

    # nsmallest keeps memory proportional to the requested context budget,
    # rather than retaining every path in very large repositories.
    selected = heapq.nsmallest(
        limit,
        (
            file_path.relative_to(root).as_posix()
            for file_path in iter_project_files(root)
        ),
        key=lambda path: (-_project_file_score(path, task_terms), path),
    ) if limit else []
    return {
        "total_files": total_files,
        "included_files": len(selected),
        "truncated": total_files > len(selected),
        "top_level_directories": sorted(top_level)[:40],
        "extension_counts": dict(
            sorted(extensions.items(), key=lambda item: (-item[1], item[0]))[:12]
        ),
        "files": selected,
    }
