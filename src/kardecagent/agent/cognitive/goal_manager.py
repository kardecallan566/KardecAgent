from __future__ import annotations

from pathlib import Path

from .contracts import GoalRequest, ResourceBudget, TaskAggregate
from ..persistence import task_id
from ..state import TaskState


class GoalManager:
    """Normalize incoming goals and project runtime state into a versioned envelope."""

    def create_request(
        self, goal: str, project_root: str | Path, *, constraints=()
    ) -> GoalRequest:
        root = Path(project_root).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            raise ValueError(f"project_root must be an existing directory: {root}")
        if isinstance(constraints, str) or not isinstance(constraints, (list, tuple)):
            raise ValueError("constraints must be a list or tuple of non-empty strings")
        return GoalRequest(
            goal=goal.strip() if isinstance(goal, str) else goal,
            project_root=str(root),
            constraints=tuple(constraints),
        )

    def aggregate_from_state(
        self,
        request: GoalRequest,
        state: TaskState,
        *,
        resource_budget: ResourceBudget | None = None,
    ) -> TaskAggregate:
        board_data = next(
            (
                event.data.get("board")
                for event in reversed(state.events)
                if event.event_type in {
                    "subtask_execution_finished",
                    "subtask_execution_resumed",
                } and isinstance(event.data.get("board"), dict)
            ),
            None,
        )
        raw_subtasks = board_data.get("subtasks", {}) if isinstance(board_data, dict) else {}
        subtask_ids = tuple(raw_subtasks.keys()) if isinstance(raw_subtasks, dict) else ()
        active_subtask = state.active_subtask_id
        return TaskAggregate(
            task_id=task_id(request.goal, Path(request.project_root)),
            goal=request,
            project_root=request.project_root,
            status=state.status.value,
            resource_budget=resource_budget or ResourceBudget(),
            subtask_ids=subtask_ids,
            active_subtask_id=active_subtask,
            active_plan_step=max(1, state.active_plan_step),
            revision=len(state.events),
        )
