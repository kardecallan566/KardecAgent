from pathlib import Path
from types import SimpleNamespace

import pytest

from kardecagent.agent.executor import AgentExecutor
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.project.planning_impact import analyze_plan_impact


def _write(root: Path, relative: str, content: str = "VALUE = 1\n") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _plan(*paths: str) -> ExecutionPlan:
    return ExecutionPlan(
        summary="Update " + " and ".join(paths),
        steps=["Inspect " + ", ".join(paths), "Modify " + ", ".join(paths)],
        validation=["Run tests"],
    )


def test_planned_paths_include_new_files_and_existing_targets(tmp_path):
    _write(tmp_path, "src/existing.py")
    plan = _plan("src/existing.py", "src/new_module.py")

    report = analyze_plan_impact(tmp_path, plan)

    assert report["planned_paths"] == ["src/existing.py", "src/new_module.py"]
    assert report["proposed_files"] == ["src/existing.py"]


def test_write_inside_approved_plan_scope_is_allowed(tmp_path):
    _write(tmp_path, "src/core.py")
    plan = _plan("src/core.py")
    report = analyze_plan_impact(tmp_path, plan)
    plan = ExecutionPlan(
        summary=plan.summary, steps=plan.steps, validation=plan.validation,
        impact_analysis=report,
    )
    action = SimpleNamespace(tool="write_file", arguments={"path": "src/core.py"})

    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, action, plan) == []


def test_dependent_file_is_blocked_until_revised_plan_approval(tmp_path):
    _write(tmp_path, "src/core.py")
    _write(tmp_path, "src/consumer.py", "from src.core import VALUE\n")
    plan = _plan("src/core.py")
    report = analyze_plan_impact(tmp_path, plan)
    plan = ExecutionPlan(
        summary=plan.summary, steps=plan.steps, validation=plan.validation,
        impact_analysis=report,
    )
    action = SimpleNamespace(tool="append_file", arguments={"path": "src/consumer.py"})

    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, action, plan) == ["src/consumer.py"]
    assert "src/consumer.py" not in report["planned_paths"]
    assert "src/consumer.py" in [item["path"] for item in report["impacted_files"]]


def test_patch_with_any_out_of_scope_file_is_blocked(tmp_path):
    _write(tmp_path, "src/core.py")
    plan = _plan("src/core.py")
    plan = ExecutionPlan(
        summary=plan.summary, steps=plan.steps, validation=plan.validation,
        impact_analysis=analyze_plan_impact(tmp_path, plan),
    )
    patch = "--- a/src/core.py\n+++ b/src/core.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n--- a/src/other.py\n+++ b/src/other.py\n@@ -0,0 +1 @@\n+OTHER = 1\n"
    action = SimpleNamespace(tool="apply_patch", arguments={"patch": patch})

    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, action, plan) == ["src/other.py"]


def test_missing_or_empty_approved_scope_fails_closed(tmp_path):
    plan = ExecutionPlan(
        summary="Make a change",
        steps=["Implement the requested change"],
        validation=[],
        impact_analysis={"available": False, "planned_paths": []},
    )
    action = SimpleNamespace(tool="write_file", arguments={"path": "src/unknown.py"})

    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, action, plan) == ["src/unknown.py"]


def test_symlink_mutation_target_is_rejected(tmp_path):
    _write(tmp_path, "src/real.py")
    try:
        (tmp_path / "src/alias.py").symlink_to(tmp_path / "src/real.py")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
    plan = _plan("src/real.py", "src/alias.py")
    report = analyze_plan_impact(tmp_path, plan)
    plan = ExecutionPlan(
        summary=plan.summary, steps=plan.steps, validation=plan.validation,
        impact_analysis=report,
    )
    action = SimpleNamespace(tool="write_file", arguments={"path": "src/alias.py"})

    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, action, plan) == ["src/alias.py"]


def test_directory_creation_is_allowed_only_as_parent_of_an_approved_file(tmp_path):
    _write(tmp_path, "src/core.py")
    plan = _plan("src/core.py")
    plan = ExecutionPlan(
        summary=plan.summary, steps=plan.steps, validation=plan.validation,
        impact_analysis=analyze_plan_impact(tmp_path, plan),
    )
    allowed = SimpleNamespace(tool="create_directory", arguments={"path": "src"})
    unrelated = SimpleNamespace(tool="create_directory", arguments={"path": "docs"})

    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, allowed, plan) == []
    assert AgentExecutor._plan_mutation_scope_violations(tmp_path, unrelated, plan) == ["docs"]


def test_windows_style_plan_paths_are_normalized(tmp_path):
    _write(tmp_path, "src/core.py")
    plan = ExecutionPlan(
        summary="Update src\\\\core.py",
        steps=["Modify src\\\\core.py"],
        validation=[],
    )

    report = analyze_plan_impact(tmp_path, plan)

    assert report["planned_paths"] == ["src/core.py"]
