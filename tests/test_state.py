import pytest

from kardecagent.agent.state import TaskState, TaskStatus


def test_event():
    state = TaskState("test", ".")
    state.transition(TaskStatus.RUNNING, reason="start")
    state.record("test", "hello", value=1)
    assert state.events[-1].data["value"] == 1


def test_valid_execution_recovery_transition_path():
    state = TaskState("test", ".")
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.MAX_ITERATIONS)
    state.transition(TaskStatus.RECOVERING)
    state.transition(TaskStatus.RESUMING)
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    assert state.status is TaskStatus.COMPLETED


def test_invalid_transition_is_rejected():
    state = TaskState("test", ".")
    with pytest.raises(ValueError, match="invalid task status transition"):
        state.transition(TaskStatus.COMPLETED)


def test_completed_is_terminal():
    state = TaskState("test", ".")
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    state.transition(TaskStatus.VERIFIED)
    state.transition(TaskStatus.COMPLETED)
    assert not state.can_transition(TaskStatus.RUNNING)
    with pytest.raises(ValueError, match="invalid task status transition"):
        state.transition(TaskStatus.RUNNING)


def test_status_transition_is_audited():
    state = TaskState("test", ".")
    state.transition(TaskStatus.RUNNING, reason="started")
    event = state.events[-1]
    assert event.event_type == "status_changed"
    assert event.data["from_status"] == "pending"
    assert event.data["to_status"] == "running"



def test_events_have_monotonic_sequences():
    state = TaskState("test", ".")
    state.transition(TaskStatus.RUNNING)
    state.record("work", "done")
    state.transition(TaskStatus.VERIFYING)
    assert [event.sequence for event in state.events] == [1, 2, 3]


def test_execution_cursor_tracks_plan_and_subtask():
    state = TaskState("cursor", ".")
    state.transition(TaskStatus.RUNNING)
    state.record("plan_step_started", "step 2", step=2)
    state.record("subtask_started", "subtask 1", subtask_id="1")
    state.record("subtask_progress", "subtask step 2", subtask_id="1", plan_step=2)
    assert state.active_plan_step == 2
    assert state.active_subtask_id == "1"
    assert state.active_subtask_step == 2
    state.record("subtask_completed", "done", subtask_id="1")
    assert state.active_subtask_id is None
    assert state.active_subtask_step == 1



def test_parallel_subtask_progress_does_not_overwrite_other_resume_cursor():
    state = TaskState("parallel", "/tmp/project")
    state.record("subtask_started", "Started first", subtask_id="first", plan_steps=[1, 2])
    state.record("subtask_started", "Started second", subtask_id="second", plan_steps=[3, 4])

    state.record(
        "subtask_progress", "First advanced",
        subtask_id="first", plan_step=2, parent_plan_step=2,
    )

    assert state.active_subtask_id == "second"
    assert state.active_subtask_step == 1
    assert state.active_plan_step == 3

    state.record(
        "subtask_progress", "Second advanced",
        subtask_id="second", plan_step=2, parent_plan_step=4,
    )

    assert state.active_subtask_id == "second"
    assert state.active_subtask_step == 2
    assert state.active_plan_step == 4


def test_boolean_values_never_advance_execution_cursor():
    from kardecagent.agent.persistence import journal_cursor_from_event
    from kardecagent.agent.state import AgentEvent

    state = TaskState("strict-cursor", ".")
    state.record("plan_step_started", "invalid bool step", step=True)
    state.record("plan_step_completed", "invalid bool step", step=False)
    state.record(
        "subtask_started", "invalid bool subtask cursor",
        subtask_id="worker", plan_steps=[True],
    )
    state.record(
        "subtask_progress", "invalid bool progress",
        subtask_id="worker", plan_step=True, parent_plan_step=False,
    )
    assert state.active_plan_step == 1
    assert state.active_subtask_step == 1

    event = AgentEvent(
        iteration=1, event_type="plan_step_completed",
        message="invalid bool step", data={"step": True},
    )
    cursor = journal_cursor_from_event(
        event, current_plan_step=3,
        current_subtask_id=None, current_subtask_step=1,
    )
    assert cursor["plan_step"] == 3
