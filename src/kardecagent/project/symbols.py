from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .context import iter_project_files


_SYMBOL_INDEX_VERSION = 1
_SYMBOL_INDEX_FILENAME = "symbol-index.json"
MAX_SYMBOL_SOURCE_BYTES = 512 * 1024
MAX_REFERENCES_PER_FILE = 1000
_SUPPORTED_SUFFIXES = {".py", ".pyi"}
_QUERY_TOKEN = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{1,}")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_cache(path: Path, root: Path) -> dict | None:
    if path.parent.is_symlink() or path.is_symlink():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != _SYMBOL_INDEX_VERSION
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
    if not isinstance(supplied, str) or supplied != _digest(canonical.encode("utf-8")):
        return None
    return payload["files"]


def _persist_cache(path: Path, root: Path, files: dict[str, dict]) -> bool:
    payload = {"version": _SYMBOL_INDEX_VERSION, "root": str(root), "files": files}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["checksum"] = _digest(canonical.encode("utf-8"))
    temporary_name = None
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.resolve().relative_to(root)
        except ValueError:
            return False
        fd, temporary_name = tempfile.mkstemp(
            prefix=_SYMBOL_INDEX_FILENAME + ".", suffix=".tmp", dir=path.parent
        )
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except OSError:
        return False
    finally:
        if temporary_name and os.path.exists(temporary_name):
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
    return True


class _PythonSymbolVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.scope: list[str] = []
        self.scope_kinds: list[str] = []
        self.definitions: list[dict] = []
        self.imports: list[dict] = []
        self.references: list[dict] = []

    def _definition(self, node: ast.AST, kind: str, name: str) -> None:
        qualified_name = ".".join([*self.scope, name])
        args = getattr(node, "args", None)
        signature = None
        if args is not None:
            positional = [arg.arg for arg in [*args.posonlyargs, *args.args]]
            if args.vararg:
                positional.append("*" + args.vararg.arg)
            positional.extend(arg.arg for arg in args.kwonlyargs)
            if args.kwarg:
                positional.append("**" + args.kwarg.arg)
            signature = f"{name}({', '.join(positional)})"
        self.definitions.append({
            "name": name,
            "qualified_name": qualified_name,
            "kind": kind,
            "line": int(getattr(node, "lineno", 1)),
            "end_line": int(getattr(node, "end_lineno", getattr(node, "lineno", 1))),
            "signature": signature,
        })
        self.scope.append(name)
        self.scope_kinds.append(kind)
        for child in node.body:
            self.visit(child)
        self.scope_kinds.pop()
        self.scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._definition(node, "class", node.name)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        kind = "method" if self.scope_kinds and self.scope_kinds[-1] == "class" else "function"
        self._definition(node, kind, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        kind = "async_method" if self.scope_kinds and self.scope_kinds[-1] == "class" else "async_function"
        self._definition(node, kind, node.name)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append({
                "module": alias.name,
                "name": alias.asname or alias.name.split(".")[0],
                "line": node.lineno,
                "kind": "import",
            })

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        for alias in node.names:
            self.imports.append({
                "module": module,
                "name": alias.name,
                "line": node.lineno,
                "kind": "from_import",
            })

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and len(self.references) < MAX_REFERENCES_PER_FILE:
            self.references.append({"name": node.id, "line": node.lineno})

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if len(self.references) < MAX_REFERENCES_PER_FILE:
            self.references.append({"name": node.attr, "line": node.lineno})
        self.generic_visit(node)


def _parse_python(path: Path, relative: str, data: bytes, digest: str) -> dict:
    base = {
        "sha256": digest,
        "size_bytes": len(data),
        "language": "python",
    }
    if len(data) > MAX_SYMBOL_SOURCE_BYTES:
        return {**base, "status": "skipped_large", "definitions": [], "imports": [], "references": []}
    try:
        source = data.decode("utf-8")
    except UnicodeDecodeError:
        return {**base, "status": "unreadable_encoding", "definitions": [], "imports": [], "references": []}
    try:
        tree = ast.parse(source, filename=relative)
    except SyntaxError as exc:
        return {
            **base,
            "status": "syntax_error",
            "error_line": int(exc.lineno or 1),
            "definitions": [],
            "imports": [],
            "references": [],
        }
    visitor = _PythonSymbolVisitor()
    visitor.visit(tree)
    return {
        **base,
        "status": "indexed",
        "definitions": sorted(visitor.definitions, key=lambda item: (item["line"], item["qualified_name"])),
        "imports": sorted(visitor.imports, key=lambda item: (item["line"], item["module"], item["name"])),
        "references": sorted(visitor.references, key=lambda item: (item["line"], item["name"])),
    }


def _module_candidates(files: dict[str, dict]) -> dict[str, str]:
    modules: dict[str, str] = {}
    for relative, record in files.items():
        if record.get("status") not in {"indexed", "syntax_error"}:
            continue
        path = Path(relative)
        if path.name == "__init__.py":
            module = ".".join(path.parent.parts)
        else:
            module = ".".join((*path.parent.parts, path.stem))
        if module:
            modules[module] = relative
    return modules


def _attach_dependencies(files: dict[str, dict]) -> None:
    modules = _module_candidates(files)
    for relative, record in files.items():
        dependencies = set()
        source_path = Path(relative)
        package_parts = list(source_path.parent.parts)
        if source_path.name == "__init__.py":
            package_parts = list(source_path.parent.parts)
        for imported in record.get("imports", []):
            raw_module = imported["module"]
            if raw_module.startswith("."):
                level = len(raw_module) - len(raw_module.lstrip("."))
                suffix = raw_module[level:]
                base = package_parts[: max(0, len(package_parts) - level + 1)]
                module = ".".join([*base, *([suffix] if suffix else [])]).strip(".")
            else:
                module = raw_module
            while module:
                target = modules.get(module)
                if target and target != relative:
                    dependencies.add(target)
                    break
                module = module.rpartition(".")[0]
        record["dependencies"] = sorted(dependencies)


def build_symbol_index(
    root: Path,
    *,
    query: str = "",
    limit: int = 40,
    force: bool = False,
) -> dict:
    """Incrementally index Python definitions, imports and lexical references.

    Parsing uses Python's AST only: project code is never imported or executed.
    Source text is not persisted; the cache stores fingerprints and bounded
    symbol metadata with source line locations.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    if not isinstance(query, str):
        raise ValueError("query must be a string")

    root = root.resolve()
    cache_path = root / ".kardecagent" / _SYMBOL_INDEX_FILENAME
    previous = {} if force else (_load_cache(cache_path, root) or {})
    files: dict[str, dict] = {}
    indexed = 0
    reused = 0
    skipped = 0
    syntax_errors = 0
    unreadable = 0
    changed = 0

    for path in iter_project_files(root):
        if path.suffix.casefold() not in _SUPPORTED_SUFFIXES or path.is_symlink():
            continue
        relative = path.relative_to(root).as_posix()
        try:
            stat_before = path.stat()
        except OSError:
            unreadable += 1
            continue
        old = previous.get(relative)
        stat_signature = [
            int(stat_before.st_size),
            int(stat_before.st_mtime_ns),
            int(stat_before.st_ctime_ns),
        ]
        if stat_before.st_size > MAX_SYMBOL_SOURCE_BYTES:
            if (
                not force
                and isinstance(old, dict)
                and old.get("status") == "skipped_large"
                and old.get("stat_signature") == stat_signature
            ):
                record = old
                reused += 1
            else:
                record = {
                    "sha256": None,
                    "size_bytes": int(stat_before.st_size),
                    "stat_signature": stat_signature,
                    "language": "python",
                    "status": "skipped_large",
                    "definitions": [],
                    "imports": [],
                    "references": [],
                }
                changed += 1
            files[relative] = record
            skipped += 1
            continue
        try:
            data = path.read_bytes()
            stat_after = path.stat()
        except OSError:
            unreadable += 1
            continue
        if (
            stat_before.st_size != stat_after.st_size
            or stat_before.st_mtime_ns != stat_after.st_mtime_ns
            or len(data) != stat_after.st_size
        ):
            unreadable += 1
            continue
        digest = _digest(data)
        if (
            not force
            and isinstance(old, dict)
            and old.get("sha256") == digest
            and old.get("size_bytes") == len(data)
            and old.get("language") == "python"
        ):
            record = old
            reused += 1
        else:
            record = _parse_python(path, relative, data, digest)
            changed += 1
        files[relative] = record
        if record.get("status") == "indexed":
            indexed += 1
        elif record.get("status") == "syntax_error":
            syntax_errors += 1
        else:
            skipped += 1

    removed = max(0, len(previous) - len(files))
    _attach_dependencies(files)
    persisted = _persist_cache(cache_path, root, files)
    symbols = []
    for relative, record in files.items():
        for definition in record.get("definitions", []):
            symbols.append({
                "path": relative,
                **definition,
                "dependencies": record.get("dependencies", []),
            })

    terms = {token.casefold() for token in _QUERY_TOKEN.findall(query)}
    if terms:
        def score(item: dict) -> tuple[int, str, int, str]:
            searchable = {
                item["name"].casefold(),
                item["qualified_name"].casefold(),
                item["path"].casefold(),
                *(part.casefold() for part in item.get("dependencies", [])),
            }
            overlap = sum(
                1 for term in terms
                if any(term == value or term in value for value in searchable)
            )
            return (-overlap, item["path"], item["line"], item["qualified_name"])
        symbols.sort(key=score)
        symbols = [item for item in symbols if score(item)[0] < 0]
    else:
        symbols.sort(key=lambda item: (item["path"], item["line"], item["qualified_name"]))

    symbol_count = len(symbols)
    selected_symbols = symbols[:limit]
    selected_names = {item["name"] for item in selected_symbols}
    references = []
    if selected_names:
        for relative, record in files.items():
            for reference in record.get("references", []):
                if reference["name"] in selected_names:
                    references.append({
                        "name": reference["name"],
                        "path": relative,
                        "line": reference["line"],
                    })
    references.sort(key=lambda item: (item["name"], item["path"], item["line"]))
    return {
        "total_python_files": len(files),
        "indexed_files": indexed,
        "reused_files": reused,
        "changed_files": changed,
        "removed_files": removed,
        "syntax_error_files": syntax_errors,
        "skipped_files": skipped,
        "unreadable_files": unreadable,
        "persisted": persisted,
        "symbol_count": symbol_count,
        "symbols": selected_symbols,
        "references": references[: max(0, limit * 4)],
        "truncated": symbol_count > len(selected_symbols),
    }
