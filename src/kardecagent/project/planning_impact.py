from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .impact_analysis import JS_EXTENSIONS, analyze_project_impact

_PLAN_PATH = re.compile(
    r"(?<![\w])((?:[\w.-]+[/\\])*[\w.-]+\.(?:py|pyi|ts|tsx|js|jsx|mts|cts|mjs|cjs))(?![\w])",
    re.IGNORECASE,
)
_SUPPORTED = {".py", *JS_EXTENSIONS}
MAX_PLAN_FILES = 20


def analyze_plan_impact(project_root: str | Path, plan: Any) -> dict[str, Any] | None:
    """Analyze existing plan targets before approval without granting edit scope."""
    root = Path(project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project_root must be a directory.")

    text_parts = [getattr(plan, "summary", "")]
    text_parts.extend(getattr(plan, "steps", []) or [])
    operation = getattr(plan, "deterministic_operation", None)
    if isinstance(operation, dict):
        text_parts.append(operation.get("path", ""))
        files = operation.get("files", [])
        for item in files if isinstance(files, list) else []:
            if isinstance(item, dict):
                text_parts.append(item.get("path", ""))

    candidates: list[str] = []
    for value in text_parts:
        if not isinstance(value, str):
            continue
        for match in _PLAN_PATH.finditer(value):
            raw = match.group(1).replace("\\", "/")
            relative = Path(raw)
            if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
                continue
            if relative.suffix.lower() not in _SUPPORTED:
                continue
            current = root
            unsafe = False
            for part in relative.parts:
                current = current / part
                if current.is_symlink():
                    unsafe = True
                    break
            if unsafe:
                continue
            try:
                resolved = (root / relative).resolve(strict=True)
                resolved.relative_to(root)
            except (OSError, ValueError):
                continue
            if not resolved.is_file():
                continue
            normalized = resolved.relative_to(root).as_posix()
            if normalized not in candidates:
                candidates.append(normalized)
            if len(candidates) >= MAX_PLAN_FILES:
                break
        if len(candidates) >= MAX_PLAN_FILES:
            break

    if not candidates:
        return {
            "available": False,
            "complete": False,
            "analysis": "plan_path_extraction",
            "read_only": True,
            "executed_project_code": False,
            "proposed_files": [],
            "changed_files": [],
            "impacted_files": [],
            "summary": {"direct": 0, "transitive": 0, "total": 0, "diagnostics": 1},
            "diagnostics": [{
                "reason": "no_existing_supported_plan_paths",
                "detail": "No existing regular Python or JavaScript/TypeScript file could be safely extracted from the proposed plan.",
            }],
            "limitations": ["Dependency coverage is unavailable; the original approval scope remains unchanged."],
            "approval_scope_expanded": False,
        }

    report = analyze_project_impact(root, candidates)
    report["planning_phase"] = True
    report["approval_scope_expanded"] = False
    report["proposed_files"] = candidates
    report["scope_policy"] = (
        "Impacted dependents are recommendations only. They are not approved targets; "
        "adding any dependent file requires a revised plan and a new explicit user approval."
    )
    report["candidate_files_truncated"] = len(candidates) >= MAX_PLAN_FILES
    # Keep approval payloads and task journals compact while preserving exact
    # aggregate counts and an explicit indication that displayed evidence is capped.
    for field in ("impacted_files", "diagnostics"):
        values = report.get(field, [])
        if isinstance(values, list):
            report[field] = values[:100]
            report[f"{field}_truncated"] = len(values) > 100
    return report
