"""Bounded, read-only look at the code before a plan is written."""
from __future__ import annotations

import re
from pathlib import Path

from ..llm.cleaner import extract_json_payload
from ..project.context import iter_project_files
from ..tools.filesystem import ProjectFilesystem

MAX_ROUNDS = 2
_FILE_CHARS = 2500
_TOTAL_CHARS = 6000
_MAX_BYTES = 200_000
_SECRET = re.compile(r"(^\.env)|secret|credential|(\.(pem|key|p12|pfx)$)|^id_(rsa|ed25519)", re.IGNORECASE)
_TEXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".rs", ".go", ".java", ".cs", ".c", ".h", ".cpp",
         ".html", ".css", ".json", ".toml", ".yaml", ".yml", ".md", ".sql", ".sh"}


def _readable(path: Path) -> str | None:
    if _SECRET.search(path.name) or path.suffix.lower() not in _TEXT:
        return None
    try:
        if path.stat().st_size > _MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _files(root: Path):
    for path in iter_project_files(root):
        text = _readable(path)
        if text is not None:
            yield path.relative_to(root.resolve()).as_posix(), text


def relevant_files(root: Path, task: str, limit: int = 4) -> dict[str, str]:
    """Contents of the files most related to the task wording, without a model call."""
    lowered = task.lower()
    words = {word for word in re.findall(r"[a-z_][a-z0-9_]{3,}", lowered)}
    scored = []
    for name, text in _files(root):
        base = name.rsplit("/", 1)[-1].lower()
        stem = base.rsplit(".", 1)[0]
        body = text.lower()
        score = (100 if base in lowered else 0) + 10 * (stem in words) + sum(word in body for word in words)
        if score > 0:
            scored.append((-score, len(text), name, text))
    result, used = {}, 0
    for _, _, name, text in sorted(scored)[:limit]:
        part = text[:min(_FILE_CHARS, _TOTAL_CHARS - used)]
        if not part:
            break
        result[name] = part
        used += len(part)
    return result


def parse_request(content: str) -> dict | None:
    """Return the model's request to look at code, or None if it sent something else."""
    try:
        payload = extract_json_payload(content)
    except Exception:
        return None
    if not isinstance(payload, dict) or "steps" in payload or not isinstance(payload.get("explore"), dict):
        return None
    return {
        key: [item for item in payload["explore"].get(key, []) if isinstance(item, str) and item.strip()][:4]
        for key in ("read", "search")
        if isinstance(payload["explore"].get(key, []), list)
    }


def explore(root: Path, request: dict) -> dict:
    filesystem = ProjectFilesystem(root)
    result: dict = {"files": {}, "matches": {}}
    used = 0
    for name in request.get("read", []):
        try:
            text = _readable(filesystem.safe_path(name))
        except (OSError, ValueError, PermissionError):
            text = None
        if text is None:
            result["files"][name] = "[not readable]"
            continue
        result["files"][name] = text[:max(0, min(_FILE_CHARS, _TOTAL_CHARS - used))]
        used += len(result["files"][name])
    queries = request.get("search", [])
    if queries:
        for name, text in _files(root):
            for number, line in enumerate(text.splitlines(), 1):
                for query in queries:
                    hits = result["matches"].setdefault(query, [])
                    if len(hits) < 8 and query.lower() in line.lower():
                        hits.append(f"{name}:{number}: {line.strip()[:160]}")
    return result
