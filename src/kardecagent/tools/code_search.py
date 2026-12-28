from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

from ..project.context import iter_project_files


_TOKEN = re.compile(r"[\w$]+", re.UNICODE)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CODE_EXTENSIONS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    ".java", ".kt", ".kts", ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".scala", ".sh", ".bash", ".sql", ".vue",
    ".svelte", ".html", ".css", ".scss", ".json", ".toml", ".yaml", ".yml",
    ".md", ".mdx",
}
_DEFAULT_MAX_FILES = 4_000
_DEFAULT_MAX_FILE_BYTES = 1_000_000
_DEFAULT_MAX_TOTAL_BYTES = 48 * 1024 * 1024
_MAX_QUERY_TERMS = 24


def _terms(value: str) -> list[str]:
    result: list[str] = []
    for raw in _TOKEN.findall(value):
        split = _CAMEL_BOUNDARY.sub(" ", raw).replace("_", " ").replace("-", " ")
        result.extend(part.casefold() for part in split.split() if len(part) > 1)
    return result


def _snippet(lines: list[str], line_number: int, radius: int = 1) -> dict[str, Any]:
    first = max(1, line_number - radius)
    last = min(len(lines), line_number + radius)
    text = "\n".join(
        f"{index}: {lines[index - 1][:350]}"
        for index in range(first, last + 1)
    )
    return {
        "start_line": first,
        "end_line": last,
        "match_line": line_number,
        "text": text[:1_100],
    }


_DECLARATION = re.compile(
    r"^\s*(?:(?:export|default|public|private|protected|internal|static|final|abstract|async|pub(?:\([a-z]+\))?|unsafe)\s+)*"
    r"(?P<kind>class|def|function|func|fn|interface|struct|enum|trait|record|type)\s+"
    r"(?:\([^)]*\)\s*)?(?P<name>[A-Za-z_]\w*)")
_TYPE_KINDS = {"class", "interface", "struct", "enum", "trait", "record"}


def search_code(
    root: Path,
    query: str,
    *,
    max_results: int = 5,
    paths: list[str] | None = None,
    max_files: int = _DEFAULT_MAX_FILES,
    max_total_bytes: int = _DEFAULT_MAX_TOTAL_BYTES,
) -> dict[str, Any]:
    """Rank source snippets lexically with strict workspace and resource bounds.

    This is intentionally deterministic and offline. It does not execute source,
    build embeddings, or send project content to an external service.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= 30:
        raise ValueError("max_results must be between 1 and 30")
    if paths is not None and (
        not isinstance(paths, list)
        or any(not isinstance(item, str) or not item.strip() for item in paths)
    ):
        raise ValueError("paths must be a list of non-empty relative paths")

    root = root.resolve()
    query_terms = _terms(query)[:_MAX_QUERY_TERMS]
    if not query_terms:
        raise ValueError("query must contain at least one searchable term")
    query_set = set(query_terms)
    phrase = " ".join(query.casefold().split())
    allowed_prefixes = [PurePosixPath(item.replace(chr(92), "/")) for item in (paths or [])]
    if any(item.is_absolute() or ".." in item.parts or (item.parts and ":" in item.parts[0]) for item in allowed_prefixes):
        raise ValueError("search paths must stay inside the workspace")

    candidates: list[dict[str, Any]] = []
    scanned_files = 0
    visited_files = 0
    scanned_bytes = 0
    skipped_large = 0
    skipped_binary = 0
    truncated_scan = False

    for file_path in iter_project_files(root):
        if visited_files >= max_files or scanned_bytes >= max_total_bytes:
            truncated_scan = True
            break
        visited_files += 1
        if file_path.is_symlink() or file_path.suffix.casefold() not in _CODE_EXTENSIONS:
            continue
        relative = file_path.relative_to(root).as_posix()
        if allowed_prefixes and not any(
            PurePosixPath(relative) == prefix or prefix in PurePosixPath(relative).parents
            for prefix in allowed_prefixes
        ):
            continue
        try:
            size = file_path.stat().st_size
            if size > _DEFAULT_MAX_FILE_BYTES:
                skipped_large += 1
                continue
            if scanned_bytes + size > max_total_bytes:
                truncated_scan = True
                break
            source = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            skipped_binary += 1
            continue
        except OSError:
            continue

        scanned_files += 1
        scanned_bytes += size
        lines = source.splitlines()
        if not lines:
            continue
        file_terms = _terms(relative)
        file_counts = Counter(file_terms)
        path_overlap = query_set & set(file_terms)
        path_boost = 2.5 * len(path_overlap)
        line_hits: list[tuple[float, int]] = []
        matched_terms: set[str] = set()
        for number, line in enumerate(lines, 1):
            lowered = line.casefold()
            line_terms = Counter(_terms(line))
            overlap = query_set & set(line_terms)
            if not overlap:
                continue
            matched_terms.update(overlap)
            matched_weight = sum(
                min(line_terms[term], 3) * (1.0 + math.log1p(file_counts[term]))
                for term in overlap
            )
            phrase_boost = 4.0 if len(phrase) >= 3 and phrase in lowered else 0.0
            identifier_boost = 1.5 if any(
                term in lowered and len(term) >= 4 for term in overlap
            ) else 0.0
            # Prefer a symbol declaration when it is as relevant as a usage
            # line: the declaration gives the agent a stable navigation anchor.
            declaration_match = _DECLARATION.match(line)
            # Class declarations are strong navigation anchors when a query
            # combines a type name with methods defined on that type.
            declaration_boost = 0.0
            if declaration_match:
                declaration_boost = 6.0 if declaration_match["kind"] in _TYPE_KINDS else 2.0
                # Asking for a name should lead to where it is defined.
                if declaration_match["name"].casefold() == query.strip().casefold():
                    declaration_boost += 10.0
            score = (
                matched_weight + phrase_boost + identifier_boost
                + path_boost + declaration_boost
            )
            line_hits.append((score, number))

        if not line_hits:
            continue
        line_hits.sort(key=lambda item: (-item[0], item[1]))
        best_score, best_line = line_hits[0]
        candidates.append({
            "path": relative,
            "score": round(best_score, 3),
            "matched_terms": sorted(matched_terms),
            "match_count": len(line_hits),
            "snippet": _snippet(lines, best_line),
        })

    candidates.sort(key=lambda item: (-item["score"], item["path"], item["snippet"]["match_line"]))
    results = candidates[:max_results]
    return {
        "query": query,
        "results": results,
        "summary": {
            "result_count": len(results),
            "files_with_matches": len(candidates),
            "files_scanned": scanned_files,
            "workspace_files_visited": visited_files,
            "bytes_scanned": scanned_bytes,
            "skipped_large_files": skipped_large,
            "skipped_non_utf8_files": skipped_binary,
            "scan_truncated": truncated_scan,
            "ranking": "deterministic lexical relevance; not semantic embeddings",
        },
        "notice": (
            "Search is bounded and may be incomplete."
            if truncated_scan or skipped_large or skipped_binary
            else "Search completed within configured bounds."
        ),
    }
