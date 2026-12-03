from __future__ import annotations

import ast
import os
import re
from collections import deque
from pathlib import Path
from typing import Any

IGNORED_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "vendor",
    "dist", "build", "target", ".next", ".expo", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".cache",
    ".kardecagent", ".turbo",
}
MAX_PYTHON_FILES = 5000
MAX_SOURCE_BYTES = 2_000_000


def _safe_python_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name for name in directories
            if name not in IGNORED_DIRS and not (current_path / name).is_symlink()
        )
        for filename in sorted(filenames):
            path = current_path / filename
            if path.suffix == ".py" and not path.is_symlink():
                try:
                    if path.is_file() and path.stat().st_size <= MAX_SOURCE_BYTES:
                        found.append(path)
                except OSError:
                    continue
                if len(found) >= MAX_PYTHON_FILES:
                    return found
    return sorted(found)


def _module_name(root: Path, path: Path) -> str:
    relative = path.relative_to(root).with_suffix("")
    parts = list(relative.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package_name(root: Path, path: Path) -> str:
    relative = path.relative_to(root).with_suffix("")
    parts = list(relative.parts)
    if parts and parts[-1] == "__init__":
        return ".".join(parts[:-1])
    return ".".join(parts[:-1])


def _resolve_module(module: str, modules: dict[str, str]) -> str | None:
    if module in modules:
        return modules[module]
    return None


def _imports_for(path: Path, root: Path, modules: dict[str, str]) -> tuple[set[str], str | None]:
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return set(), f"source_unavailable: {type(exc).__name__}"
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return set(), f"syntax_error: line {exc.lineno or 0}: {exc.msg}"

    package = _package_name(root, path)
    dependencies: set[str] = set()
    for node in ast.walk(tree):
        candidates: list[str] = []
        if isinstance(node, ast.Import):
            candidates.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                package_parts = package.split(".") if package else []
                remove = max(node.level - 1, 0)
                if remove > len(package_parts):
                    continue
                prefix = package_parts[: len(package_parts) - remove]
                base = ".".join([*prefix, *([base] if base else [])])
            if base:
                candidates.append(base)
            for alias in node.names:
                if alias.name != "*":
                    candidates.append(".".join(part for part in (base, alias.name) if part))
        for candidate in candidates:
            resolved = _resolve_module(candidate, modules)
            if resolved:
                dependencies.add(resolved)
    return dependencies, None


def analyze_python_impact(
    project_root: str | Path,
    changed_paths: list[str],
) -> dict[str, Any]:
    """Find local Python import dependents using bounded, read-only AST analysis.

    No project code is imported or executed. Paths and dependency edges are
    restricted to regular Python files inside the supplied project root.
    """
    root = Path(project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project_root must be a directory.")
    if not isinstance(changed_paths, list) or not changed_paths:
        raise ValueError("changed_paths must contain at least one workspace-relative path.")

    normalized: list[Path] = []
    for raw in changed_paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Every changed path must be a non-empty string.")
        relative = Path(raw)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Changed path is outside the project root: {raw}")
        candidate = root / relative
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"Symlink paths are not supported: {raw}")
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Changed file is unavailable inside the project root: {raw}") from exc
        if not resolved.is_file() or resolved.suffix != ".py":
            raise ValueError(f"Impact analysis currently supports regular .py files only: {raw}")
        normalized.append(resolved)

    files = _safe_python_files(root)
    file_by_relative = {path.relative_to(root).as_posix(): path for path in files}
    modules: dict[str, str] = {}
    for path in files:
        module = _module_name(root, path)
        if module:
            modules[module] = path.relative_to(root).as_posix()

    reverse_graph: dict[str, set[str]] = {key: set() for key in file_by_relative}
    diagnostics: list[dict[str, str]] = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        dependencies, diagnostic = _imports_for(path, root, modules)
        if diagnostic:
            diagnostics.append({"path": relative, "reason": diagnostic})
        for dependency in dependencies:
            if dependency != relative:
                reverse_graph.setdefault(dependency, set()).add(relative)

    seeds = sorted({path.relative_to(root).as_posix() for path in normalized})
    queue = deque((seed, 0, [seed]) for seed in seeds)
    visited = set(seeds)
    impacted: list[dict[str, Any]] = []
    while queue:
        dependency, depth, chain = queue.popleft()
        for dependent in sorted(reverse_graph.get(dependency, set())):
            if dependent in visited:
                continue
            visited.add(dependent)
            next_chain = [*chain, dependent]
            impacted.append({
                "path": dependent,
                "depth": depth + 1,
                "reason": f"imports {' -> '.join(chain)}",
                "dependency_chain": next_chain,
                "confidence": "high",
                "evidence": "static_python_import",
            })
            queue.append((dependent, depth + 1, next_chain))

    impacted.sort(key=lambda item: (item["depth"], item["path"]))
    return {
        "available": True,
        "analysis": "python_ast_import_graph",
        "read_only": True,
        "executed_project_code": False,
        "root": ".",
        "changed_files": seeds,
        "files_scanned": len(files),
        "file_scan_truncated": len(files) >= MAX_PYTHON_FILES,
        "impacted_files": impacted,
        "summary": {
            "direct": sum(1 for item in impacted if item["depth"] == 1),
            "transitive": sum(1 for item in impacted if item["depth"] > 1),
            "total": len(impacted),
            "diagnostics": len(diagnostics),
        },
        "diagnostics": diagnostics,
        "limitations": [
            "Only statically resolvable local Python imports are included.",
            "Dynamic imports, reflection, plugin registries and runtime-generated references are not detected.",
            "The supplied project root is the analysis boundary.",
        ],
    }


JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")
MAX_JS_FILES = 5000
_IMPORT_PATTERNS = (
    re.compile(r"""\bimport\s+(?:[^;]*?\s+from\s+)?['"]([^'"]+)['"]"""),
    re.compile(r"""\bexport\s+(?:\*|\{[^}]*\})\s+from\s+['"]([^'"]+)['"]"""),
    re.compile(r"""\brequire\(\s*['"]([^'"]+)['"]\s*\)"""),
    re.compile(r"""\bimport\(\s*['"]([^'"]+)['"]\s*\)"""),
)


def _safe_js_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name for name in directories
            if name not in IGNORED_DIRS and not (current_path / name).is_symlink()
        )
        for filename in sorted(filenames):
            path = current_path / filename
            if path.suffix.lower() in JS_EXTENSIONS and not path.is_symlink():
                try:
                    if path.is_file() and path.stat().st_size <= MAX_SOURCE_BYTES:
                        found.append(path)
                except OSError:
                    continue
                if len(found) >= MAX_JS_FILES:
                    return found
    return sorted(found)


def _resolve_js_specifier(source: Path, specifier: str, root: Path, index: dict[str, str]) -> str | None:
    # Bare package imports and URL-like specifiers are deliberately outside
    # the local workspace dependency graph.
    if not specifier.startswith("."):
        return None
    base = (source.parent / specifier)
    candidates = [base]
    if not base.suffix:
        candidates.extend(base.with_suffix(ext) for ext in JS_EXTENSIONS)
        candidates.extend(base / ("index" + ext) for ext in JS_EXTENSIONS)
    for candidate in candidates:
        try:
            if candidate.is_symlink():
                continue
            resolved = candidate.resolve(strict=True)
            relative = resolved.relative_to(root).as_posix()
        except (OSError, ValueError):
            continue
        if relative in index:
            return relative
    return None


def _js_imports_for(path: Path, root: Path, index: dict[str, str]) -> tuple[set[str], str | None]:
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return set(), f"source_unavailable: {type(exc).__name__}"
    dependencies: set[str] = set()
    for pattern in _IMPORT_PATTERNS:
        for match in pattern.finditer(source):
            dependency = _resolve_js_specifier(path, match.group(1), root, index)
            if dependency:
                dependencies.add(dependency)
    return dependencies, None


def analyze_javascript_impact(
    project_root: str | Path,
    changed_paths: list[str],
) -> dict[str, Any]:
    """Analyze local JS/TS import dependents without executing project code."""
    root = Path(project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project_root must be a directory.")
    if not isinstance(changed_paths, list) or not changed_paths:
        raise ValueError("changed_paths must contain at least one workspace-relative path.")

    normalized: list[Path] = []
    for raw in changed_paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Every changed path must be a non-empty string.")
        relative = Path(raw)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Changed path is outside the project root: {raw}")
        candidate = root / relative
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"Symlink paths are not supported: {raw}")
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Changed file is unavailable inside the project root: {raw}") from exc
        if not resolved.is_file() or resolved.suffix.lower() not in JS_EXTENSIONS:
            raise ValueError(f"Impact analysis currently supports JS/TS files only: {raw}")
        normalized.append(resolved)

    files = _safe_js_files(root)
    index = {path.relative_to(root).as_posix(): path for path in files}
    reverse_graph: dict[str, set[str]] = {key: set() for key in index}
    diagnostics: list[dict[str, str]] = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        dependencies, diagnostic = _js_imports_for(path, root, index)
        if diagnostic:
            diagnostics.append({"path": relative, "reason": diagnostic})
        for dependency in dependencies:
            if dependency != relative:
                reverse_graph.setdefault(dependency, set()).add(relative)

    seeds = sorted({path.relative_to(root).as_posix() for path in normalized})
    queue = deque((seed, 0, [seed]) for seed in seeds)
    visited = set(seeds)
    impacted: list[dict[str, Any]] = []
    while queue:
        dependency, depth, chain = queue.popleft()
        for dependent in sorted(reverse_graph.get(dependency, set())):
            if dependent in visited:
                continue
            visited.add(dependent)
            next_chain = [*chain, dependent]
            impacted.append({
                "path": dependent,
                "depth": depth + 1,
                "reason": f"imports {' -> '.join(chain)}",
                "dependency_chain": next_chain,
                "confidence": "medium",
                "evidence": "static_javascript_import",
            })
            queue.append((dependent, depth + 1, next_chain))

    impacted.sort(key=lambda item: (item["depth"], item["path"]))
    return {
        "available": True,
        "analysis": "javascript_static_import_graph",
        "read_only": True,
        "executed_project_code": False,
        "root": ".",
        "changed_files": seeds,
        "files_scanned": len(files),
        "file_scan_truncated": len(files) >= MAX_JS_FILES,
        "impacted_files": impacted,
        "summary": {
            "direct": sum(1 for item in impacted if item["depth"] == 1),
            "transitive": sum(1 for item in impacted if item["depth"] > 1),
            "total": len(impacted),
            "diagnostics": len(diagnostics),
        },
        "diagnostics": diagnostics,
        "limitations": [
            "Only statically resolvable relative imports, re-exports, require() and literal import() are included.",
            "Bare package imports, tsconfig path aliases, computed imports and runtime-generated references are not resolved.",
            "The supplied project root is the analysis boundary.",
        ],
    }



def analyze_project_impact(
    project_root: str | Path,
    changed_paths: list[str],
) -> dict[str, Any]:
    """Dispatch bounded impact analysis for existing Python and JS/TS files.

    New/deleted/unsupported files are reported as skipped evidence. Existing
    symlinks and paths outside the workspace are rejected rather than followed.
    """
    root = Path(project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project_root must be a directory.")
    if not isinstance(changed_paths, list) or not changed_paths:
        raise ValueError("changed_paths must contain at least one workspace-relative path.")

    groups: dict[str, list[str]] = {"python": [], "javascript": []}
    diagnostics: list[dict[str, str]] = []
    normalized: list[str] = []
    for raw in changed_paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Every changed path must be a non-empty string.")
        relative = Path(raw)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Changed path is outside the project root: {raw}")
        candidate = root / relative
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"Symlink paths are not supported: {raw}")
        try:
            resolved = candidate.resolve(strict=False)
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Changed path is outside the project root: {raw}") from exc
        rel = resolved.relative_to(root).as_posix()
        normalized.append(rel)
        suffix = resolved.suffix.lower()
        # Report unsupported file types independently of whether the path
        # existed before the edit; this keeps diagnostics useful for new files.
        if suffix != ".py" and suffix not in JS_EXTENSIONS:
            diagnostics.append({"path": rel, "reason": "unsupported_language"})
            continue
        if not resolved.exists():
            diagnostics.append({"path": rel, "reason": "not_present_before_edit"})
            continue
        if not resolved.is_file():
            diagnostics.append({"path": rel, "reason": "not_a_regular_file"})
            continue
        if suffix == ".py":
            groups["python"].append(rel)
        else:
            groups["javascript"].append(rel)

    reports = []
    if groups["python"]:
        reports.append(analyze_python_impact(root, sorted(set(groups["python"]))))
    if groups["javascript"]:
        reports.append(analyze_javascript_impact(root, sorted(set(groups["javascript"]))))

    impacted_by_path: dict[str, dict[str, Any]] = {}
    for report in reports:
        language = "python" if report["analysis"] == "python_ast_import_graph" else "javascript"
        for item in report["impacted_files"]:
            current = impacted_by_path.setdefault(item["path"], {
                **item, "languages": [],
            })
            if language not in current["languages"]:
                current["languages"].append(language)
    impacted = sorted(
        impacted_by_path.values(),
        key=lambda item: (item["depth"], item["path"]),
    )
    analyzer_diagnostics = [
        {**item, "language": (
            "python" if report["analysis"] == "python_ast_import_graph" else "javascript"
        )}
        for report in reports for item in report["diagnostics"]
    ]
    all_diagnostics = diagnostics + analyzer_diagnostics
    scanned = sum(report["files_scanned"] for report in reports)
    truncated = any(report["file_scan_truncated"] for report in reports)
    return {
        "available": bool(reports),
        "complete": bool(reports) and not all_diagnostics and not truncated,
        "analysis": "multi_language_static_import_graph",
        "read_only": True,
        "executed_project_code": False,
        "root": ".",
        "changed_files": sorted(set(normalized)),
        "analyzed_changed_files": sorted(
            path for paths in groups.values() for path in set(paths)
        ),
        "files_scanned": scanned,
        "file_scan_truncated": truncated,
        "impacted_files": impacted,
        "summary": {
            "direct": sum(1 for item in impacted if item["depth"] == 1),
            "transitive": sum(1 for item in impacted if item["depth"] > 1),
            "total": len(impacted),
            "diagnostics": len(all_diagnostics),
            "skipped_changed_files": len(diagnostics),
        },
        "diagnostics": all_diagnostics,
        "languages": sorted(
            language for language, paths in groups.items() if paths
        ),
        "limitations": [
            "Only existing Python and JS/TS files are analyzed; newly created files have no pre-edit dependency graph.",
            "Cross-language imports, dynamic runtime references, reflection and generated references are not inferred.",
            "JavaScript/TypeScript analysis is lexical and may be incomplete for complex syntax.",
            "Incomplete analysis is evidence only and does not block an otherwise authorized edit.",
        ],
    }
