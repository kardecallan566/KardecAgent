from __future__ import annotations

import json

import pytest

from kardecagent.agent.cognitive.contracts import (
    DecisionAction,
    DecisionRecord,
    GoalRequest,
    ResourceBudget,
    TaskAggregate,
)
from kardecagent.agent.cognitive.persistence import (
    CognitiveSnapshotError,
    CognitiveSnapshotStore,
)
from kardecagent.agent.persistence import task_id


def make_aggregate(root):
    goal = GoalRequest(goal="implement durable resume", project_root=str(root))
    return TaskAggregate(
        task_id=task_id(goal.goal, root),
        goal=goal,
        project_root=str(root),
        status="running",
        resource_budget=ResourceBudget(max_iterations=12),
        active_plan_step=3,
        revision=7,
    )


def test_snapshot_round_trip_is_journal_aligned(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    decision = DecisionRecord(
        action=DecisionAction.EXECUTE,
        rationale="Continue the approved plan.",
        task_id=aggregate.task_id,
    )

    path = store.save(aggregate, decisions=[decision], journal_sequence=9)

    loaded = store.load(aggregate.task_id, journal_sequence=9)
    assert loaded is not None
    restored, decisions = loaded
    assert restored.as_dict() == aggregate.as_dict()
    assert [item.as_dict() for item in decisions] == [decision.as_dict()]
    assert path.is_file()


def test_stale_snapshot_is_cache_miss_not_authoritative_state(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    store.save(aggregate, journal_sequence=4)

    assert store.load(aggregate.task_id, journal_sequence=5) is None


def test_snapshot_rejects_regressing_journal_sequence(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    store.save(aggregate, journal_sequence=5)

    with pytest.raises(CognitiveSnapshotError, match="cannot move behind"):
        store.save(aggregate, journal_sequence=4)


def test_snapshot_rejects_tampering(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    path = store.save(aggregate, journal_sequence=2)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["aggregate"]["active_plan_step"] = 99
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(CognitiveSnapshotError, match="integrity"):
        store.load(aggregate.task_id, journal_sequence=2)


def test_same_sequence_is_idempotent_but_conflicts_are_rejected(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    path = store.save(aggregate, journal_sequence=3)

    assert store.save(aggregate, journal_sequence=3) == path

    changed = TaskAggregate(
        task_id=aggregate.task_id,
        goal=aggregate.goal,
        project_root=aggregate.project_root,
        status="running",
        active_plan_step=4,
        revision=8,
    )
    with pytest.raises(CognitiveSnapshotError, match="conflicting"):
        store.save(changed, journal_sequence=3)


def test_snapshot_rejects_other_project_identity(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    other_root = tmp_path / "other"
    other_root.mkdir()
    other_store = CognitiveSnapshotStore(other_root)

    with pytest.raises(CognitiveSnapshotError, match="does not match"):
        other_store.save(aggregate, journal_sequence=1)


def test_snapshot_ahead_of_journal_is_corruption_not_cache_miss(tmp_path):
    store = CognitiveSnapshotStore(tmp_path)
    aggregate = make_aggregate(tmp_path)
    store.save(aggregate, journal_sequence=6)

    with pytest.raises(CognitiveSnapshotError, match="ahead"):
        store.load(aggregate.task_id, journal_sequence=5)
