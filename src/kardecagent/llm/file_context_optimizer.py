from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any


DEFAULT_INLINE_CHAR_LIMIT = 6_000
DEFAULT_EXCERPT_LINES = 5


class FileContextOptimizer:
    """Keep large file reads useful for small-context models without hiding truncation."""

    @staticmethod
    def _python_outline(source: str) -> tuple[list[str], list[dict[str, Any]]]:
        if len(source) > 2_000_000:
            return FileContextOptimizer._generic_outline(source)
        try:
            tree = ast.parse(source)
        except (SyntaxError, MemoryError, RecursionError):
            return [], []
        imports: list[str] = []
        symbols: list[dict[str, Any]] = []
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                imports.append(ast.get_source_segment(source, node) or "")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.append({
                    "name": node.name,
                    "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                    "signature": (source.splitlines()[node.lineno - 1].strip()
                                  if node.lineno <= len(source.splitlines()) else node.name),
                })
                if isinstance(node, ast.ClassDef):
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            symbols.append({
                                "name": f"{node.name}.{child.name}",
                                "kind": "method",
                                "start_line": child.lineno,
                                "end_line": getattr(child, "end_lineno", child.lineno),
                                "signature": source.splitlines()[child.lineno - 1].strip(),
                            })
        return imports[:40], symbols[:160]

    @staticmethod
    def _generic_outline(source: str) -> tuple[list[str], list[dict[str, Any]]]:
        imports: list[str] = []
        symbols: list[dict[str, Any]] = []
        lines = source.splitlines()
        declaration = re.compile(
            r"^\s*(?:export\s+)?(?:async\s+)?"
            r"(?:function|class|interface|type|enum|def)\s+([A-Za-z_$][\w$]*)|"
            r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=",
        )
        for index, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith(("import ", "from ", "#include ", "require(")):
                if len(imports) < 40:
                    imports.append(stripped[:240])
            match = declaration.match(line)
            if match and len(symbols) < 160:
                symbols.append({
                    "name": match.group(1) or match.group(2),
                    "kind": "declaration",
                    "start_line": index,
                    "end_line": None,
                    "signature": stripped[:240],
                })
        return imports, symbols

    @classmethod
    def read(
        cls,
        path: str,
        content: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        symbol: str | None = None,
        max_inline_chars: int = DEFAULT_INLINE_CHAR_LIMIT,
    ) -> str:
        if not isinstance(content, str):
            raise TypeError("file content must be text")
        lines = content.splitlines()
        total_lines = len(lines)

        if start_line is not None or end_line is not None:
            first = 1 if start_line is None else start_line
            last = min(total_lines, first + 119) if end_line is None else end_line
            if (isinstance(first, bool) or isinstance(last, bool)
                    or not isinstance(first, int) or not isinstance(last, int)
                    or first < 1 or last < first):
                raise ValueError("read_file line range must be positive and ordered")
            selected = lines[first - 1:last]
            return (
                f"[{path}: linhas {first}-{min(last, total_lines)} de {total_lines}]\n"
                + "\n".join(selected)
            )

        if symbol:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("symbol must be a non-empty string")
            imports, declarations = cls._python_outline(content) if Path(path).suffix.lower() in {".py", ".pyi"} else cls._generic_outline(content)
            target = next((item for item in declarations if item["name"] == symbol), None)
            if target is None:
                matches = [i for i, line in enumerate(lines, 1) if symbol in line]
                if not matches:
                    return json.dumps({
                        "path": path, "symbol": symbol, "found": False,
                        "total_lines": total_lines,
                    }, ensure_ascii=False)
                first = max(1, matches[0] - DEFAULT_EXCERPT_LINES)
                last = min(total_lines, matches[0] + DEFAULT_EXCERPT_LINES)
            else:
                first = max(1, target["start_line"] - 2)
                last = min(total_lines, (target.get("end_line") or target["start_line"] + 80) + 2)
                if last - first > 120:
                    last = first + 119
            return (
                f"[{path}: símbolo {symbol}, linhas {first}-{last} de {total_lines}]\n"
                + "\n".join(lines[first - 1:last])
            )

        if len(content) <= max_inline_chars:
            return content

        suffix = Path(path).suffix.lower()
        imports, symbols = (
            cls._python_outline(content)
            if suffix in {".py", ".pyi"}
            else cls._generic_outline(content)
        )
        excerpt_ranges: list[tuple[int, int]] = []
        if total_lines:
            excerpt_ranges.append((1, min(total_lines, 35)))
        for item in symbols[:24]:
            first = max(1, int(item["start_line"]) - 2)
            last = min(total_lines, first + DEFAULT_EXCERPT_LINES - 1)
            if all(last < old_first or first > old_last for old_first, old_last in excerpt_ranges):
                excerpt_ranges.append((first, last))
        excerpts = [
            {
                "start_line": first,
                "end_line": last,
                "content": "\n".join(lines[first - 1:last]),
            }
            for first, last in excerpt_ranges[:25]
        ]
        result = {
            "kind": "large_file_outline",
            "path": path,
            "total_lines": total_lines,
            "total_characters": len(content),
            "returned_full_content": False,
            "truncated": True,
            "imports": imports,
            "symbols": symbols,
            "excerpts": excerpts,
            "next_steps": [
                "Use read_file with start_line and end_line to inspect a specific section.",
                "Use read_file with symbol to inspect one function, class, or declaration.",
                "Use search_files to locate a term before requesting a narrow line range.",
            ],
            "notice": "This is a structural overview, not the complete file. Do not infer omitted implementation details.",
        }
        return json.dumps(result, ensure_ascii=False)
