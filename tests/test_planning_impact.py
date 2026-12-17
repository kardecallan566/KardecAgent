from pathlib import Path

import pytest

from kardecagent.agent.plan import ExecutionPlan
from kardecagent.project.planning_impact import analyze_plan_impact


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_analyzes_existing_plan_targets_and_keeps_dependents_advisory(tmp_path):
    _write(tmp_path, "src/core.py", "VALUE = 1\n")
    _write(tmp_path, "src/service.py", "from src.core import VALUE\n")
    plan = ExecutionPlan(
        summary="Update src/core.py",
        steps=["Inspect src/core.py", "Change src/core.py and validate"],
        validation=["Run tests"],
    )

    report = analyze_plan_impact(tmp_path, plan)

    assert report is not None
    assert report["available"] is True
    assert report["proposed_files"] == ["src/core.py"]
    assert [item["path"] for item in report["impacted_files"]] == ["src/service.py"]
    assert report["approval_scope_expanded"] is False
    assert "new explicit user approval" in report["scope_policy"]


def test_unavailable_analysis_is_explicit_when_plan_has_no_existing_supported_file(tmp_path):
    plan = ExecutionPlan(
        summary="Create a new component",
        steps=["Create src/new_component.py"],
        validation=["Run tests"],
    )

    report = analyze_plan_impact(tmp_path, plan)

    assert report is not None
    assert report["available"] is False
    assert report["complete"] is False
    assert report["approval_scope_expanded"] is False
    assert report["diagnostics"][0]["reason"] == "no_existing_supported_plan_paths"


def test_rejects_symlinked_plan_targets(tmp_path):
    _write(tmp_path, "real.py", "VALUE = 1\n")
    try:
        (tmp_path / "linked.py").symlink_to(tmp_path / "real.py")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
    plan = ExecutionPlan(
        summary="Update linked.py",
        steps=["Edit linked.py"],
        validation=[],
    )

    report = analyze_plan_impact(tmp_path, plan)

    assert report is not None
    assert report["available"] is False
    assert report["proposed_files"] == []


def test_multiple_existing_files_are_analyzed_together(tmp_path):
    _write(tmp_path, "src/a.py", "A = 1\n")
    _write(tmp_path, "src/b.py", "B = 1\n")
    _write(tmp_path, "src/consumer.py", "from src.a import A\nfrom src.b import B\n")
    plan = ExecutionPlan(
        summary="Coordinate src/a.py and src/b.py",
        steps=["Update src/a.py", "Update src/b.py"],
        validation=[],
    )

    report = analyze_plan_impact(tmp_path, plan)

    assert report["proposed_files"] == ["src/a.py", "src/b.py"]
    assert [item["path"] for item in report["impacted_files"]] == ["src/consumer.py"]



def test_new_non_python_assets_are_included_in_explicit_plan_scope(tmp_path):
    plan = ExecutionPlan(
        summary="Create the page and its content",
        steps=["Create index.html and README.md, then add notes.txt"],
        validation=[],
    )

    report = analyze_plan_impact(tmp_path, plan)

    assert report is not None
    assert report["planned_paths"] == ["index.html", "README.md", "notes.txt"]
    assert report["proposed_files"] == []
    assert report["approval_scope_expanded"] is False
