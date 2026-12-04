from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TaskBoardError(ValueError):
    pass


class SubtaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass
class Subtask:
    id: str
    title: str
    objective: str
    role: str = "developer"
    scope: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    completion_criteria: tuple[str, ...] = ()
    plan_steps: tuple[int, ...] = ()
    status: SubtaskStatus = SubtaskStatus.PENDING
    result: str | None = None
    evidence: list[str] = field(default_factory=list)
    iterations: int = 0
    current_step: int = 1
    execution_steps: tuple[str, ...] = ()
    parent_id: str | None = None
    depth: int = 0

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "objective": self.objective,
            "role": self.role,
            "scope": list(self.scope),
            "dependencies": list(self.dependencies),
            "completion_criteria": list(self.completion_criteria),
            "plan_steps": list(self.plan_steps),
            "execution_steps": list(self.execution_steps),
            "parent_id": self.parent_id,
            "depth": self.depth,
            "status": self.status.value,
            "result": self.result,
            "evidence": list(self.evidence),
            "iterations": self.iterations,
            "current_step": self.current_step,
        }


@dataclass
class TaskBoard:
    subtasks: dict[str, Subtask] = field(default_factory=dict)
    child_boards: dict[str, "TaskBoard"] = field(default_factory=dict)
    execution_metadata: dict = field(default_factory=dict)

    def add(self, subtask: Subtask) -> None:
        if subtask.id in self.subtasks:
            raise TaskBoardError(f"duplicate subtask id: {subtask.id}")
        self.subtasks[subtask.id] = subtask

    def get(self, subtask_id: str) -> Subtask:
        try:
            return self.subtasks[subtask_id]
        except KeyError as exc:
            raise TaskBoardError(f"unknown subtask id: {subtask_id}") from exc

    def attach_child_board(self, parent_subtask_id: str, child_board: "TaskBoard") -> None:
        """Attach a durable nested board to its owning subtask."""
        parent = self.get(parent_subtask_id)
        if not isinstance(child_board, TaskBoard):
            raise TaskBoardError("child board must be a TaskBoard")
        if not child_board.subtasks:
            raise TaskBoardError("child board cannot be empty")
        expected_depth = parent.depth + 1
        for child in child_board.subtasks.values():
            if child.parent_id != parent_subtask_id:
                raise TaskBoardError(
                    f"child subtask {child.id} has an invalid parent_id"
                )
            if child.depth != expected_depth:
                raise TaskBoardError(
                    f"child subtask {child.id} has an invalid hierarchy depth"
                )
        self.child_boards[parent_subtask_id] = child_board

    def ready(self) -> list[Subtask]:
        ready = []
        for subtask in self.subtasks.values():
            if subtask.status is not SubtaskStatus.PENDING:
                continue
            if all(self.get(dep).status is SubtaskStatus.COMPLETED for dep in subtask.dependencies):
                ready.append(subtask)
        return ready

    def recover_interrupted(self, *, _prefix: str = "") -> list[str]:
        """Recover every interrupted node recursively while preserving its cursor."""
        recovered: list[str] = []
        for subtask in self.subtasks.values():
            if subtask.status is SubtaskStatus.RUNNING:
                subtask.status = SubtaskStatus.PENDING
                recovered.append(f"{_prefix}{subtask.id}")
            child_board = self.child_boards.get(subtask.id)
            if child_board is not None:
                recovered.extend(
                    child_board.recover_interrupted(_prefix=f"{_prefix}{subtask.id}/")
                )
        return recovered

    def mark_running(self, subtask_id: str) -> None:
        subtask = self.get(subtask_id)
        if subtask.status is not SubtaskStatus.PENDING:
            raise TaskBoardError(f"subtask {subtask_id} is not pending")
        if any(self.get(dep).status is not SubtaskStatus.COMPLETED for dep in subtask.dependencies):
            raise TaskBoardError(f"subtask {subtask_id} has incomplete dependencies")
        subtask.status = SubtaskStatus.RUNNING

    def complete(self, subtask_id: str, *, result: str, evidence: list[str]) -> None:
        subtask = self.get(subtask_id)
        if subtask.status is not SubtaskStatus.RUNNING:
            raise TaskBoardError(f"subtask {subtask_id} is not running")
        subtask.status = SubtaskStatus.COMPLETED
        subtask.result = result
        subtask.evidence = list(evidence)

    def reassign_failed(self, subtask_id: str, *, role: str) -> None:
        """Reset a failed subtask for an explicitly approved specialist reassignment."""
        subtask = self.get(subtask_id)
        if subtask.status is not SubtaskStatus.FAILED:
            raise TaskBoardError(
                f"subtask {subtask_id} must be failed before specialist reassignment"
            )
        if not isinstance(role, str) or not role.strip():
            raise TaskBoardError("specialist role must be non-empty")
        if role not in {"architect", "developer", "debugger", "tester", "reviewer", "security_reviewer", "documenter", "planner"}:
            raise TaskBoardError(f"unsupported specialist role: {role!r}")
        subtask.role = role
        subtask.status = SubtaskStatus.PENDING
        subtask.result = None
        subtask.evidence = []

    def fail(self, subtask_id: str, *, result: str) -> None:
        subtask = self.get(subtask_id)
        if subtask.status is not SubtaskStatus.RUNNING:
            raise TaskBoardError(f"subtask {subtask_id} is not running")
        subtask.status = SubtaskStatus.FAILED
        subtask.result = result

    @property
    def completed(self) -> bool:
        return bool(self.subtasks) and all(
            task.status is SubtaskStatus.COMPLETED for task in self.subtasks.values()
        )

    def as_dict(self) -> dict:
        return {
            "subtasks": [task.as_dict() for task in self.subtasks.values()],
            "child_boards": {
                parent_id: child_board.as_dict()
                for parent_id, child_board in self.child_boards.items()
            },
            "execution_metadata": dict(self.execution_metadata),
            "completed": self.completed,
        }
