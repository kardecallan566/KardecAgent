from pathlib import Path

import pytest

from kardecagent.agent.persistence import TaskStore, PersistenceError, TaskJournal
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.state import TaskState, TaskStatus
from kardecagent.tasks import Subtask, SubtaskStatus, TaskBoard


def make_plan():
    return ExecutionPlan(
        "Persisted task", ["Implement", "Verify"], ["tests"],
        ["interruption"], ["implemented", "verified"],
    )


def test_task_store_round_trip(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("build feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.iteration = 4
    state.record("plan_created", "approved")
    board = TaskBoard()
    board.add(Subtask(
        "1", "Implementation", "Implement feature",
        scope=("src",), plan_steps=(1,), status=SubtaskStatus.COMPLETED,
        result="done", evidence=["test passed"], iterations=1, current_step=2,
    ))
    path = store.save(state, plan=make_plan(), board=board, approved=True)

    loaded_state, loaded_plan, loaded_board = store.load("build feature")

    assert path.is_file()
    assert loaded_state.task == state.task
    assert loaded_state.iteration == 4
    assert loaded_plan.summary == "Persisted task"
    assert loaded_board is not None
    assert loaded_board.get("1").status is SubtaskStatus.COMPLETED
    assert loaded_board.get("1").evidence == ["test passed"]
    assert loaded_board.get("1").current_step == 2


def test_running_subtask_is_reset_to_pending_on_resume(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("interrupted", str(tmp_path))
    board = TaskBoard()
    board.add(Subtask(
        "1", "Running", "Work", scope=("src",), plan_steps=(1,),
        status=SubtaskStatus.RUNNING, current_step=2,
    ))
    board.add(Subtask(
        "2", "Also running", "Parallel work", scope=("tests",), plan_steps=(2,),
        status=SubtaskStatus.RUNNING, current_step=3,
    ))
    store.save(state, plan=make_plan(), board=board, approved=True)

    _, _, loaded_board = store.load("interrupted")

    assert loaded_board is not None
    assert loaded_board.get("1").status is SubtaskStatus.PENDING
    assert loaded_board.get("1").current_step == 2
    assert loaded_board.get("2").status is SubtaskStatus.PENDING
    assert loaded_board.get("2").current_step == 3


def test_unapproved_task_cannot_resume(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("blocked", str(tmp_path))
    store.save(state, plan=make_plan(), approved=False)

    try:
        store.load("blocked")
    except PersistenceError as exc:
        assert "approved" in str(exc)
    else:
        raise AssertionError("expected PersistenceError")


def test_persisted_task_has_integrity_metadata(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("integrity", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    path = store.save(state, plan=make_plan(), approved=True)
    import json
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 2
    assert len(payload["integrity_sha256"]) == 64


def test_corrupt_current_task_recovers_from_backup(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("backup", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    path = store.save(state, plan=make_plan(), approved=True)
    store.save(state, plan=make_plan(), approved=True)
    backup = path.with_suffix(path.suffix + ".bak")
    assert backup.is_file()
    path.write_text("{corrupt", encoding="utf-8")
    loaded, _, _ = store.load("backup")
    assert loaded.task == "backup"
    assert loaded.status is TaskStatus.RUNNING


def test_execution_journal_is_append_only_without_duplicates(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("journal", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    store.save(state, plan=make_plan(), approved=True)
    journal_path = store.journal_path_for("journal")
    first_lines = journal_path.read_text(encoding="utf-8").splitlines()

    state.iteration = 1
    state.record("progress", "step completed")
    store.save(state, plan=make_plan(), approved=True)
    second_lines = journal_path.read_text(encoding="utf-8").splitlines()

    assert len(second_lines) == len(first_lines) + 1
    assert second_lines[:len(first_lines)] == first_lines


def test_execution_journal_recovers_truncated_tail(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("truncated", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    store.save(state, plan=make_plan(), approved=True)
    journal_path = store.journal_path_for("truncated")
    with journal_path.open("ab") as handle:
        handle.write(b'{"interrupted":')

    loaded, _, _ = store.load("truncated")
    assert loaded.status is TaskStatus.RUNNING
    assert len(loaded.events) == len(state.events)


def test_execution_journal_rejects_tampered_middle_record(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("tampered", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("one", "first")
    state.record("two", "second")
    store.save(state, plan=make_plan(), approved=True)
    journal_path = store.journal_path_for("tampered")
    lines = journal_path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace('"message": "first"', '"message": "tampered"')
    journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    try:
        store.load("tampered")
    except PersistenceError as exc:
        assert "journal" in str(exc)
    else:
        raise AssertionError("expected journal corruption error")


def test_snapshot_corruption_uses_backup_and_keeps_backup(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("backup2", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    path = store.save(state, plan=make_plan(), approved=True)
    state.record("progress", "second")
    store.save(state, plan=make_plan(), approved=True)
    backup = path.with_suffix(path.suffix + ".bak")
    assert backup.is_file()
    backup_bytes = backup.read_bytes()
    path.write_text("{broken", encoding="utf-8")

    loaded, _, _ = store.load("backup2")
    assert loaded.task == "backup2"
    assert backup.read_bytes() == backup_bytes


def test_load_replays_journal_after_snapshot_boundary(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("crash-window", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    store.save(state, plan=make_plan(), approved=True)

    state.iteration = 2
    state.record("progress", "durable journal event")
    TaskJournal(store.journal_path_for("crash-window")).append_events(state)

    loaded, _, _ = store.load("crash-window")
    assert loaded.iteration == 2
    assert loaded.events[-1].event_type == "progress"
    assert loaded.events[-1].sequence == 2


def test_journal_reconstructs_exact_execution_cursor(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("cursor", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("plan_step_started", "started step", step=2)
    state.record("subtask_started", "started subtask", subtask_id="2")
    state.record("subtask_progress", "progress persisted", subtask_id="2", plan_step=3)
    store.save(state, plan=make_plan(), approved=True)

    loaded, _, _ = store.load("cursor")

    assert loaded.active_plan_step == 2
    assert loaded.active_subtask_id == "2"
    assert loaded.active_subtask_step == 3


def test_journal_ahead_snapshot_rebuilds_latest_board(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("board-crash", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    board = TaskBoard()
    board.add(Subtask(
        "1", "Implementation", "Work", scope=("src",), plan_steps=(1,),
    ))
    store.save(state, plan=make_plan(), board=board, approved=True)

    board.mark_running("1")
    state.record(
        "subtask_started",
        "subtask started before snapshot replacement",
        subtask_id="1",
        board=board.as_dict(),
    )
    TaskJournal(store.journal_path_for("board-crash")).append_events(state)

    loaded, _, loaded_board = store.load("board-crash")

    assert loaded.active_subtask_id == "1"
    assert loaded_board is not None
    # RUNNING work is reset to PENDING so resume can safely restart it.
    assert loaded_board.get("1").status is SubtaskStatus.PENDING


def test_journal_cursor_advances_after_completed_plan_step(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("step-cursor", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("plan_step_started", "step one", step=1)
    state.record("plan_step_completed", "step one complete", step=1)
    store.save(state, plan=make_plan(), approved=True)

    loaded, _, _ = store.load("step-cursor")

    assert loaded.active_plan_step == 2


def test_journal_status_replay_preserves_historical_transitions(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("status-history", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("progress", "running")
    state.transition(TaskStatus.VERIFYING, reason="verify")
    store.save(state, plan=make_plan(), approved=True)

    records = TaskJournal(store.journal_path_for("status-history")).read()

    assert records[0]["status"] == "running"
    assert records[1]["status"] == "running"
    assert records[2]["status"] == "verifying"


def test_journal_record_contains_execution_cursor(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("cursor-record", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("subtask_started", "started", subtask_id="7", plan_steps=[2])
    state.record("subtask_progress", "progress", subtask_id="7", plan_step=2, parent_plan_step=2)
    store.save(state, plan=make_plan(), approved=True)

    records = TaskJournal(store.journal_path_for("cursor-record")).read()

    assert records[-1]["cursor"] == {
        "plan_step": 2,
        "subtask_id": "7",
        "subtask_step": 2,
    }


def test_task_store_lists_recent_tasks_with_a_hard_limit(tmp_path: Path):
    store = TaskStore(tmp_path)
    saved_ids = []
    for index, task in enumerate(("older", "middle", "newest"), start=1):
        state = TaskState(task, str(tmp_path))
        state.transition(TaskStatus.RUNNING)
        path = store.save(state, plan=make_plan(), approved=True)
        timestamp = index * 1_000_000_000
        import os
        os.utime(path, ns=(timestamp, timestamp))
        saved_ids.append(store.path_for(task).stem)

    recent = store.list_recent(limit=2)

    assert [item[0] for item in recent] == saved_ids[-2:][::-1]
    assert [item[1].task for item in recent] == ["newest", "middle"]
    assert store.list_recent(limit=0) == []



def test_journal_replay_keeps_parallel_subtask_cursors_separate(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("parallel-cursors", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.record("subtask_started", "first started", subtask_id="first", plan_steps=[1, 2])
    state.record("subtask_started", "second started", subtask_id="second", plan_steps=[3, 4])
    state.record(
        "subtask_progress", "first progressed",
        subtask_id="first", plan_step=2, parent_plan_step=2,
    )
    state.record(
        "subtask_progress", "second progressed",
        subtask_id="second", plan_step=2, parent_plan_step=4,
    )
    store.save(state, plan=make_plan(), approved=True)

    loaded, _, _ = store.load("parallel-cursors")

    assert loaded.active_subtask_id == "second"
    assert loaded.active_subtask_step == 2
    assert loaded.active_plan_step == 4


def test_delete_by_id_finds_tasks_beyond_recent_history_limit(tmp_path: Path):
    from kardecagent.agent.persistence import task_id

    store = TaskStore(tmp_path)
    for index in range(105):
        state = TaskState(f"historical task {index}", str(tmp_path))
        store.save(state, plan=make_plan(), approved=True)

    target_task = "historical task 0"
    identifier = task_id(target_task, tmp_path)
    snapshot = store.path_for(target_task)
    journal = store.journal_path_for(target_task)
    assert snapshot.is_file()
    # Empty task states do not create journal entries; create one to verify cleanup.
    journal.write_text("journal fixture\n", encoding="utf-8")

    assert store.delete_by_id(identifier) is True
    assert not snapshot.exists()
    assert not snapshot.with_suffix(".json.bak").exists()
    assert not journal.exists()


def test_delete_by_id_removes_snapshot_even_when_journal_is_corrupt(tmp_path: Path):
    from kardecagent.agent.persistence import task_id

    store = TaskStore(tmp_path)
    task = "damaged history record"
    state = TaskState(task, str(tmp_path))
    store.save(state, plan=make_plan(), approved=True)
    store.journal_path_for(task).write_text("{broken\n", encoding="utf-8")

    assert store.delete_by_id(task_id(task, tmp_path)) is True
    assert not store.path_for(task).exists()
    assert not store.journal_path_for(task).exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("current_step", True),
        ("current_step", "2"),
        ("iterations", False),
        ("iterations", -1),
        ("plan_steps", [True]),
    ],
)
def test_persisted_subtask_rejects_malformed_numeric_fields(field, value):
    from kardecagent.agent.persistence import _board_from_dict

    item = {
        "id": "1",
        "title": "Work",
        "objective": "Do work",
        "scope": ["src"],
        "dependencies": [],
        "completion_criteria": ["verified"],
        "plan_steps": [1],
        "status": "pending",
        "result": None,
        "evidence": [],
        "iterations": 0,
        "current_step": 1,
    }
    item[field] = value
    with pytest.raises(PersistenceError, match="persisted subtask"):
        _board_from_dict({"subtasks": [item]})


def test_persisted_subtask_rejects_non_text_evidence():
    from kardecagent.agent.persistence import _board_from_dict

    item = {
        "id": "1", "title": "Work", "objective": "Do work",
        "scope": ["src"], "dependencies": [], "completion_criteria": [],
        "plan_steps": [1], "status": "pending", "result": None,
        "evidence": [1], "iterations": 0, "current_step": 1,
    }
    with pytest.raises(PersistenceError, match="evidence"):
        _board_from_dict({"subtasks": [item]})


def test_journal_rejects_boolean_sequence_even_when_python_treats_it_as_int(tmp_path):
    journal = TaskJournal(tmp_path / "strict.journal")
    record = {
        "version": journal.VERSION,
        "sequence": True,
        "previous_checksum": "",
        "checksum": "unused",
        "event": {},
        "task": "strict",
        "status": "running",
        "iteration": 0,
    }
    with pytest.raises(PersistenceError, match="sequence mismatch"):
        journal._validate_record(record, 1, None)


@pytest.mark.parametrize("field,value", [
    ("iteration", True),
    ("sequence", False),
    ("event_type", 42),
    ("data", []),
])
def test_snapshot_event_rejects_malformed_fields(tmp_path, field, value):
    store = TaskStore(tmp_path)
    event = {
        "iteration": 0,
        "sequence": 1,
        "event_type": "progress",
        "message": "progress",
        "data": {},
        "timestamp": "2026-11-29T00:00:00+00:00",
    }
    event[field] = value
    with pytest.raises(PersistenceError, match="persisted task event"):
        store._event_from_dict(event)


def test_snapshot_state_rejects_boolean_iteration(tmp_path):
    store = TaskStore(tmp_path)
    payload = {
        "task": "invalid",
        "project_root": str(tmp_path),
        "status": "running",
        "iteration": True,
        "events": [],
    }
    with pytest.raises(PersistenceError, match="iteration"):
        store._state_from_payload(payload)


def test_execution_report_can_be_reopened_from_verified_journal_after_restart(tmp_path: Path):
    store = TaskStore(tmp_path)
    task = "persist final report"
    state = TaskState(task, str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    report = {"schema_version": 2, "task": task, "status": "running",
              "reconciliation": {"completion_consistent": True}}
    state.record("execution_report", "Report persisted.", report=report)
    store.save(state, plan=make_plan(), approved=True)

    reopened_store = TaskStore(tmp_path)
    reopened = reopened_store.load_execution_report(task)
    assert reopened == report
    reopened["status"] = "tampered in caller"
    assert reopened_store.load_execution_report(task)["status"] == "running"


def test_load_execution_report_returns_none_when_no_report_exists(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("without report", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    store.save(state, plan=make_plan(), approved=True)
    assert store.load_execution_report("without report") is None



def test_task_store_round_trips_nested_boards_and_recovers_only_running_descendants(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("nested-resume", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    root = TaskBoard()
    root.add(Subtask(
        "parent", "Parent", "Parent objective", scope=("src",),
        status=SubtaskStatus.RUNNING, current_step=2,
    ))
    child = TaskBoard()
    child.add(Subtask(
        "child", "Child", "Child objective", scope=("src",),
        parent_id="parent", depth=1, status=SubtaskStatus.COMPLETED,
        result="finished", evidence=["read-back passed"], current_step=4,
        execution_steps=("inspect", "edit", "verify"),
    ))
    child.add(Subtask(
        "active", "Active", "Active objective", scope=("src",),
        parent_id="parent", depth=1, status=SubtaskStatus.RUNNING,
        current_step=3,
    ))
    root.attach_child_board("parent", child)
    root.execution_metadata = {
        "depth": 0, "max_decomposition_depth": 5,
        "remaining_decomposition_budget": 19,
        "model_switch_declined": True,
    }
    child.execution_metadata = {
        "depth": 1, "max_decomposition_depth": 5,
        "remaining_decomposition_budget": 19,
        "selected_model": "qwen3.5:4b",
        "model_switch_performed": False,
        "model_switch_declined": True,
    }

    store.save(state, plan=make_plan(), board=root, approved=True)
    _, _, loaded = store.load("nested-resume")

    assert loaded is not None
    assert loaded.get("parent").status is SubtaskStatus.PENDING
    restored_child = loaded.child_boards["parent"]
    assert restored_child.get("child").status is SubtaskStatus.COMPLETED
    assert restored_child.get("child").evidence == ["read-back passed"]
    assert restored_child.get("child").execution_steps == ("inspect", "edit", "verify")
    assert restored_child.get("active").status is SubtaskStatus.PENDING
    assert restored_child.get("active").current_step == 3
    assert loaded.execution_metadata["remaining_decomposition_budget"] == 19
    assert loaded.execution_metadata["model_switch_declined"] is True
    assert restored_child.execution_metadata["selected_model"] == "qwen3.5:4b"
    assert restored_child.execution_metadata["model_switch_performed"] is False


def test_persisted_nested_board_rejects_wrong_parent_or_depth():
    from kardecagent.agent.persistence import _board_from_dict

    payload = {
        "subtasks": [{
            "id": "parent", "title": "Parent", "objective": "Parent",
            "scope": ["src"], "depth": 0,
        }],
        "child_boards": {
            "parent": {
                "subtasks": [{
                    "id": "child", "title": "Child", "objective": "Child",
                    "scope": ["src"], "parent_id": "wrong-parent", "depth": 1,
                }]
            }
        },
    }
    with pytest.raises(PersistenceError, match="hierarchy"):
        _board_from_dict(payload)



def test_journal_replay_restores_nested_tree_when_snapshot_is_behind(tmp_path: Path):
    store = TaskStore(tmp_path)
    state = TaskState("nested-journal-replay", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    root = TaskBoard()
    root.add(Subtask(
        "parent", "Parent", "Parent objective", scope=("src",),
        status=SubtaskStatus.RUNNING,
    ))
    child = TaskBoard()
    child.add(Subtask(
        "leaf", "Leaf", "Leaf objective", scope=("src",),
        parent_id="parent", depth=1, status=SubtaskStatus.COMPLETED,
        result="done", evidence=["verified"],
    ))
    root.attach_child_board("parent", child)
    state.record(
        "subtask_recursive_decomposition_started",
        "Nested board checkpoint was journaled.",
        board=root.as_dict(),
    )

    # The journal contains the new nested tree, but the atomic snapshot is stale.
    store.save(state, plan=make_plan(), board=TaskBoard(), approved=True)
    _, _, restored = store.load("nested-journal-replay")

    assert restored is not None
    assert "parent" in restored.child_boards
    assert restored.child_boards["parent"].get("leaf").status is SubtaskStatus.COMPLETED
    assert restored.child_boards["parent"].get("leaf").evidence == ["verified"]
