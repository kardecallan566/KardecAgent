from __future__ import annotations

from kardecagent.agent.cognitive.progress import ProgressEvaluator
from kardecagent.agent.state import TaskState, TaskStatus


def test_progress_evaluator_uses_observed_plan_and_subtask_events(tmp_path):
    state = TaskState("Implement feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("plan_approved", "Plan approved.", plan={"steps": ["inspect", "implement", "test"]})
    state.record("plan_step_completed", "Inspection complete.", step=1)
    state.record("plan_step_completed", "Implementation complete.", step=2)
    state.record("subtask_completed", "First subtask complete.", subtask_id="s1")
    state.record("subtask_execution_finished", "Subtasks done.", board={
        "subtasks": {"s1": {"status": "completed"}, "s2": {"status": "pending"}}
    })

    progress = ProgressEvaluator().evaluate(state)

    assert progress.completed_plan_steps == (1, 2)
    assert progress.total_plan_steps == 3
    assert progress.completed_subtasks == ("s1",)
    assert progress.total_subtasks == 2
    assert progress.progress_fraction == 0.5
    assert progress.active_plan_step == state.active_plan_step


def test_progress_evaluator_does_not_invent_unknown_totals(tmp_path):
    state = TaskState("Investigate issue", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    progress = ProgressEvaluator().evaluate(state)

    assert progress.total_plan_steps is None
    assert progress.total_subtasks is None
    assert progress.progress_fraction is None
