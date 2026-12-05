from __future__ import annotations

from typing import Any

from .contracts import DecisionAction, DecisionRecord, EvidenceRef
from .completion_verifier import CompletionVerifier
from ..state import TaskState, TaskStatus


class DecisionEngine:
    """Deterministic lifecycle policy; it never asks an LLM to self-authorize."""

    def __init__(self, completion_verifier: CompletionVerifier | None = None) -> None:
        self.completion_verifier = completion_verifier or CompletionVerifier()

    def initial(self, *, task_id: str, goal: str) -> DecisionRecord:
        return DecisionRecord(
            action=DecisionAction.EXECUTE,
            rationale="A validated goal is ready for the existing approved execution pipeline.",
            task_id=task_id,
        )

    def decide(
        self,
        state: TaskState,
        *,
        waiting_for_resource: bool = False,
        approval_required: bool = False,
        ready_subtasks: bool = False,
        needs_decomposition: bool = False,
    ) -> tuple[DecisionRecord, dict[str, Any] | None]:
        evidence = self._evidence_from_state(state)
        verification = None
        if approval_required:
            action = DecisionAction.REQUEST_APPROVAL
            rationale = "The next operation requires explicit user approval."
        elif waiting_for_resource:
            action = DecisionAction.WAIT
            rationale = "Execution is waiting for an unavailable or unapproved resource."
        elif state.status is TaskStatus.COMPLETED:
            verification = self.completion_verifier.verify(state)
            if verification["verified"]:
                action = DecisionAction.FINISH
                rationale = "Completion lifecycle and independent verification evidence are valid."
            else:
                action = DecisionAction.INVESTIGATE
                rationale = "The task reports completion but the independent verifier rejected its evidence."
        elif state.status in {TaskStatus.FAILED, TaskStatus.MAX_ITERATIONS}:
            action = DecisionAction.RECOVER
            rationale = "Execution stopped unsuccessfully; bounded recovery is required."
        elif needs_decomposition:
            action = DecisionAction.DECOMPOSE
            rationale = "The approved task requires bounded decomposition before execution."
        elif ready_subtasks:
            action = DecisionAction.DELEGATE
            rationale = "Approved, dependency-ready subtasks are available for scoped delegation."
        elif state.status in {TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.RESUMING}:
            action = DecisionAction.EXECUTE
            rationale = "The task is active and can continue through the current execution adapter."
        elif state.status is TaskStatus.VERIFYING:
            action = DecisionAction.INVESTIGATE
            rationale = "Verification is in progress; completion cannot be declared yet."
        elif state.status is TaskStatus.VERIFIED:
            action = DecisionAction.INVESTIGATE
            rationale = "Verification passed but the task has not completed its lifecycle transition."
        elif state.status is TaskStatus.RECOVERING:
            action = DecisionAction.RECOVER
            rationale = "The recovery controller owns the next bounded action."
        else:
            action = DecisionAction.WAIT
            rationale = "No safe deterministic action is available for the current state."

        record = DecisionRecord(
            action=action,
            rationale=rationale,
            task_id=self._task_id(state),
            subtask_id=state.active_subtask_id,
            evidence=tuple(evidence),
        )
        return record, verification

    @staticmethod
    def _task_id(state: TaskState) -> str:
        from pathlib import Path
        from ..persistence import task_id
        return task_id(state.task, Path(state.project_root))

    @staticmethod
    def _evidence_from_state(state: TaskState) -> list[EvidenceRef]:
        result = []
        for event in state.events[-20:]:
            if event.event_type not in {
                "verification", "completed", "file_transaction_completed",
                "independent_review",
            }:
                continue
            result.append(EvidenceRef(
                kind=event.event_type,
                uri=f"task-event://{event.sequence}",
                description=event.message[:1000],
                source="cognitive_core_runtime",
                observed_at=event.timestamp,
            ))
        return result
