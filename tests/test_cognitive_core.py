from __future__ import annotations

from pathlib import Path

import pytest

from kardecagent.agent.cognitive import (
    CognitiveCore,
    CompletionVerifier,
    DecisionAction,
    DecisionEngine,
    GoalManager,
    ResourceBudget,
)
from kardecagent.agent.state import TaskState, TaskStatus


def _verified_state(root: Path) -> TaskState:
    state = TaskState("Implement feature", str(root))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    state.record("verification", "Unit and integration checks passed.", verification={
        "verified": True,
        "summary": {"available": 2, "passed": 2, "failed": 0},
        "checks": [
            {"kind": "unit", "available": True, "passed": True, "status": "passed"},
            {"kind": "integration", "available": True, "passed": True, "status": "passed"},
        ],
    })
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    return state


def test_goal_manager_normalizes_root_and_builds_aggregate(tmp_path):
    manager = GoalManager()
    request = manager.create_request("  Implement feature  ", tmp_path)
    state = _verified_state(tmp_path)
    aggregate = manager.aggregate_from_state(
        request, state, resource_budget=ResourceBudget(max_iterations=12)
    )
    assert request.goal == "Implement feature"
    assert request.project_root == str(tmp_path.resolve())
    assert aggregate.status == "completed"
    assert aggregate.resource_budget.max_iterations == 12
    assert aggregate.revision == len(state.events)


def test_goal_manager_rejects_missing_project_directory(tmp_path):
    with pytest.raises(ValueError, match="existing directory"):
        GoalManager().create_request("Do work", tmp_path / "missing")


def test_goal_manager_rejects_scalar_constraints(tmp_path):
    with pytest.raises(ValueError, match="constraints must be a list or tuple"):
        GoalManager().create_request("Do work", tmp_path, constraints="not a list")


def test_completion_verifier_accepts_verified_completed_state(tmp_path):
    result = CompletionVerifier().verify(_verified_state(tmp_path))
    assert result["verified"] is True
    assert result["failed_checks"] == 0


def test_completion_verifier_rejects_completed_without_verification(tmp_path):
    state = TaskState("Implement feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    result = CompletionVerifier().verify(state)
    assert result["verified"] is False
    assert "no structured verification" in result["reason"]


def test_completion_verifier_rejects_failed_checks_even_if_status_claims_pass(tmp_path):
    state = _verified_state(tmp_path)
    state.record("verification", "A later check failed.", verification={
        "verified": True,
        "summary": {"available": 1, "passed": 0, "failed": 1},
        "checks": [{"kind": "unit", "available": True, "passed": False, "status": "failed"}],
    })
    result = CompletionVerifier().verify(state)
    assert result["verified"] is False
    assert (
        "after the verified lifecycle" in result["reason"]
        or "latest verification" in result["reason"]
        or "contain failures" in result["reason"]
    )


def test_decision_engine_does_not_finish_on_status_alone(tmp_path):
    state = TaskState("Implement feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    decision, verification = DecisionEngine().decide(state)
    assert decision.action is DecisionAction.INVESTIGATE
    assert verification["verified"] is False


def test_decision_engine_emits_finish_only_with_independent_evidence(tmp_path):
    decision, verification = DecisionEngine().decide(_verified_state(tmp_path))
    assert decision.action is DecisionAction.FINISH
    assert verification["verified"] is True


def test_decision_engine_can_request_bounded_decomposition(tmp_path):
    state = TaskState("Implement a complex feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    decision, _ = DecisionEngine().decide(state, needs_decomposition=True)
    assert decision.action is DecisionAction.DECOMPOSE


def test_decision_engine_routes_failures_to_bounded_recovery(tmp_path):
    state = TaskState("Implement feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.FAILED)
    decision, _ = DecisionEngine().decide(state)
    assert decision.action is DecisionAction.RECOVER


class FakeRunner:
    def __init__(self, status="completed"):
        self.status = status
        self.calls = []

    def run(self, project_root, task, **options):
        self.calls.append((project_root, task, options))
        if self.status == "completed":
            return _verified_state(project_root)
        state = TaskState(task, str(project_root))
        state.transition(TaskStatus.RUNNING)
        state.transition(TaskStatus.FAILED)
        return state


def test_cognitive_core_runs_through_single_legacy_adapter(tmp_path):
    runner = FakeRunner()
    core = CognitiveCore(runner)
    approval_callback = lambda request: False
    result = core.run(
        tmp_path, "Implement feature", constraints=("stay in scope",),
        model_switch_approval_callback=approval_callback,
    )
    assert len(runner.calls) == 1
    assert runner.calls[0][2]["model_switch_approval_callback"] is approval_callback
    assert result.completed is True
    assert result.next_action is DecisionAction.FINISH
    assert result.progress.status == "completed"
    assert result.aggregate.goal.goal == "Implement feature"


def test_cognitive_core_preserves_failure_and_returns_recovery_decision(tmp_path):
    result = CognitiveCore(FakeRunner("failed")).run(tmp_path, "Implement feature")
    assert result.state.status is TaskStatus.FAILED
    assert result.completed is False
    assert result.next_action is DecisionAction.RECOVER
