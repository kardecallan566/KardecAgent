"""Versioned cognitive snapshots layered over the existing TaskStore journal.

The legacy TaskStore/TaskJournal remain authoritative for execution. This store is
only a compact, integrity-checked projection of the aggregate and decisions; a
snapshot is current only when its journal sequence matches the durable journal.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

from .contracts import DecisionRecord, TaskAggregate
from ..persistence import task_id


class CognitiveSnapshotError(ValueError):
    """Raised when a cognitive snapshot is invalid or would regress state."""


class CognitiveSnapshotStore:
    """Atomic aggregate snapshot cache keyed by the existing stable task ID."""

    VERSION = 1

    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        if not self.project_root.is_dir():
            raise ValueError("project_root must be an existing directory")
        self.directory = self.project_root / ".kardecagent" / "cognitive"

    def _ensure_safe_directory(self, *, create: bool = False) -> None:
        parent = self.project_root / ".kardecagent"
        if parent.is_symlink() or self.directory.is_symlink():
            raise CognitiveSnapshotError("cognitive snapshot directory cannot be a symlink")
        if create:
            self.directory.mkdir(parents=True, exist_ok=True)
        if self.directory.exists() and self.directory.resolve().parent != parent.resolve():
            raise CognitiveSnapshotError("cognitive snapshot directory escapes the project")

    def path_for(self, identifier: str) -> Path:
        if (
            not isinstance(identifier, str)
            or len(identifier) != 20
            or any(char not in "0123456789abcdef" for char in identifier)
        ):
            raise CognitiveSnapshotError("invalid task identifier")
        return self.directory / f"{identifier}.json"

    @staticmethod
    def _canonical(payload: dict) -> bytes:
        return json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    def save(
        self,
        aggregate: TaskAggregate,
        *,
        decisions: Iterable[DecisionRecord] = (),
        journal_sequence: int,
    ) -> Path:
        if not isinstance(aggregate, TaskAggregate):
            raise CognitiveSnapshotError("aggregate must be a TaskAggregate")
        expected_id = task_id(aggregate.goal.goal, self.project_root)
        if aggregate.task_id != expected_id:
            raise CognitiveSnapshotError("aggregate task ID does not match project and goal")
        if type(journal_sequence) is not int or journal_sequence < 0:
            raise CognitiveSnapshotError("journal_sequence must be a non-negative integer")

        decision_list = list(decisions)
        if any(not isinstance(item, DecisionRecord) for item in decision_list):
            raise CognitiveSnapshotError("decisions must contain DecisionRecord values")
        decision_ids = [item.decision_id for item in decision_list]
        if len(set(decision_ids)) != len(decision_list):
            raise CognitiveSnapshotError("decision IDs must be unique")

        payload = {
            "version": self.VERSION,
            "task_id": aggregate.task_id,
            "project_root": str(self.project_root),
            "journal_sequence": journal_sequence,
            "aggregate": aggregate.as_dict(),
            "decisions": [item.as_dict() for item in decision_list],
        }
        payload["integrity_sha256"] = hashlib.sha256(
            self._canonical(payload)
        ).hexdigest()

        target = self.path_for(aggregate.task_id)
        self._ensure_safe_directory()
        if target.is_symlink():
            raise CognitiveSnapshotError("cognitive snapshot file cannot be a symlink")
        if target.exists():
            previous = self._read_payload(target)
            previous_sequence = previous["journal_sequence"]
            if journal_sequence < previous_sequence:
                raise CognitiveSnapshotError("cognitive snapshot cannot move behind its journal cursor")
            if journal_sequence == previous_sequence:
                if previous["integrity_sha256"] == payload["integrity_sha256"]:
                    return target
                raise CognitiveSnapshotError(
                    "conflicting cognitive snapshot for the same journal sequence"
                )

        self._ensure_safe_directory(create=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=target.name + ".", suffix=".tmp", dir=self.directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
                handle.write("\\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
            if os.name != "nt":
                try:
                    directory_fd = os.open(self.directory, os.O_RDONLY)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError:
                    pass
        except OSError as exc:
            raise CognitiveSnapshotError("failed to write cognitive snapshot atomically") from exc
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return target

    def load(
        self, identifier: str, *, journal_sequence: int
    ) -> tuple[TaskAggregate, tuple[DecisionRecord, ...]] | None:
        """Load only a snapshot exactly aligned with the authoritative journal.

        A snapshot behind the journal is a cache miss. A snapshot ahead of it
        signals an inconsistent journal and must never be silently accepted.
        """
        if type(journal_sequence) is not int or journal_sequence < 0:
            raise CognitiveSnapshotError("journal_sequence must be a non-negative integer")
        target = self.path_for(identifier)
        self._ensure_safe_directory()
        if target.is_symlink():
            raise CognitiveSnapshotError("cognitive snapshot file cannot be a symlink")
        if not target.is_file():
            return None
        payload = self._read_payload(target)
        if payload["task_id"] != identifier:
            raise CognitiveSnapshotError("cognitive snapshot task ID mismatch")
        if Path(payload["project_root"]).resolve() != self.project_root:
            raise CognitiveSnapshotError("cognitive snapshot belongs to another project")
        snapshot_sequence = payload["journal_sequence"]
        if snapshot_sequence < journal_sequence:
            return None
        if snapshot_sequence > journal_sequence:
            raise CognitiveSnapshotError("cognitive snapshot is ahead of the authoritative journal")
        aggregate = TaskAggregate.from_dict(payload["aggregate"])
        if aggregate.task_id != identifier:
            raise CognitiveSnapshotError("aggregate task ID mismatch")
        decisions = tuple(DecisionRecord.from_dict(item) for item in payload["decisions"])
        return aggregate, decisions

    def _read_payload(self, target: Path) -> dict:
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CognitiveSnapshotError("cognitive snapshot is unreadable") from exc
        if not isinstance(payload, dict):
            raise CognitiveSnapshotError("cognitive snapshot must be an object")
        if payload.get("version") != self.VERSION:
            raise CognitiveSnapshotError("unsupported cognitive snapshot version")
        supplied = payload.get("integrity_sha256")
        unsigned = dict(payload)
        unsigned.pop("integrity_sha256", None)
        if not isinstance(supplied, str) or supplied != hashlib.sha256(
            self._canonical(unsigned)
        ).hexdigest():
            raise CognitiveSnapshotError("cognitive snapshot integrity check failed")
        if not isinstance(payload.get("aggregate"), dict) or not isinstance(
            payload.get("decisions"), list
        ):
            raise CognitiveSnapshotError("cognitive snapshot payload is malformed")
        if type(payload.get("journal_sequence")) is not int or payload["journal_sequence"] < 0:
            raise CognitiveSnapshotError("cognitive snapshot journal sequence is invalid")
        return payload
