from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .contracts import DecisionAction, DecisionRecord, GoalRequest, ResourceBudget, TaskAggregate
from .decision_engine import DecisionEngine
from .goal_manager import GoalManager
from .completion_verifier import CompletionVerifier
from .progress import ProgressEvaluator, ProgressSnapshot
from ..state import TaskState


@dataclass(frozen=True, slots=True)
class CognitiveRunResult:
    goal: GoalRequest
    aggregate: TaskAggregate
    state: TaskState
    decisions: tuple[DecisionRecord, ...]
    completion: dict[str, Any]
    progress: ProgressSnapshot

    @property
    def completed(self) -> bool:
        return self.completion.get("verified") is True

    @property
    def next_action(self) -> DecisionAction:
        return self.decisions[-1].action


class TaskSupervisor:
    """Observe → decide → act → verify around the legacy execution adapter."""

    def __init__(
        self,
        runner,
        *,
        goal_manager: GoalManager | None = None,
        decision_engine: DecisionEngine | None = None,
        completion_verifier: CompletionVerifier | None = None,
        progress_evaluator: ProgressEvaluator | None = None,
    ) -> None:
        self.runner = runner
        self.goal_manager = goal_manager or GoalManager()
        self.completion_verifier = completion_verifier or CompletionVerifier()
        self.decision_engine = decision_engine or DecisionEngine(self.completion_verifier)
        self.progress_evaluator = progress_evaluator or ProgressEvaluator()

    def run(
        self,
        goal: GoalRequest,
        *,
        resource_budget: ResourceBudget | None = None,
        **run_options,
    ) -> CognitiveRunResult:
        from ..persistence import task_id as make_task_id
        from pathlib import Path as FilePath
        identifier = make_task_id(goal.goal, FilePath(goal.project_root))
        initial = self.decision_engine.initial(task_id=identifier, goal=goal.goal)
        if initial.action is not DecisionAction.EXECUTE:
            raise RuntimeError("initial goal decision did not authorize execution")

        state = self.runner.run(
            Path(goal.project_root),
            goal.goal,
            **run_options,
        )
        final_decision, completion = self.decision_engine.decide(state)
        if completion is None:
            completion = self.completion_verifier.verify(state)
        aggregate = self.goal_manager.aggregate_from_state(
            goal, state, resource_budget=resource_budget
        )
        progress = self.progress_evaluator.evaluate(state)
        return CognitiveRunResult(
            goal=goal,
            aggregate=aggregate,
            state=state,
            decisions=(initial, final_decision),
            completion=completion,
            progress=progress,
        )
