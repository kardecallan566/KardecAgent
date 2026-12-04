from pathlib import Path

import pytest

from kardecagent.tasks import Subtask, SubtaskManager, SubtaskStatus, TaskBoardError


def test_decomposition_validates_dependencies(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    board = manager.parse_decomposition({
        "subtasks": [
            {"id": "1", "title": "Core", "objective": "Implement core", "scope": ["src/core.py"]},
            {"id": "2", "title": "Tests", "objective": "Add tests", "scope": ["tests"], "dependencies": ["1"]},
        ]
    })
    assert board.ready()[0].id == "1"
    board.mark_running("1")
    board.complete("1", result="ok", evidence=["implementation exists"])
    assert board.ready()[0].id == "2"


def test_decomposition_rejects_unknown_dependency(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    with pytest.raises(ValueError, match="unknown dependency"):
        manager.parse_decomposition({
            "subtasks": [
                {"id": "1", "title": "Core", "objective": "Implement core", "dependencies": ["missing"]},
                {"id": "2", "title": "Tests", "objective": "Add tests"},
            ]
        })


def test_decomposition_rejects_cycles(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    with pytest.raises(ValueError, match="cycle"):
        manager.parse_decomposition({
            "subtasks": [
                {"id": "1", "title": "A", "objective": "A", "dependencies": ["2"]},
                {"id": "2", "title": "B", "objective": "B", "dependencies": ["1"]},
            ]
        })


def test_scope_cannot_escape_project(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    with pytest.raises(ValueError, match="escapes"):
        manager.parse_decomposition({
            "subtasks": [
                {"id": "1", "title": "A", "objective": "A", "scope": ["../secret"]},
                {"id": "2", "title": "B", "objective": "B"},
            ]
        })


def test_limits_and_blocking(tmp_path: Path):
    manager = SubtaskManager(tmp_path, max_subtasks=2)
    with pytest.raises(ValueError, match="between"):
        manager.parse_decomposition({
            "subtasks": [
                {"id": "1", "title": "A", "objective": "A"},
                {"id": "2", "title": "B", "objective": "B"},
                {"id": "3", "title": "C", "objective": "C"},
            ]
        })
    board = manager.parse_decomposition({
        "subtasks": [
            {"id": "1", "title": "A", "objective": "A"},
            {"id": "2", "title": "B", "objective": "B", "dependencies": ["1"]},
        ]
    })
    board.mark_running("1")
    board.fail("1", result="failed")
    manager.mark_blocked(board)
    assert board.get("2").status is SubtaskStatus.BLOCKED


def test_task_board_rejects_invalid_state_transition(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    board = manager.parse_decomposition({
        "subtasks": [
            {"id": "1", "title": "A", "objective": "A"},
            {"id": "2", "title": "B", "objective": "B"},
        ]
    })
    with pytest.raises(TaskBoardError):
        board.complete("1", result="bad", evidence=[])


def test_decomposition_validates_and_preserves_specialist_role(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    board = manager.parse_decomposition({
        "subtasks": [
            {"id": "1", "title": "Design", "objective": "Design architecture", "role": "architect"},
            {"id": "2", "title": "Tests", "objective": "Validate behavior", "role": "tester"},
        ]
    })
    assert board.get("1").role == "architect"
    assert board.get("2").as_dict()["role"] == "tester"


def test_decomposition_rejects_unknown_specialist_role(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    with pytest.raises(ValueError, match="role must be"):
        manager.parse_decomposition({
            "subtasks": [
                {"id": "1", "title": "A", "objective": "A", "role": "magic"},
                {"id": "2", "title": "B", "objective": "B"},
            ]
        })


def test_short_plans_are_not_decomposed_for_single_file_edits(tmp_path):
    from kardecagent.tasks.manager import SubtaskManager

    manager = SubtaskManager(tmp_path)
    assert manager.should_decompose(["Inspect file", "Append requested line", "Verify file"], 500) is False
    assert manager.should_decompose(["A", "B", "C", "D"], 500) is False
    assert manager.should_decompose(["A", "B", "C", "D", "E"], 79) is False
    assert manager.should_decompose(["A", "B", "C", "D", "E"], 80) is True



def test_recover_interrupted_subtasks_preserves_individual_cursors(tmp_path: Path):
    manager = SubtaskManager(tmp_path)
    board = manager.parse_decomposition({
        "subtasks": [
            {"id": "1", "title": "Core", "objective": "Implement core", "scope": ["src/core"], "plan_steps": [1, 2, 3]},
            {"id": "2", "title": "UI", "objective": "Implement UI", "scope": ["src/ui"], "plan_steps": [4, 5, 6]},
        ]
    })
    board.mark_running("1")
    board.mark_running("2")
    board.get("1").current_step = 2
    board.get("2").current_step = 3

    recovered = board.recover_interrupted()

    assert recovered == ["1", "2"]
    assert [task.id for task in board.ready()] == ["1", "2"]
    assert board.get("1").current_step == 2
    assert board.get("2").current_step == 3



def test_recursive_subtask_metadata_and_execution_steps_are_preserved(tmp_path: Path):
    manager = SubtaskManager(tmp_path, max_depth=5)
    board = manager.parse_decomposition({
        "subtasks": [{
            "id": "child-1",
            "title": "Focused edit",
            "objective": "Apply one small edit",
            "scope": ["src/module.py"],
            "plan_steps": [1],
            "execution_steps": ["Inspect the target", "Apply the exact edit"],
            "parent_id": "parent-1",
            "depth": 2,
        }, {
            "id": "child-2",
            "title": "Focused tests",
            "objective": "Verify the focused edit",
            "scope": ["tests/test_module.py"],
            "plan_steps": [1],
            "parent_id": "parent-1",
            "depth": 2,
        }]
    })

    child = board.get("child-1")
    assert child.execution_steps == ("Inspect the target", "Apply the exact edit")
    assert child.parent_id == "parent-1"
    assert child.depth == 2
    assert child.as_dict()["execution_steps"] == ["Inspect the target", "Apply the exact edit"]


@pytest.mark.parametrize("depth", [-1, 6, True, "2"])
def test_recursive_subtask_rejects_invalid_depth(tmp_path: Path, depth):
    manager = SubtaskManager(tmp_path, max_depth=5)
    with pytest.raises(ValueError, match="depth"):
        manager.parse_decomposition({
            "subtasks": [
                {"id": "1", "title": "A", "objective": "A", "depth": depth},
                {"id": "2", "title": "B", "objective": "B"},
            ]
        })



def test_nested_child_boards_round_trip_and_recover_all_running_nodes(tmp_path: Path):
    root = SubtaskManager(tmp_path).parse_decomposition({
        "subtasks": [{
            "id": "root-child", "title": "Parent", "objective": "Parent work",
            "scope": ["src"], "depth": 0,
        }, {
            "id": "other", "title": "Other", "objective": "Other work",
            "scope": ["tests"], "depth": 0,
        }]
    })
    level_one = SubtaskManager(tmp_path).parse_decomposition({
        "subtasks": [{
            "id": "nested-one", "title": "Nested", "objective": "Nested work",
            "scope": ["src"], "parent_id": "root-child", "depth": 1,
        }, {
            "id": "nested-two", "title": "Nested verify", "objective": "Verify",
            "scope": ["src"], "parent_id": "root-child", "depth": 1,
        }]
    })
    level_two = SubtaskManager(tmp_path).parse_decomposition({
        "subtasks": [{
            "id": "leaf-one", "title": "Leaf", "objective": "Leaf work",
            "scope": ["src"], "parent_id": "nested-one", "depth": 2,
            "execution_steps": ["Inspect", "Change", "Verify"],
        }, {
            "id": "leaf-two", "title": "Leaf verify", "objective": "Leaf verify",
            "scope": ["src"], "parent_id": "nested-one", "depth": 2,
        }]
    })
    level_one.attach_child_board("nested-one", level_two)
    root.attach_child_board("root-child", level_one)
    root.execution_metadata = {
        "depth": 0, "max_decomposition_depth": 5,
        "remaining_decomposition_budget": 17,
    }
    root.get("root-child").status = SubtaskStatus.RUNNING
    level_one.get("nested-one").status = SubtaskStatus.COMPLETED
    level_one.get("nested-two").status = SubtaskStatus.RUNNING
    level_two.get("leaf-one").status = SubtaskStatus.RUNNING
    level_two.get("leaf-one").current_step = 3
    level_two.get("leaf-two").status = SubtaskStatus.COMPLETED

    recovered = root.recover_interrupted()
    restored = root.as_dict()

    # Recovery is deterministic depth-first: recover the parent, then
    # each nested board before moving to the next sibling.
    assert recovered == [
        "root-child", "root-child/nested-one/leaf-one", "root-child/nested-two"
    ]
    assert restored["execution_metadata"]["remaining_decomposition_budget"] == 17
    assert restored["child_boards"]["root-child"]["child_boards"]["nested-one"][
        "subtasks"
    ][0]["execution_steps"] == ["Inspect", "Change", "Verify"]
    assert level_two.get("leaf-one").current_step == 3
    assert level_two.get("leaf-two").status is SubtaskStatus.COMPLETED
