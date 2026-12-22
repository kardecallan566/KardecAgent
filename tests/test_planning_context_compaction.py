import json

import pytest

from kardecagent.agent.cognitive.planning_context import compact_planning_messages


def _messages():
    payload = {
        "task": "Implement the approved authentication feature",
        "project_brief": {"requirements": ["Keep the public API stable"]},
        "project_memory": {"requirements": ["Do not change the database schema"]},
        "active_editor": {"path": "src/app.py", "dirty": True, "content": "current selection"},
        "workspace_access": {"root": "/workspace", "tools": ["read_file", "write_file"]},
        "conversation_history": [{"role": "user", "content": "old context"} for _ in range(8)],
        "available_skills": [{"id": f"skill-{i}"} for i in range(20)],
        "project_files": [{"path": f"src/file_{i}.py"} for i in range(40)],
        "project_symbols": {f"symbol_{i}": {"path": "src/app.py"} for i in range(30)},
        "project_map": {
            "total_files": 100,
            "top_level_directories": ["src", "tests"],
            "extension_counts": {".py": 90},
            "directory_map": {"large": "tree"},
            "summary": "verbose map",
        },
    }
    return [
        {"role": "system", "content": "Never weaken safety or approval requirements."},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


@pytest.mark.parametrize("level", [1, 2, 3])
def test_progressive_compaction_preserves_task_and_canonical_context(level):
    original = _messages()
    compacted, report = compact_planning_messages(original, level=level)
    payload = json.loads(compacted[1]["content"])
    source = json.loads(original[1]["content"])

    assert payload["task"] == source["task"]
    assert payload["project_brief"] == source["project_brief"]
    assert payload["project_memory"] == source["project_memory"]
    assert payload["active_editor"] == source["active_editor"]
    assert payload["workspace_access"] == source["workspace_access"]
    assert compacted[0] == original[0]
    assert report["changed"] is True
    assert report["preserved_contract"] is True


def test_compaction_levels_are_increasingly_aggressive():
    source = _messages()
    level_one, _ = compact_planning_messages(source, level=1)
    level_two, _ = compact_planning_messages(source, level=2)
    level_three, _ = compact_planning_messages(source, level=3)

    sizes = [
        sum(len(item["content"]) for item in messages)
        for messages in (level_one, level_two, level_three)
    ]
    assert sizes[0] > sizes[1] > sizes[2]


def test_compaction_does_not_mutate_original_messages():
    source = _messages()
    snapshot = json.loads(source[1]["content"])

    compact_planning_messages(source, level=3)

    assert json.loads(source[1]["content"]) == snapshot


@pytest.mark.parametrize("level", [0, 4, True, "1"])
def test_compaction_rejects_invalid_levels(level):
    with pytest.raises(ValueError, match="level"):
        compact_planning_messages(_messages(), level=level)
