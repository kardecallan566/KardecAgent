"""Completion rules that keep small models honest about testing."""
from __future__ import annotations

import os
import re
from pathlib import PurePosixPath

# Rust is left out on purpose: its unit tests usually live inside the source file.
_CODE = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".cs"}
_BEHAVIOR_TASK = re.compile(
    r"\b(adicion\w*|implement\w*|crie|criar|corri[gj]\w*|add|create|fix|feature|funcionalidade)\b",
    re.IGNORECASE,
)


def is_test_path(path: str) -> bool:
    item = PurePosixPath(path.replace("\\", "/"))
    name = item.name.lower()
    return (
        any(part.lower() in {"test", "tests", "__tests__"} for part in item.parts[:-1])
        or name.startswith("test_")
        or item.stem.lower().endswith(("_test", ".test", ".spec", "tests"))
    )


def needs_test(task: str, changed_paths: list[str], commands: dict, planned_paths: list[str] = ()) -> bool:
    """True when behavior changed in a testable project but no test was touched.

    By default this applies only if the approved plan already includes a test file,
    so the model is never pushed outside its approved scope.
    KARDECAGENT_REQUIRE_TESTS=strict always applies it; 0 turns it off.
    """
    mode = os.getenv("KARDECAGENT_REQUIRE_TESTS", "plan").strip().lower()
    if mode in {"0", "false", "no"}:
        return False
    if mode != "strict" and not any(is_test_path(path) for path in planned_paths):
        return False
    if not commands.get("test") or not _BEHAVIOR_TASK.search(task):
        return False
    code = [path for path in changed_paths if PurePosixPath(path).suffix.lower() in _CODE]
    return bool(code) and not any(is_test_path(path) for path in changed_paths)


def failed_checks_only(verification: dict) -> dict:
    """The part of a verification report a model needs in order to fix the failure."""
    failed = []
    for check in verification.get("checks", []):
        if check.get("status") != "failed":
            continue
        item = {key: check[key] for key in ("kind", "command", "summary") if check.get(key)}
        if check.get("errors"):
            item["errors"] = [str(error)[:400] for error in check["errors"][:8]]
        if check.get("output_tail"):
            item["output_tail"] = str(check["output_tail"])[-1500:]
        if check.get("files"):
            item["files"] = [f for f in check["files"] if f.get("status") == "failed"][:5]
        failed.append(item)
    report = {"verified": False, "failed_checks": failed}
    errors = (verification.get("project_qa") or {}).get("errors")
    if errors:
        report["project_qa_errors"] = errors[:8]
    return report
