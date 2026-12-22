from pathlib import Path
from types import SimpleNamespace

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.specialist_handoff import SpecialistHandoff
from kardecagent.agent.state import TaskState, TaskStatus


def handoff():
    return SpecialistHandoff(
        handoff_id="handoff-abc",
        parent_task="Implement feature",
        subtask_id="subtask-abc",
        role="developer",
        objective="Implement the API module",
        approved_plan_steps=(1, 3),
        allowed_paths=("src/api.py",),
    )


def parent_plan():
    return ExecutionPlan(
        summary="Parent implementation plan",
        steps=["Inspect API contract", "Review tests", "Implement API module"],
        validation=["Run focused tests"],
        completion_criteria=["API behavior matches contract"],
    )


def make_loop(monkeypatch, *, evidence=True):
    loop = AgentLoop.__new__(AgentLoop)
    loop.settings = SimpleNamespace(max_iterations=20)
    captured = {}

    def execute_approved_plan(
        root, task, plan, state, **kwargs
    ):
        captured.update(root=root, task=task, plan=plan, kwargs=kwargs)
        state.transition(TaskStatus.VERIFYING, reason="Subtask verification")
        state.transition(TaskStatus.VERIFIED, reason="Subtask verified")
        state.transition(TaskStatus.COMPLETED, reason="Subtask completed")
        state.record(
            "completed",
            "Subtask completed with evidence.",
            criteria_evidence=["focused tests passed"] if evidence else [],
        )
        return state

    loop.execute_approved_plan = execute_approved_plan
    return loop, captured


def test_agent_loop_adapter_uses_existing_approved_plan_executor():
    loop, captured = make_loop(None)
    parent_state = TaskState("Implement feature", "/tmp/project")
    parent_state.transition(TaskStatus.RUNNING, reason="Approved parent task is active")
    result = loop.execute_specialist_handoff(
        Path("/tmp/project"),
        parent_plan(),
        parent_state,
        handoff(),
        max_iterations=8,
    )

    assert result.status == "completed"
    assert result.evidence == ("focused tests passed",)
    assert captured["plan"].steps == ["Inspect API contract", "Implement API module"]
    assert captured["kwargs"]["allowed_scope"] == ("src/api.py",)
    assert captured["kwargs"]["allow_plan_changes"] is False
    assert captured["kwargs"]["context"]["subtask_id"] == "subtask-abc"
    assert captured["kwargs"]["max_iterations"] == 8
    assert any(event.event_type == "specialist_subtask_finished" for event in parent_state.events)


def test_agent_loop_adapter_does_not_report_completion_without_evidence():
    loop, _ = make_loop(None, evidence=False)
    result = loop.execute_specialist_handoff(
        Path("/tmp/project"),
        parent_plan(),
        active_parent_state(),
        handoff(),
    )

    assert result.status == "blocked"
    assert result.evidence == ()



def active_parent_state():
    state = TaskState("Implement feature", "/tmp/project")
    state.transition(TaskStatus.RUNNING, reason="Approved parent task is active")
    return state


def test_agent_loop_adapter_rejects_cross_task_or_workspace_handoffs():
    loop, _ = make_loop(None)
    parent = active_parent_state()
    from dataclasses import replace
    import pytest

    with pytest.raises(ValueError, match="parent task identity"):
        loop.execute_specialist_handoff(
            Path("/tmp/project"), parent_plan(), parent,
            replace(handoff(), parent_task="Different task"),
        )
    with pytest.raises(ValueError, match="project root"):
        loop.execute_specialist_handoff(
            Path("/tmp/other"), parent_plan(), parent, handoff(),
        )


def test_agent_loop_adapter_maps_step_numbers_and_structured_criteria_evidence():
    loop = AgentLoop.__new__(AgentLoop)
    loop.settings = SimpleNamespace(max_iterations=20)

    def execute_approved_plan(root, task, plan, state, **kwargs):
        state.record("plan_step_completed", "Step 2 finished", step=2, evidence="Implemented")
        state.transition(TaskStatus.VERIFYING, reason="Verify")
        state.transition(TaskStatus.VERIFIED, reason="Verified")
        state.transition(TaskStatus.COMPLETED, reason="Done")
        state.record(
            "completed",
            "Completed with structured evidence.",
            criteria_evidence=[{"criterion": "API behavior matches contract", "evidence": "Tests passed"}],
        )
        return state

    loop.execute_approved_plan = execute_approved_plan
    parent = active_parent_state()
    result = loop.execute_specialist_handoff(
        Path("/tmp/project"),
        parent_plan(),
        parent,
        handoff(),
    )

    assert result.status == "completed"
    assert result.evidence == ("Tests passed",)
    forwarded_step = next(e for e in parent.events if e.event_type == "plan_step_completed")
    assert forwarded_step.data["step"] == 3
    finished = next(e for e in parent.events if e.event_type == "specialist_subtask_finished")
    assert finished.data["criteria_evidence"] == [
        {"criterion": "API behavior matches contract", "evidence": "Tests passed"}
    ]
