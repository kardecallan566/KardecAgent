from __future__ import annotations

from pathlib import Path
from typing import Any

from .contracts import GoalRequest, ResourceBudget
from .goal_manager import GoalManager
from .supervisor import CognitiveRunResult, TaskSupervisor


class AgentLoopAdapter:
    """Compatibility adapter; the existing AgentLoop remains the sole executor."""

    def __init__(self, agent_loop) -> None:
        self.agent_loop = agent_loop

    def run(self, project_root: Path, task: str, **options):
        return self.agent_loop.run(project_root, task, **options)


class CognitiveCore:
    """Stable entry point for goal execution, independent from the Conversation Gateway."""

    def __init__(
        self,
        runner,
        *,
        goal_manager: GoalManager | None = None,
        supervisor: TaskSupervisor | None = None,
    ) -> None:
        self.goal_manager = goal_manager or GoalManager()
        self.runner = runner if isinstance(runner, AgentLoopAdapter) else AgentLoopAdapter(runner)
        self.supervisor = supervisor or TaskSupervisor(
            self.runner, goal_manager=self.goal_manager
        )

    def run(
        self,
        project_root: str | Path,
        goal: str,
        *,
        constraints=(),
        resource_budget: ResourceBudget | None = None,
        **run_options: Any,
    ) -> CognitiveRunResult:
        request = self.goal_manager.create_request(
            goal, project_root, constraints=constraints
        )
        return self.supervisor.run(
            request,
            resource_budget=resource_budget,
            **run_options,
        )
