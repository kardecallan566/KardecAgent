"""Bridge Cognitive Core projections to the existing TaskStore/TaskJournal.

TaskStore and TaskJournal remain the operational source of truth. This adapter
only writes/loads a cognitive projection at a verified journal cursor.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..persistence import TaskJournal, TaskStore, replay_journal_cursor, task_id
from .contracts import DecisionRecord, TaskAggregate
from .persistence import CognitiveSnapshotError, CognitiveSnapshotStore


class CognitivePersistenceAdapter:
    """Persist cognitive projections against the authoritative task journal."""

    def __init__(self, task_store: TaskStore) -> None:
        if not isinstance(task_store, TaskStore):
            raise TypeError("task_store must be the existing TaskStore")
        self.task_store = task_store
        self.project_root = Path(task_store.project_root).resolve()
        self.snapshots = CognitiveSnapshotStore(self.project_root)

    def _journal_for(self, aggregate: TaskAggregate) -> TaskJournal:
        expected_id = task_id(aggregate.goal.goal, self.project_root)
        if aggregate.task_id != expected_id:
            raise CognitiveSnapshotError("aggregate task identity does not match TaskStore project")
        if Path(aggregate.project_root).expanduser().resolve() != self.project_root:
            raise CognitiveSnapshotError("aggregate project root does not match TaskStore project")
        return TaskJournal(self.task_store.journal_path_for(aggregate.goal.goal))

    def checkpoint(
        self,
        aggregate: TaskAggregate,
        *,
        decisions: Iterable[DecisionRecord] = (),
    ) -> Path:
        """Write a projection only after validating the journal's full hash chain."""
        journal = self._journal_for(aggregate)
        records = journal.read()
        if records and any(record.get("task") != aggregate.goal.goal for record in records):
            raise CognitiveSnapshotError("journal contains events for a different task")
        self._validate_aggregate_cursor(aggregate, records)
        return self.snapshots.save(
            aggregate,
            decisions=decisions,
            journal_sequence=len(records),
        )

    def restore(
        self, identifier: str, *, goal: str
    ) -> tuple[TaskAggregate, tuple[DecisionRecord, ...]] | None:
        """Hydrate a projection only when it exactly matches the verified journal tail.

        A stale projection returns None so the caller can rebuild from TaskStore
        and replay the authoritative journal. A projection ahead of the journal
        raises an integrity error and must not be used.
        """
        expected_id = task_id(goal, self.project_root)
        if identifier != expected_id:
            raise CognitiveSnapshotError("requested task identity does not match TaskStore project")
        records = TaskJournal(self.task_store.journal_path_for(goal)).read()
        if records and any(record.get("task") != goal for record in records):
            raise CognitiveSnapshotError("journal contains events for a different task")
        restored = self.snapshots.load(identifier, journal_sequence=len(records))
        if restored is not None:
            self._validate_aggregate_cursor(restored[0], records)
        return restored

    @staticmethod
    def _validate_aggregate_cursor(aggregate: TaskAggregate, records: list[dict]) -> None:
        cursor = replay_journal_cursor(records)
        if aggregate.active_plan_step != cursor["plan_step"]:
            raise CognitiveSnapshotError(
                "aggregate plan cursor does not match authoritative TaskJournal"
            )
        if aggregate.active_subtask_id != cursor["subtask_id"]:
            raise CognitiveSnapshotError(
                "aggregate subtask cursor does not match authoritative TaskJournal"
            )
