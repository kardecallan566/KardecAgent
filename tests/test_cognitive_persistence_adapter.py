from __future__ import annotations

import pytest

from kardecagent.agent.cognitive.contracts import GoalRequest, ResourceBudget, TaskAggregate
from kardecagent.agent.cognitive.persistence import CognitiveSnapshotError
from kardecagent.agent.cognitive.persistence_adapter import CognitivePersistenceAdapter
from kardecagent.agent.persistence import TaskJournal, TaskStore, task_id


def make_aggregate(root):
    goal = GoalRequest(goal="resume durable cognitive task", project_root=str(root))
    return TaskAggregate(
        task_id=task_id(goal.goal, root),
        goal=goal,
        project_root=str(root),
        status="running",
        resource_budget=ResourceBudget(max_iterations=8),
        active_plan_step=2,
    )


def test_checkpoint_and_restore_use_verified_journal_tail(tmp_path, monkeypatch):
    aggregate = make_aggregate(tmp_path)
    store = TaskStore(tmp_path)
    adapter = CognitivePersistenceAdapter(store)
    records = [
        {"sequence": 1, "task": aggregate.goal.goal, "checksum": "a" * 64},
        {"sequence": 2, "task": aggregate.goal.goal, "checksum": "b" * 64},
    ]
    calls = []

    def read_journal(journal):
        calls.append(journal.path)
        return records

    monkeypatch.setattr(TaskJournal, "read", read_journal)
    monkeypatch.setattr(
        "kardecagent.agent.cognitive.persistence_adapter.replay_journal_cursor",
        lambda _records: {"plan_step": 2, "subtask_id": None, "subtask_step": 1},
    )

    adapter.checkpoint(aggregate)
    restored = adapter.restore(aggregate.task_id, goal=aggregate.goal.goal)

    assert restored is not None
    assert restored[0].as_dict() == aggregate.as_dict()
    assert len(calls) == 2
    assert calls[0] == store.journal_path_for(aggregate.goal.goal)


def test_stale_projection_falls_back_to_authoritative_replay(tmp_path, monkeypatch):
    aggregate = make_aggregate(tmp_path)
    adapter = CognitivePersistenceAdapter(TaskStore(tmp_path))
    monkeypatch.setattr(TaskJournal, "read", lambda _journal: [{"task": aggregate.goal.goal}])
    monkeypatch.setattr(
        "kardecagent.agent.cognitive.persistence_adapter.replay_journal_cursor",
        lambda _records: {"plan_step": 2, "subtask_id": None, "subtask_step": 1},
    )
    adapter.checkpoint(aggregate)

    monkeypatch.setattr(
        TaskJournal,
        "read",
        lambda _journal: [{"task": aggregate.goal.goal}, {"task": aggregate.goal.goal}],
    )
    assert adapter.restore(aggregate.task_id, goal=aggregate.goal.goal) is None


def test_adapter_rejects_cross_project_aggregate(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    aggregate = make_aggregate(other)
    adapter = CognitivePersistenceAdapter(TaskStore(tmp_path))

    with pytest.raises(CognitiveSnapshotError, match="identity"):
        adapter.checkpoint(aggregate)


def test_adapter_rejects_journal_task_mismatch(tmp_path, monkeypatch):
    aggregate = make_aggregate(tmp_path)
    adapter = CognitivePersistenceAdapter(TaskStore(tmp_path))
    monkeypatch.setattr(TaskJournal, "read", lambda _journal: [{"task": "different task"}])

    with pytest.raises(CognitiveSnapshotError, match="different task"):
        adapter.checkpoint(aggregate)


def test_restart_uses_existing_journal_cursor_without_replaying_completed_step(tmp_path):
    from kardecagent.agent.state import TaskState

    aggregate = make_aggregate(tmp_path)
    store = TaskStore(tmp_path)
    journal = TaskJournal(store.journal_path_for(aggregate.goal.goal))
    state = TaskState(task=aggregate.goal.goal, project_root=str(tmp_path))
    state.record("plan_step_started", "Started approved step 1.", step=1)
    state.record("plan_step_completed", "Completed approved step 1.", step=1)
    sequence, _checksum = journal.append_events(state)
    assert sequence == 2

    first_process = CognitivePersistenceAdapter(store)
    first_process.checkpoint(aggregate)

    # Simulate process restart: only durable TaskJournal and snapshot survive.
    restarted_process = CognitivePersistenceAdapter(TaskStore(tmp_path))
    restored = restarted_process.restore(aggregate.task_id, goal=aggregate.goal.goal)
    assert restored is not None
    restored_aggregate, _decisions = restored
    assert restored_aggregate.active_plan_step == 2

    # A later durable event advances the journal. The old cognitive projection
    # is now a cache miss; it cannot rewind execution to the earlier cursor.
    state.record("plan_step_started", "Started approved step 2.", step=2)
    journal.append_events(state)
    assert restarted_process.restore(
        aggregate.task_id, goal=aggregate.goal.goal
    ) is None

    durable_events = journal.read()
    assert [item["event"]["event_type"] for item in durable_events] == [
        "plan_step_started",
        "plan_step_completed",
        "plan_step_started",
    ]
    assert durable_events[1]["event"]["data"]["step"] == 1


def test_checkpoint_rejects_projection_cursor_ahead_of_journal(tmp_path):
    from kardecagent.agent.state import TaskState

    aggregate = make_aggregate(tmp_path)
    store = TaskStore(tmp_path)
    journal = TaskJournal(store.journal_path_for(aggregate.goal.goal))
    state = TaskState(task=aggregate.goal.goal, project_root=str(tmp_path))
    state.record("plan_step_started", "Only step 1 is durably started.", step=1)
    journal.append_events(state)

    with pytest.raises(CognitiveSnapshotError, match="plan cursor"):
        CognitivePersistenceAdapter(store).checkpoint(aggregate)
