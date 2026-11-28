from pathlib import Path

import pytest

from kardecagent.project.context import project_inventory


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
