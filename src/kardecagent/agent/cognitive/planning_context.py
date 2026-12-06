"""Progressive, task-preserving compaction for planning requests."""
from __future__ import annotations

import copy
import json
from typing import Any


def compact_planning_messages(
    messages: list[dict[str, Any]], *, level: int
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Remove optional planning metadata in stages while preserving task contracts.

    The user request, project brief, project memory, active editor, workspace
    policy, and system instructions are never removed. Each level is cumulative.
    """
    if isinstance(level, bool) or not isinstance(level, int) or level not in {1, 2, 3}:
        raise ValueError("level must be 1, 2, or 3")
    result = copy.deepcopy(messages)
    removed: dict[str, int] = {}
    before_chars = sum(len(str(item.get("content", ""))) for item in result)

    for message in result:
        if message.get("role") != "user" or not isinstance(message.get("content"), str):
            continue
        try:
            payload = json.loads(message["content"])
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue

        def note(key: str, count: int = 1) -> None:
            if count > 0:
                removed[key] = removed.get(key, 0) + count

        history = payload.get("conversation_history")
        if isinstance(history, list):
            keep = 2 if level == 1 else 0
            retained = history[-keep:] if keep else []
            note("conversation_history", len(history) - len(retained))
            payload["conversation_history"] = retained
            if level == 1:
                for entry in retained:
                    if isinstance(entry, dict) and isinstance(entry.get("content"), str):
                        text = entry["content"]
                        if len(text) > 1200:
                            entry["content"] = text[-1200:]
                            note("conversation_history_chars", len(text) - 1200)

        skills = payload.get("available_skills")
        if isinstance(skills, list):
            limit = 8 if level == 1 else 3 if level == 2 else 0
            retained = skills[:limit]
            note("available_skills", len(skills) - len(retained))
            payload["available_skills"] = retained

        files = payload.get("project_files")
        if isinstance(files, list):
            limit = 24 if level == 1 else 10 if level == 2 else 4
            retained = files[:limit]
            note("project_files", len(files) - len(retained))
            payload["project_files"] = retained

        symbols = payload.get("project_symbols")
        if isinstance(symbols, dict):
            limit = 24 if level == 1 else 8 if level == 2 else 0
            keys = list(symbols)[:limit]
            note("project_symbols", len(symbols) - len(keys))
            payload["project_symbols"] = {key: symbols[key] for key in keys}
        elif isinstance(symbols, list):
            limit = 24 if level == 1 else 8 if level == 2 else 0
            note("project_symbols", len(symbols) - min(len(symbols), limit))
            payload["project_symbols"] = symbols[:limit]

        project_map = payload.get("project_map")
        if isinstance(project_map, dict):
            if level == 1:
                for key in ("directory_map", "file_tree", "directories"):
                    if key in project_map:
                        project_map.pop(key)
                        note("project_map." + key)
            else:
                keep_keys = {"total_files", "top_level_directories", "extension_counts"}
                for key in list(project_map):
                    if key not in keep_keys:
                        project_map.pop(key)
                        note("project_map." + key)

        message["content"] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    after_chars = sum(len(str(item.get("content", ""))) for item in result)
    return result, {
        "level": level,
        "before_chars": before_chars,
        "after_chars": after_chars,
        "removed": removed,
        "changed": bool(removed),
        "preserved_contract": True,
    }
