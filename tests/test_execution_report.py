from types import SimpleNamespace

from kardecagent.agent.execution_report import build_execution_report
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.state import TaskState, TaskStatus


def _completed_state(tmp_path):
    plan = ExecutionPlan(
        "Implement feature",
        ["Create module", "Run tests"],
        ["pytest"],
        [],
        ["module works", "tests pass"],
    )
    state = TaskState("implement feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("plan_step_completed", "Created module.", step=1, evidence="src/feature.py written and read back")
    state.record("plan_step_completed", "Tests passed.", step=2, evidence="pytest: 8 passed")
    state.record("file_change", "File created.", files=[
        {"path": "src/feature.py", "change_kind": "created", "sha256_after": "abc"}
    ])
    state.record("verification", "Checks completed.", verification={
        "verified": True, "checks": [{"kind": "test", "passed": True}]
    })
    state.record("independent_review", "Review passed.", review={
        "status": "pass", "summary": "All criteria satisfied.", "findings": []
    })
    state.record("completed", "Task completed.", criteria_evidence=[
        {"criterion": "module works", "evidence": "Read-back confirmed expected API"},
        {"criterion": "tests pass", "evidence": "pytest exited 0: 8 passed"},
    ])
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    board = SimpleNamespace(completed=True, as_dict=lambda: {"completed": True, "subtasks": []})
    return plan, state, board


def test_execution_report_reconciles_plan_artifacts_verification_and_review(tmp_path):
    plan, state, board = _completed_state(tmp_path)
    report = build_execution_report("implement feature", plan, state, board=board)

    assert report["schema_version"] == 2
    assert report["status"] == "completed"
    assert report["changed_files"] == [
        {"path": "src/feature.py", "change_kind": "created", "sha256_after": "abc"}
    ]
    assert report["verification"]["verified"] is True
    assert report["independent_review"]["status"] == "pass"
    assert report["reconciliation"]["completion_consistent"] is True
    assert report["reconciliation"]["blocking_reasons"] == []
    assert report["reconciliation"]["completed_step_numbers"] == [1, 2]
    assert report["subtask_board"]["completed"] is True


def test_completed_report_blocks_missing_plan_step_and_criterion_evidence(tmp_path):
    plan, state, board = _completed_state(tmp_path)
    state.events = [
        event for event in state.events
        if not (event.event_type == "plan_step_completed" and event.data.get("step") == 2)
    ]
    state.events = [
        event for event in state.events
        if not (event.event_type == "completed")
    ]
    state.record("completed", "Task completed.", criteria_evidence=[
        {"criterion": "module works", "evidence": "Read-back confirmed expected API"}
    ])

    report = build_execution_report("implement feature", plan, state, board=board)
    reconciliation = report["reconciliation"]

    assert reconciliation["completion_consistent"] is False
    assert "plan_steps_missing_completion_events" in reconciliation["blocking_reasons"]
    assert "completion_criteria_missing_or_ambiguous_evidence" in reconciliation["blocking_reasons"]


def test_completed_report_requires_independent_review_and_verification(tmp_path):
    plan, state, board = _completed_state(tmp_path)
    state.events = [event for event in state.events if event.event_type != "independent_review"]
    state.events = [event for event in state.events if event.event_type != "verification"]

    report = build_execution_report("implement feature", plan, state, board=board)

    assert report["reconciliation"]["completion_consistent"] is False
    assert "verification_not_passed" in report["reconciliation"]["blocking_reasons"]
    assert "independent_review_not_passed" in report["reconciliation"]["blocking_reasons"]


def test_non_completed_report_is_diagnostic_not_a_success_claim(tmp_path):
    plan = ExecutionPlan("Inspect", ["Read file"], [], [], ["contents understood"])
    state = TaskState("inspect", str(tmp_path))
    state.transition(TaskStatus.RUNNING)

    report = build_execution_report("inspect", plan, state)

    assert report["status"] == "running"
    assert report["reconciliation"]["completion_consistent"] is True
    assert report["reconciliation"]["verification_passed"] is None
    assert report["reconciliation"]["blocking_reasons"] == []


def test_completed_report_detects_workspace_file_changed_after_journal(tmp_path):
    plan, state, board = _completed_state(tmp_path)
    path = tmp_path / "src" / "feature.py"
    path.parent.mkdir()
    path.write_text("tampered after verification", encoding="utf-8")
    import hashlib
    expected = hashlib.sha256(b"approved content").hexdigest()
    state.record("integrity_change", "Audited file state.", changes=[{
        "path": "src/feature.py", "exists_after": True, "sha256_after": expected,
    }])
    report = build_execution_report("implement feature", plan, state, board=board, workspace_root=tmp_path)
    assert report["workspace_reconciliation"]["verified"] is False
    assert report["reconciliation"]["completion_consistent"] is False
    assert "workspace_state_mismatch" in report["reconciliation"]["blocking_reasons"]


def test_completed_report_blocks_unverifiable_workspace_paths(tmp_path):
    plan, state, board = _completed_state(tmp_path)
    state.record("file_change", "Change without integrity fingerprint.", files=[
        {"path": "src/untracked.py", "change_kind": "created"}
    ])
    report = build_execution_report("implement feature", plan, state, board=board, workspace_root=tmp_path)
    assert report["workspace_reconciliation"]["verified"] is False
    assert "workspace_fingerprint_missing" in report["reconciliation"]["blocking_reasons"]


def test_workspace_reconciliation_rejects_path_escape(tmp_path):
    plan, state, board = _completed_state(tmp_path)
    state.record("integrity_change", "Malicious path.", changes=[{
        "path": "../outside.txt", "exists_after": True, "sha256_after": "irrelevant",
    }])
    report = build_execution_report("implement feature", plan, state, board=board, workspace_root=tmp_path)
    assert report["workspace_reconciliation"]["verified"] is False
    assert "workspace_path_unverifiable" in report["reconciliation"]["blocking_reasons"]


def test_completed_report_aggregates_subtask_evidence_from_parent_journal(tmp_path):
    plan, state, _ = _completed_state(tmp_path)
    board_data = {
        "completed": True,
        "subtasks": [{"id": "unit-a", "title": "Implement unit A", "status": "completed",
                      "plan_steps": [1], "evidence": ["unit A tests passed"]}],
    }
    state.record("subtask_completed", "Subtask completed.", subtask_id="unit-a",
                 plan_steps=[1], evidence=["unit A tests passed"])
    board = SimpleNamespace(completed=True, as_dict=lambda: board_data)
    report = build_execution_report("implement feature", plan, state, board=board)
    assert report["subtask_evidence"]["consistent"] is True
    assert report["subtask_evidence"]["items"][0]["journal_event_present"] is True
    assert report["subtask_evidence"]["items"][0]["board_evidence_matches_journal"] is True


def test_completed_report_blocks_subtask_without_durable_matching_evidence(tmp_path):
    plan, state, _ = _completed_state(tmp_path)
    board_data = {
        "completed": True,
        "subtasks": [{"id": "unit-a", "title": "Implement unit A", "status": "completed",
                      "plan_steps": [1], "evidence": ["claimed success"]}],
    }
    board = SimpleNamespace(completed=True, as_dict=lambda: board_data)
    report = build_execution_report("implement feature", plan, state, board=board)
    assert report["subtask_evidence"]["consistent"] is False
    assert report["reconciliation"]["completion_consistent"] is False
    assert "subtask_evidence_missing_or_inconsistent" in report["reconciliation"]["blocking_reasons"]
