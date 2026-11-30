from pathlib import Path

import pytest

from kardecagent.project.context import project_index, project_inventory


def _write(root: Path, relative: str, content: str = "x") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_inventory_prioritizes_project_manifests_and_task_relevant_paths(tmp_path):
    _write(tmp_path, "z_misc/notes.txt")
    _write(tmp_path, "src/billing/invoice_service.py")
    _write(tmp_path, "src/accounts/user_service.py")
    _write(tmp_path, "pyproject.toml")
    _write(tmp_path, "README.md")

    inventory = project_inventory(
        tmp_path, task="fix billing invoice service", limit=3
    )

    assert inventory["total_files"] == 5
    assert inventory["included_files"] == 3
    assert inventory["truncated"] is True
    assert "pyproject.toml" in inventory["files"]
    assert "src/billing/invoice_service.py" in inventory["files"]
    assert inventory["top_level_directories"] == ["src", "z_misc"]
    assert inventory["extension_counts"][".py"] == 2


def test_inventory_reports_complete_small_project(tmp_path):
    _write(tmp_path, "src/main.py")
    _write(tmp_path, "tests/test_main.py")

    inventory = project_inventory(tmp_path, limit=10)

    assert inventory["total_files"] == 2
    assert inventory["included_files"] == 2
    assert inventory["truncated"] is False
    assert set(inventory["files"]) == {"src/main.py", "tests/test_main.py"}


def test_inventory_omits_generated_and_internal_directories(tmp_path):
    _write(tmp_path, "src/main.py")
    _write(tmp_path, "node_modules/pkg/index.js")
    _write(tmp_path, ".kardecagent/project-memory.json")
    _write(tmp_path, ".venv/lib/site.py")

    inventory = project_inventory(tmp_path)

    assert inventory["total_files"] == 1
    assert inventory["files"] == ["src/main.py"]


def test_inventory_zero_limit_still_reports_workspace_size(tmp_path):
    _write(tmp_path, "a.py")
    _write(tmp_path, "b.py")

    inventory = project_inventory(tmp_path, limit=0)

    assert inventory["total_files"] == 2
    assert inventory["included_files"] == 0
    assert inventory["truncated"] is True
    assert inventory["files"] == []


@pytest.mark.parametrize("limit", [-1, 1.5, True])
def test_inventory_rejects_invalid_limits(tmp_path, limit):
    with pytest.raises(ValueError):
        project_inventory(tmp_path, limit=limit)



def test_agent_context_exposes_compact_map_and_reuses_inventory(tmp_path, monkeypatch):
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.config import Settings
    import kardecagent.agent.loop as loop_module

    _write(tmp_path, "pyproject.toml")
    _write(tmp_path, "src/main.py")
    inventory = project_inventory(tmp_path, task="inspect main", limit=10)

    def unexpected_rescan(*args, **kwargs):
        raise AssertionError("provided inventory should be reused")

    monkeypatch.setattr(loop_module, "project_inventory", unexpected_rescan)
    context = AgentLoop(object(), Settings())._build_context(
        tmp_path,
        "inspect main",
        project_inventory_data=inventory,
    )

    assert context["project_files"] == inventory["files"]
    assert context["project_map"]["total_files"] == 2
    assert context["project_map"]["included_files"] == 2
    assert "files" not in context["project_map"]


def test_project_index_builds_hierarchy_and_reuses_unchanged_fingerprints(tmp_path):
    _write(tmp_path, "src/core.py", "CORE = 1")
    _write(tmp_path, "src/agent/loop.py", "LOOP = 1")
    _write(tmp_path, "tests/test_core.py", "def test_core(): pass")

    first = project_index(tmp_path)
    assert first["total_files"] == 3
    assert first["cache"]["hashed_files"] == 3
    assert first["cache"]["persisted"] is True
    assert first["files"]["src/core.py"]["sha256"]
    src_node = next(item for item in first["directory_map"] if item["path"] == "src")
    assert src_node["file_count"] == 2
    assert src_node["direct_file_count"] == 1
    assert src_node["parent"] is None
    agent_node = next(item for item in first["directory_map"] if item["path"] == "src/agent")
    assert agent_node["parent"] == "src"
    assert agent_node["file_count"] == 1

    second = project_index(tmp_path)
    assert second["cache"]["cache_hit"] is True
    assert second["cache"]["reused_files"] == 3
    assert second["cache"]["hashed_files"] == 0

    _write(tmp_path, "src/core.py", "CORE = 2 with changed size")
    third = project_index(tmp_path)
    assert third["cache"]["hashed_files"] == 1
    assert third["cache"]["reused_files"] == 2
    assert third["files"]["src/core.py"]["sha256"] != first["files"]["src/core.py"]["sha256"]


def test_project_index_removes_deleted_files_and_recovers_corrupt_cache(tmp_path):
    import json

    _write(tmp_path, "src/keep.py", "KEEP = 1")
    _write(tmp_path, "src/remove.py", "REMOVE = 1")
    first = project_index(tmp_path)
    (tmp_path / "src" / "remove.py").unlink()

    second = project_index(tmp_path)
    assert second["total_files"] == 1
    assert second["cache"]["removed_files"] == 1
    assert "src/remove.py" not in second["files"]

    cache_path = tmp_path / ".kardecagent" / "project-index.json"
    cache_payload = json.loads(cache_path.read_text(encoding="utf-8"))
    cache_payload["files"]["src/keep.py"]["sha256"] = "0" * 64
    cache_path.write_text(json.dumps(cache_payload), encoding="utf-8")
    rebuilt = project_index(tmp_path)
    assert rebuilt["cache"]["hashed_files"] == 1
    assert rebuilt["cache"]["persisted"] is True


def test_project_inventory_exposes_bounded_hierarchical_map(tmp_path):
    _write(tmp_path, "src/agent/loop.py")
    _write(tmp_path, "src/agent/context.py")
    _write(tmp_path, "src/project/index.py")
    _write(tmp_path, "tests/test_index.py")

    inventory = project_inventory(tmp_path, task="agent context", limit=2)

    assert inventory["included_files"] == 2
    assert inventory["total_files"] == 4
    assert len(inventory["directory_map"]) <= 12
    assert inventory["index_cache"]["hashed_files"] == 4
    assert any(item["path"] == "src/agent" and item["parent"] == "src" for item in inventory["directory_map"])


def test_project_index_uses_stat_only_for_large_files_and_reuses_them(tmp_path, monkeypatch):
    import kardecagent.project.context as context_module

    monkeypatch.setattr(context_module, "MAX_INDEX_HASH_BYTES", 4)
    _write(tmp_path, "assets/large.bin", "0123456789")

    first = project_index(tmp_path)
    record = first["files"]["assets/large.bin"]
    assert record["sha256"] is None
    assert record["fingerprint_status"] == "stat_only"
    assert first["cache"]["stat_only_files"] == 1

    second = project_index(tmp_path)
    assert second["cache"]["cache_hit"] is True
    assert second["cache"]["reused_files"] == 1
    assert second["cache"]["hashed_files"] == 0


def test_project_index_cache_write_failure_does_not_block_inventory(tmp_path, monkeypatch):
    import kardecagent.project.context as context_module

    _write(tmp_path, "src/main.py", "print('ok')")
    monkeypatch.setattr(context_module, "_persist_index_cache", lambda *args, **kwargs: False)

    index = project_index(tmp_path)

    assert index["total_files"] == 1
    assert index["files"]["src/main.py"]["fingerprint_status"] == "sha256"
    assert index["cache"]["persisted"] is False


def test_project_file_walk_is_sorted_and_does_not_follow_symlink_directories(tmp_path):
    from kardecagent.project.context import iter_project_files

    _write(tmp_path, "src/z.py")
    _write(tmp_path, "src/a.py")
    external = tmp_path / ".cache" / "external"
    _write(external, "outside.py")
    link = tmp_path / "linked"
    try:
        link.symlink_to(external, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are unavailable in this environment")

    paths = [path.relative_to(tmp_path).as_posix() for path in iter_project_files(tmp_path)]
    assert paths == ["src/a.py", "src/z.py"]


def test_project_index_does_not_write_cache_through_internal_directory_symlink(tmp_path):
    _write(tmp_path, "src/main.py")
    external = tmp_path / "external-cache"
    external.mkdir()
    internal = tmp_path / ".kardecagent"
    try:
        internal.symlink_to(external, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are unavailable in this environment")

    index = project_index(tmp_path)

    assert index["total_files"] == 1
    assert index["cache"]["persisted"] is False
    assert not (external / "project-index.json").exists()
