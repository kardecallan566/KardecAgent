from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..state import TaskState


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    status: str
    iteration: int
    event_count: int
    completed_plan_steps: tuple[int, ...]
    total_plan_steps: int | None
    active_plan_step: int
    completed_subtasks: tuple[str, ...]
    total_subtasks: int | None
    active_subtask_id: str | None
    progress_fraction: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "iteration": self.iteration,
            "event_count": self.event_count,
            "completed_plan_steps": list(self.completed_plan_steps),
            "total_plan_steps": self.total_plan_steps,
            "active_plan_step": self.active_plan_step,
            "completed_subtasks": list(self.completed_subtasks),
            "total_subtasks": self.total_subtasks,
            "active_subtask_id": self.active_subtask_id,
            "progress_fraction": self.progress_fraction,
        }


class ProgressEvaluator:
    """Derive progress only from observed lifecycle events; unknown totals stay null."""

    def evaluate(self, state: TaskState) -> ProgressSnapshot:
        completed_steps = sorted({
            event.data["step"]
            for event in state.events
            if event.event_type == "plan_step_completed"
            and type(event.data.get("step")) is int
            and event.data["step"] > 0
        })
        total_steps = None
        for event in reversed(state.events):
            candidate = event.data.get("plan")
            if isinstance(candidate, dict) and isinstance(candidate.get("steps"), list):
                total_steps = len(candidate["steps"])
                break
            steps = event.data.get("plan_steps")
            if isinstance(steps, list) and steps and all(isinstance(x, str) for x in steps):
                total_steps = len(steps)
                break

        completed_subtasks = sorted({
            event.data["subtask_id"]
            for event in state.events
            if event.event_type == "subtask_completed"
            and isinstance(event.data.get("subtask_id"), str)
        })
        total_subtasks = None
        for event in reversed(state.events):
            board = event.data.get("board")
            if isinstance(board, dict) and isinstance(board.get("subtasks"), dict):
                total_subtasks = len(board["subtasks"])
                break
        if total_subtasks is not None and total_subtasks > 0:
            fraction = min(1.0, len(completed_subtasks) / total_subtasks)
        elif total_steps is not None and total_steps > 0:
            fraction = min(1.0, len(completed_steps) / total_steps)
        else:
            fraction = None

        return ProgressSnapshot(
            status=state.status.value,
            iteration=state.iteration,
            event_count=len(state.events),
            completed_plan_steps=tuple(completed_steps),
            total_plan_steps=total_steps,
            active_plan_step=max(1, state.active_plan_step),
            completed_subtasks=tuple(completed_subtasks),
            total_subtasks=total_subtasks,
            active_subtask_id=state.active_subtask_id,
            progress_fraction=fraction,
        )
