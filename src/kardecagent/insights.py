"""Read-only project dashboard and SQLite browser."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from . import checkpoints, history
from .project.context import iter_project_files
from .project.detector import detect_project
from .tools import github
from .tools.git import git_is_repo, git_log, git_status
from .tools.mcp import AppError, list_app_tools
from .tools.web_search import find_obscura

_DB_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
_SKIP = {".git", "node_modules", ".venv", "venv", "target", "dist", "build", ".kardecagent", "__pycache__"}
_LANGUAGES = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
              ".rs": "Rust", ".go": "Go", ".java": "Java", ".cs": "C#", ".php": "PHP", ".rb": "Ruby",
              ".c": "C", ".h": "C", ".cpp": "C++", ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".md": "Markdown"}
_MAX_ROWS = 200
# PRAGMAs that only describe the schema.
_PRAGMAS = {"table_info", "index_list", "foreign_key_list"}


class DatabaseError(RuntimeError):
    pass


def list_databases(root: Path) -> list[str]:
    base = root.resolve()
    found = []
    for path in base.rglob("*"):
        relative = path.relative_to(base)
        if path.suffix.lower() in _DB_SUFFIXES and not _SKIP.intersection(relative.parts) and path.is_file():
            found.append(relative.as_posix())
            if len(found) >= 50:
                break
    return sorted(found)


def _connect(root: Path, name: str) -> sqlite3.Connection:
    base = root.resolve()
    path = (base / name).resolve()
    if base not in path.parents or path.suffix.lower() not in _DB_SUFFIXES or not path.is_file():
        raise DatabaseError("Choose an SQLite file inside the project.")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)

    def authorize(action, first, _second, _db, _source):
        if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA and first in _PRAGMAS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    deadline = time.monotonic() + 3
    connection.set_authorizer(authorize)
    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
    return connection


def query(root: Path, name: str, sql: str) -> dict:
    """Run one read-only statement. Writing is refused by SQLite itself."""
    connection = _connect(root, name)
    try:
        cursor = connection.execute(sql)
        rows = cursor.fetchmany(_MAX_ROWS + 1)
        columns = [item[0] for item in cursor.description or []]
    except (sqlite3.Error, sqlite3.Warning) as exc:
        raise DatabaseError(str(exc)) from exc
    finally:
        connection.close()

    def show(value):
        if isinstance(value, bytes):
            return f"<{len(value)} bytes>"
        return value[:300] if isinstance(value, str) else value

    return {"columns": columns, "rows": [[show(v) for v in row] for row in rows[:_MAX_ROWS]],
            "truncated": len(rows) > _MAX_ROWS}


def schema(root: Path, name: str) -> list[dict]:
    tables = query(root, name, "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
                               "AND name NOT LIKE 'sqlite_%' ORDER BY name")["rows"]
    result = []
    for table, kind in tables[:100]:
        quoted = '"' + str(table).replace('"', '""') + '"'
        columns = query(root, name, f"PRAGMA table_info({quoted})")["rows"]
        result.append({"name": table, "type": kind, "columns": [f"{c[1]} {c[2]}".strip() for c in columns]})
    return result


def dashboard(root: Path) -> dict:
    languages: dict[str, dict] = {}
    for index, path in enumerate(iter_project_files(root)):
        language = _LANGUAGES.get(path.suffix.lower())
        if index >= 3000 or not language:
            continue
        item = languages.setdefault(language, {"name": language, "files": 0, "lines": 0})
        item["files"] += 1
        try:
            if path.stat().st_size <= 500_000:
                item["lines"] += path.read_bytes().count(b"\n")
        except OSError:
            pass
    profile = detect_project(root)
    git = None
    if git_is_repo(root):
        status = git_status(root).stdout.splitlines()
        git = {"changes": len([line for line in status if line and not line.startswith("##")]),
               "commits": git_log(root).stdout.splitlines()[:5]}
    return {"kind": profile.kind, "commands": profile.commands, "git": git,
            "languages": sorted(languages.values(), key=lambda item: -item["lines"]),
            "databases": list_databases(root), "restore_points": len(checkpoints.available(root)),
            "history": history.recent(root)}


def handle(root: Path, command: str, payload: dict) -> dict:
    """Answer one Studio request; errors become part of the reply."""
    try:
        if command == "insights.dashboard":
            return {"kind": "dashboard", "data": dashboard(root)}
        if command == "insights.github":
            return {"kind": "github", "data": github.status()}
        if command == "insights.app.test":
            return {"kind": "app", "data": list_app_tools(str(payload.get("app", "")), timeout=90)}
        if command == "insights.obscura":
            return {"kind": "obscura", "data": find_obscura() or ""}
        if command == "insights.db.list":
            return {"kind": "databases", "data": list_databases(root)}
        name = str(payload.get("path", ""))
        if command == "insights.db.schema":
            return {"kind": "schema", "data": schema(root, name)}
        return {"kind": "rows", "data": query(root, name, str(payload.get("sql", ""))[:5000])}
    except (OSError, DatabaseError, sqlite3.Error, checkpoints.CheckpointError,
            github.GitHubError, AppError) as exc:
        return {"kind": "error", "data": str(exc)[:500]}
