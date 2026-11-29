from types import SimpleNamespace

from kardecagent.agent.execution_report import build_execution_report
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.state import TaskState, TaskStatus


def test_execution_report_reconciles_plan_artifacts_verification_and_review(tmp_path):
    plan = ExecutionPlan(
        "Implement feature",
        ["Create module", "Run tests"],
        ["pytest"],
        [],
        ["module works"],
    )
    state = TaskState("implement feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record(
        "plan_step_completed",
        "Created module.",
        step=1,
        evidence="src/feature.py was written and read back.",
    )
    state.record(
        "file_change",
        "File created.",
        files=[{"path": "src/feature.py", "change_kind": "created", "sha256_after": "abc"}],
    )
    state.record(
        "verification",
        "Checks completed.",
        verification={"verified": True, "checks": [{"kind": "test", "passed": True}]},
    )
    state.record(
        "independent_review",
        "Review passed.",
        review={"status": "pass", "summary": "All criteria satisfied.", "findings": []},
    )
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    board = SimpleNamespace(completed=True, as_dict=lambda: {"completed": True, "subtasks": []})

    report = build_execution_report(
        "implement feature",
        plan,
        state,
        board=board,
    )

    assert report["schema_version"] == 1
    assert report["status"] == "completed"
    assert report["changed_files"] == [
        {"path": "src/feature.py", "change_kind": "created", "sha256_after": "abc"}
    ]
    assert report["verification"]["verified"] is True
    assert report["independent_review"]["status"] == "pass"
    assert report["reconciliation"]["completion_consistent"] is True
    assert report["reconciliation"]["completed_step_events"] == 1
    assert report["subtask_board"]["completed"] is True


def test_execution_report_does_not_claim_success_without_verification(tmp_path):
    plan = ExecutionPlan("Inspect", ["Read file"], [], [], ["contents understood"])
    state = TaskState("inspect", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record(
        "verification",
        "Verification failed.",
        verification={"verified": False, "checks": []},
    )

    report = build_execution_report("inspect", plan, state)

    assert report["status"] == "running"
    assert report["reconciliation"]["verification_passed"] is False
    assert report["reconciliation"]["completion_consistent"] is True


def test_completed_report_without_independent_review_is_inconsistent(tmp_path):
    plan = ExecutionPlan("Implement", ["Create module"], [], [], ["module exists"])
    state = TaskState("implement", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record(
        "verification",
        "Verification passed.",
        verification={"verified": True, "checks": []},
    )
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)

    report = build_execution_report("implement", plan, state)

    assert report["reconciliation"]["completion_consistent"] is False
