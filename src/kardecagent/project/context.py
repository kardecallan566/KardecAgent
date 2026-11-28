import hashlib
import heapq
import os
import re
from collections import Counter
from pathlib import Path

IGNORED_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules",
    "dist", "build", ".next", ".expo", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".cache",
    "coverage", "htmlcov", ".kardecagent",
}


def iter_project_files(root: Path):
    """Yield deterministic project files while pruning generated/internal folders."""
    root = root.resolve()
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name for name in directories
            if name not in IGNORED_DIRS and not (current_path / name).is_symlink()
        )
        for filename in sorted(filenames):
            path = current_path / filename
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


_INDEX_VERSION = 2
_INDEX_FILENAME = "project-index.json"
MAX_INDEX_HASH_BYTES = 2 * 1024 * 1024


def _file_signature(stat_result) -> tuple[int, int, int]:
    return (
        int(stat_result.st_size),
        int(getattr(stat_result, "st_mtime_ns", stat_result.st_mtime * 1_000_000_000)),
        int(getattr(stat_result, "st_ctime_ns", stat_result.st_ctime * 1_000_000_000)),
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_index_cache(path: Path, root: Path) -> dict | None:
    import json

    if path.parent.is_symlink() or path.is_symlink():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != _INDEX_VERSION
        or payload.get("root") != str(root)
        or not isinstance(payload.get("files"), dict)
    ):
        return None
    supplied = payload.get("checksum")
    unsigned = {
        "version": payload["version"],
        "root": payload["root"],
        "files": payload["files"],
    }
    canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if not isinstance(supplied, str) or supplied != expected:
        return None
    return payload["files"]


def _persist_index_cache(path: Path, root: Path, files: dict[str, dict]) -> bool:
    import json
    import os
    import tempfile

    payload = {
        "version": _INDEX_VERSION,
        "root": str(root),
        "files": files,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["checksum"] = __import__("hashlib").sha256(canonical.encode("utf-8")).hexdigest()
    temp_name = None
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        resolved_parent = path.parent.resolve()
        try:
            resolved_parent.relative_to(root)
        except ValueError:
            return False
        fd, temp_name = tempfile.mkstemp(
            prefix=_INDEX_FILENAME + ".", suffix=".tmp", dir=path.parent
        )
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except OSError:
        return False
    finally:
        if temp_name and os.path.exists(temp_name):
            try:
                os.unlink(temp_name)
            except OSError:
                pass
    return True


def project_index(root: Path, *, force: bool = False) -> dict:
    """Build/update a persistent metadata-only L0/L1 project index.

    Unchanged files reuse their previous content fingerprint based on size,
    modification time and change time. Changed/new files are hashed. The index
    is a rebuildable cache, never a replacement for reading source files.
    """
    root = root.resolve()
    cache_path = root / ".kardecagent" / _INDEX_FILENAME
    cached_files = None if force else _load_index_cache(cache_path, root)
    previous = cached_files or {}
    cache_valid = cached_files is not None
    files: dict[str, dict] = {}
    extensions = Counter()
    directories: dict[str, dict] = {}
    reused_files = 0
    hashed_files = 0
    unreadable_files = 0
    symlink_files = 0
    stat_only_files = 0
    unstable_files = 0

    for file_path in iter_project_files(root):
        relative = file_path.relative_to(root).as_posix()
        try:
            stat_before = file_path.lstat()
            signature = _file_signature(stat_before)
            is_symlink = file_path.is_symlink()
        except OSError:
            signature = (None, None, None)
            is_symlink = False

        old = previous.get(relative)
        sha256 = None
        if (
            not force
            and isinstance(old, dict)
            and old.get("signature") == list(signature)
            and (
                (is_symlink and old.get("fingerprint_status") == "symlink")
                or (
                    not is_symlink
                    and (
                        (
                            isinstance(old.get("sha256"), str)
                            and re.fullmatch(r"[0-9a-f]{64}", old["sha256"]) is not None
                        )
                        or old.get("fingerprint_status") == "stat_only"
                    )
                )
            )
        ):
            sha256 = old.get("sha256")
            fingerprint_status = old.get("fingerprint_status", "sha256" if sha256 else "stat_only")
            reused_files += 1
        elif is_symlink:
            fingerprint_status = "symlink"
            symlink_files += 1
        elif signature[0] is not None and signature[0] > MAX_INDEX_HASH_BYTES:
            fingerprint_status = "stat_only"
            stat_only_files += 1
        elif signature[0] is not None:
            try:
                sha256 = _sha256_file(file_path)
                stat_after = file_path.lstat()
                if _file_signature(stat_after) != signature:
                    sha256 = None
                    fingerprint_status = "unstable"
                    unstable_files += 1
                else:
                    fingerprint_status = "sha256"
                hashed_files += 1
            except OSError:
                fingerprint_status = "unreadable"
                unreadable_files += 1
        else:
            fingerprint_status = "unreadable"
            unreadable_files += 1

        files[relative] = {
            "signature": list(signature),
            "size": signature[0],
            "sha256": sha256,
            "symlink": is_symlink,
            "fingerprint_status": fingerprint_status,
        }
        extension = Path(relative).suffix.casefold() or "[no extension]"
        extensions[extension] += 1

        parts = Path(relative).parts
        for depth in range(1, len(parts)):
            directory = "/".join(parts[:depth])
            parent = "/".join(parts[:depth - 1]) or None
            node = directories.setdefault(directory, {
                "path": directory,
                "parent": parent,
                "file_count": 0,
                "direct_file_count": 0,
                "extensions": Counter(),
                "sample_files": [],
            })
            node["file_count"] += 1
            node["extensions"][extension] += 1
            if depth == len(parts) - 1:
                node["direct_file_count"] += 1
            node["sample_files"] = sorted(node["sample_files"] + [relative])[:2]

    removed_files = max(0, len(previous) - len(files))
    cache_hit = (
        cache_valid and not force and hashed_files == 0
        and removed_files == 0 and unreadable_files == 0
        and symlink_files == 0 and stat_only_files == 0 and unstable_files == 0
    )
    persisted = cache_hit or _persist_index_cache(cache_path, root, files)
    directory_map = []
    for node in sorted(
        directories.values(), key=lambda item: (-item["file_count"], item["path"])
    )[:12]:
        directory_map.append({
            "path": node["path"],
            "parent": node["parent"],
            "file_count": node["file_count"],
            "direct_file_count": node["direct_file_count"],
            "extensions": dict(
                sorted(node["extensions"].items(), key=lambda item: (-item[1], item[0]))[:3]
            ),
            "sample_files": sorted(node["sample_files"]),
        })

    top_level = sorted(
        node["path"] for node in directories.values() if node["parent"] is None
    )
    return {
        "total_files": len(files),
        "files": files,
        "top_level_directories": top_level[:40],
        "extension_counts": dict(
            sorted(extensions.items(), key=lambda item: (-item[1], item[0]))[:12]
        ),
        "directory_map": directory_map,
        "cache": {
            "cache_hit": cache_hit,
            "reused_files": reused_files,
            "hashed_files": hashed_files,
            "removed_files": removed_files,
            "unreadable_files": unreadable_files,
            "symlink_files": symlink_files,
            "stat_only_files": stat_only_files,
            "unstable_files": unstable_files,
            "persisted": persisted,
        },
    }


def project_inventory(
    root: Path,
    *,
    task: str = "",
    limit: int = 120,
) -> dict:
    """Build a bounded, task-aware view over the persistent project index.

    L0 contains workspace size and language distribution. L1 contains a small
    hierarchy of directory/module summaries. The file list is a relevance-ranked
    sample; omitted paths remain discoverable through native tools.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    if not isinstance(task, str):
        raise ValueError("task must be a string")

    root = root.resolve()
    index = project_index(root)
    task_terms = {
        token.casefold()
        for token in re.findall(r"[a-zA-Z0-9_+-]{2,}", task)
    }
    selected = heapq.nsmallest(
        limit,
        index["files"].keys(),
        key=lambda path: (-_project_file_score(path, task_terms), path),
    ) if limit else []
    total_files = index["total_files"]
    return {
        "total_files": total_files,
        "included_files": len(selected),
        "truncated": total_files > len(selected),
        "top_level_directories": index["top_level_directories"],
        "extension_counts": index["extension_counts"],
        "directory_map": index["directory_map"],
        "index_cache": index["cache"],
        "files": selected,
    }

