from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .plan import ExecutionPlan, parse_plan
from .state import AgentEvent, TaskState, TaskStatus
from ..tasks import Subtask, SubtaskStatus, TaskBoard


class PersistenceError(ValueError):
    pass


def task_id(task: str, project_root: Path) -> str:
    return hashlib.sha256(
        (str(project_root.resolve()) + "\0" + task).encode("utf-8")
    ).hexdigest()[:20]


class TaskJournal:
    """Append-only, hash-chained execution journal for one task."""

    VERSION = 1

    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def _canonical(payload: dict) -> bytes:
        return json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    def append_events(self, state: TaskState) -> tuple[int, str | None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existing = self.read()
        expected = len(existing) + 1
        previous_hash = existing[-1]["checksum"] if existing else ""
        current_status = existing[-1]["status"] if existing else TaskStatus.PENDING.value
        current_cursor = dict(existing[-1].get("cursor", {})) if existing else {
            "plan_step": 1, "subtask_id": None, "subtask_step": 1
        }
        current_cursor.setdefault("plan_step", 1)
        current_cursor.setdefault("subtask_id", None)
        current_cursor.setdefault("subtask_step", 1)
        pending = [event for event in state.events if event.sequence >= expected]

        if pending and pending[0].sequence != expected:
            raise PersistenceError(
                f"journal sequence gap: expected {expected}, got {pending[0].sequence}"
            )
        if not pending:
            return len(existing), previous_hash or None

        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            with os.fdopen(fd, "a", encoding="utf-8", newline="") as handle:
                for event in pending:
                    if event.sequence != expected:
                        raise PersistenceError(
                            f"journal sequence gap: expected {expected}, got {event.sequence}"
                        )
                    if event.event_type == "status_changed":
                        current_status = str(event.data.get("to_status", current_status))
                    cursor = journal_cursor_from_event(
                        event,
                        current_plan_step=current_cursor["plan_step"],
                        current_subtask_id=current_cursor["subtask_id"],
                        current_subtask_step=current_cursor["subtask_step"],
                    )
                    current_cursor = cursor
                    record = {
                        "version": self.VERSION,
                        "sequence": event.sequence,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "task": state.task,
                        "event": asdict(event),
                        "status": current_status,
                        "iteration": event.iteration,
                        "cursor": cursor,
                        "previous_checksum": previous_hash,
                    }
                    record["checksum"] = hashlib.sha256(
                        self._canonical(record)
                    ).hexdigest()
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                    previous_hash = record["checksum"]
                    expected += 1
        except OSError as exc:
            raise PersistenceError("failed to append execution journal") from exc
        return expected - 1, previous_hash

    def read(self) -> list[dict]:
        if not self.path.is_file():
            return []
        raw = self.path.read_bytes()
        lines = raw.splitlines(keepends=True)
        complete = bool(not raw or lines[-1].endswith((b"\n", b"\r")))
        if raw and not complete:
            lines = lines[:-1]

        records: list[dict] = []
        for index, raw_line in enumerate(lines, start=1):
            try:
                record = json.loads(raw_line.decode("utf-8"))
                self._validate_record(record, index, records[-1] if records else None)
            except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                if index == len(lines) and raw and not complete:
                    self._truncate_to_valid_lines(lines, records)
                    break
                raise PersistenceError(
                    f"execution journal corruption at line {index}"
                ) from exc
            records.append(record)

        # A final incomplete line is an interrupted append; the last durable
        # newline-delimited record is the authoritative journal tail.
        if raw and not complete:
            self._truncate_to_valid_lines(lines, records)
        return records

    def _validate_record(self, record: dict, line_number: int, previous: dict | None) -> None:
        if not isinstance(record, dict):
            raise PersistenceError(f"journal record must be an object at line {line_number}")
        if record.get("version") != self.VERSION:
            raise PersistenceError(f"unsupported journal version at line {line_number}")
        sequence = record.get("sequence")
        if type(sequence) is not int or sequence != line_number:
            raise PersistenceError(f"journal sequence mismatch at line {line_number}")
        expected_previous = previous["checksum"] if previous else ""
        if record.get("previous_checksum", "") != expected_previous:
            raise PersistenceError(f"journal hash chain mismatch at line {line_number}")
        supplied = record.get("checksum")
        unsigned = dict(record)
        unsigned.pop("checksum", None)
        if not isinstance(supplied, str) or supplied != hashlib.sha256(self._canonical(unsigned)).hexdigest():
            raise PersistenceError(f"journal checksum mismatch at line {line_number}")
        event = record.get("event")
        if not isinstance(event, dict):
            raise PersistenceError(f"journal event must be an object at line {line_number}")
        if type(event.get("sequence")) is not int or event["sequence"] != line_number:
            raise PersistenceError(f"journal event sequence mismatch at line {line_number}")
        if type(event.get("iteration")) is not int or event["iteration"] < 0:
            raise PersistenceError(f"journal event iteration is invalid at line {line_number}")
        if not isinstance(event.get("event_type"), str) or not event["event_type"].strip():
            raise PersistenceError(f"journal event type is invalid at line {line_number}")
        if not isinstance(event.get("message"), str):
            raise PersistenceError(f"journal event message is invalid at line {line_number}")
        if not isinstance(event.get("data", {}), dict):
            raise PersistenceError(f"journal event data is invalid at line {line_number}")
        if type(record.get("iteration")) is not int or record["iteration"] < 0:
            raise PersistenceError(f"journal iteration is invalid at line {line_number}")
        if not isinstance(record.get("task"), str) or not record["task"].strip():
            raise PersistenceError(f"journal task missing at line {line_number}")
        try:
            TaskStatus(record.get("status"))
        except (TypeError, ValueError) as exc:
            raise PersistenceError(f"journal status is invalid at line {line_number}") from exc

    def _truncate_to_valid_lines(self, lines: list[bytes], records: list[dict]) -> None:
        valid_bytes = b"".join(lines[:len(records)])
        temp = self.path.with_suffix(self.path.suffix + ".repair.tmp")
        try:
            with temp.open("wb") as handle:
                handle.write(valid_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.path)
        except OSError as exc:
            raise PersistenceError("failed to repair execution journal") from exc
        finally:
            if temp.exists():
                temp.unlink()

    def last(self) -> dict | None:
        records = self.read()
        return records[-1] if records else None


class TaskStore:
    """Durable local task state with an atomic snapshot and append-only journal."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()
        self.directory = self.project_root / ".kardecagent" / "tasks"

    def path_for(self, task: str) -> Path:
        return self.directory / f"{task_id(task, self.project_root)}.json"

    def journal_path_for(self, task: str) -> Path:
        return self.directory / f"{task_id(task, self.project_root)}.journal"

    def save(
        self,
        state: TaskState,
        *,
        plan: ExecutionPlan,
        board: TaskBoard | None = None,
        approved: bool = True,
    ) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        journal = TaskJournal(self.journal_path_for(state.task))
        journal_sequence, journal_checksum = journal.append_events(state)

        payload = {
            "version": 2,
            "task": state.task,
            "project_root": state.project_root,
            "status": state.status.value,
            "iteration": state.iteration,
            "approved": approved,
            "plan": plan.as_dict(),
            "board": board.as_dict() if board is not None else None,
            "events": [asdict(event) for event in state.events],
            "journal_sequence": journal_sequence,
            "journal_checksum": journal_checksum,
            "cursor": {"plan_step": state.active_plan_step, "subtask_id": state.active_subtask_id, "subtask_step": state.active_subtask_step},
        }
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        payload["integrity_sha256"] = hashlib.sha256(encoded).hexdigest()

        target = self.path_for(state.task)
        backup = target.with_suffix(target.suffix + ".bak")
        fd, temp_name = tempfile.mkstemp(
            prefix=target.name + ".", suffix=".tmp", dir=self.directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            if target.is_file():
                os.replace(target, backup)
            os.replace(temp_name, target)
            self._fsync_directory()
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return target

    def delete_by_id(self, identifier: str) -> bool:
        """Delete a persisted task by its stable snapshot filename.

        Do not route deletion through list_recent(): that API intentionally
        validates/reconstructs only a bounded set of resumable tasks and can
        hide damaged or older snapshots from the history cleanup operation.
        """
        if not isinstance(identifier, str) or re.fullmatch(r"[0-9a-f]{20}", identifier) is None:
            raise PersistenceError("invalid task identifier")
        if not self.directory.exists():
            return False
        if self.directory.is_symlink():
            raise PersistenceError("task store directory cannot be a symlink")

        snapshot = self.directory / f"{identifier}.json"
        targets = (
            snapshot,
            snapshot.with_suffix(".json.bak"),
            self.directory / f"{identifier}.journal",
        )
        if not any(target.exists() or target.is_symlink() for target in targets):
            return False
        try:
            for target in targets:
                if target.parent.resolve() != self.directory.resolve():
                    raise PersistenceError("task path escapes the workspace task store")
                target.unlink(missing_ok=True)
            self._fsync_directory()
        except OSError as exc:
            raise PersistenceError("failed to delete persisted task") from exc
        return True

    def list_recent(
        self, limit: int = 20
    ) -> list[tuple[str, TaskState, ExecutionPlan, TaskBoard | None]]:
        """Load the most recently updated persisted tasks, newest first."""
        if limit <= 0 or not self.directory.is_dir():
            return []
        try:
            paths = sorted(
                self.directory.glob("*.json"),
                key=lambda path: path.stat().st_mtime_ns,
                reverse=True,
            )
        except OSError as exc:
            raise PersistenceError("failed to enumerate persisted tasks") from exc

        recent = []
        for path in paths:
            if len(recent) >= min(limit, 100):
                break
            try:
                payload = self._load_snapshot_with_backup(path)
                task = payload["task"]
                state, plan, board = self.load(task)
            except (PersistenceError, KeyError, OSError):
                # A damaged task must not prevent the Studio from restoring
                # other valid sessions.
                continue
            recent.append((task_id(task, self.project_root), state, plan, board))
        return recent

    def load(self, task: str) -> tuple[TaskState, ExecutionPlan, TaskBoard | None]:
        target = self.path_for(task)
        if not target.is_file():
            raise PersistenceError(f"no persisted task found: {task}")

        payload = self._load_snapshot_with_backup(target)
        self._validate_payload(payload, target)
        plan = parse_plan(json.dumps(payload["plan"], ensure_ascii=False))
        state = self._state_from_payload(payload)

        journal = TaskJournal(self.journal_path_for(task))
        records = journal.read()
        snapshot_sequence = int(payload.get("journal_sequence", 0))
        snapshot_checksum = payload.get("journal_checksum")

        if records:
            if snapshot_sequence > len(records):
                raise PersistenceError("snapshot references missing journal entries")
            if snapshot_sequence and records[snapshot_sequence - 1]["checksum"] != snapshot_checksum:
                raise PersistenceError("snapshot journal checksum does not match journal")
            # A crash after journaling but before snapshot replacement leaves
            # valid events beyond the snapshot. Replay them into the state.
            if len(records) > snapshot_sequence:
                for record in records[snapshot_sequence:]:
                    state.events.append(self._event_from_dict(record["event"]))
                    state.status = TaskStatus(record["status"])
                    state.iteration = int(record["iteration"])
            # The journal is authoritative for event history.
            state.events = [self._event_from_dict(record["event"]) for record in records]
            latest = records[-1]
            state.status = TaskStatus(latest["status"])
            state.iteration = int(latest["iteration"])
            cursor = replay_journal_cursor(records)
            state.active_plan_step = cursor["plan_step"]
            state.active_subtask_id = cursor["subtask_id"]
            state.active_subtask_step = cursor["subtask_step"]
        elif snapshot_sequence:
            raise PersistenceError("persisted task references a missing execution journal")

        board = _board_from_dict(payload.get("board"))
        # Journaled board snapshots are authoritative when the journal is ahead
        # of the atomic snapshot (for example, a crash between the two writes).
        for record in records:
            event_data = record.get("event", {}).get("data", {})
            if isinstance(event_data.get("board"), dict):
                board = _board_from_dict(event_data["board"])
        if board is not None:
            board.recover_interrupted()
        return state, plan, board

    def load_execution_report(self, task: str) -> dict | None:
        """Return the latest journal-backed report after validating task persistence."""
        state, _, _ = self.load(task)
        for event in reversed(state.events):
            if event.event_type != "execution_report":
                continue
            report = event.data.get("report")
            if not isinstance(report, dict) or report.get("schema_version") not in {2, 3}:
                raise PersistenceError("persisted execution report is malformed or unsupported")
            return json.loads(json.dumps(report, ensure_ascii=False))
        return None

    def _load_snapshot_with_backup(self, target: Path) -> dict:
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
            self._validate_payload(payload, target)
            return payload
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            backup = target.with_suffix(target.suffix + ".bak")
            if not backup.is_file():
                raise PersistenceError(f"invalid persisted task: {target.name}")
            try:
                payload = json.loads(backup.read_text(encoding="utf-8"))
                self._validate_payload(payload, backup)
                self._restore_snapshot_bytes(backup, target)
                return payload
            except Exception as exc:
                raise PersistenceError(
                    f"invalid persisted task and backup: {target.name}"
                ) from exc

    def _restore_snapshot_bytes(self, backup: Path, target: Path) -> None:
        fd, temp_name = tempfile.mkstemp(
            prefix=target.name + ".restore.", suffix=".tmp", dir=self.directory
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(backup.read_bytes())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
            self._fsync_directory()
        except OSError as exc:
            raise PersistenceError("failed to restore snapshot backup") from exc
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _validate_payload(self, payload: dict, source: Path) -> None:
        try:
            if payload.get("version") not in {1, 2} or payload.get("approved") is not True:
                raise PersistenceError("persisted task is not an approved resumable task")
            if payload.get("version") == 2:
                supplied = payload.get("integrity_sha256")
                unsigned = dict(payload)
                unsigned.pop("integrity_sha256", None)
                encoded = json.dumps(unsigned, ensure_ascii=False, indent=2).encode("utf-8")
                if supplied != hashlib.sha256(encoded).hexdigest():
                    raise PersistenceError("persisted task integrity check failed")
            if Path(payload["project_root"]).resolve() != self.project_root:
                raise PersistenceError("persisted project root does not match current project")
        except PersistenceError:
            raise
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise PersistenceError(f"invalid persisted task: {source.name}") from exc

    @staticmethod
    def _event_from_dict(event: dict) -> AgentEvent:
        if not isinstance(event, dict):
            raise PersistenceError("persisted task event must be an object")
        iteration = event.get("iteration")
        sequence = event.get("sequence", 0)
        event_type = event.get("event_type")
        message = event.get("message")
        data = event.get("data", {})
        timestamp = event.get("timestamp", "")
        if type(iteration) is not int or iteration < 0:
            raise PersistenceError("persisted task event iteration is invalid")
        if type(sequence) is not int or sequence < 0:
            raise PersistenceError("persisted task event sequence is invalid")
        if not isinstance(event_type, str) or not event_type.strip():
            raise PersistenceError("persisted task event type is invalid")
        if not isinstance(message, str) or not isinstance(data, dict):
            raise PersistenceError("persisted task event payload is invalid")
        if not isinstance(timestamp, str):
            raise PersistenceError("persisted task event timestamp is invalid")
        return AgentEvent(iteration, event_type, message, dict(data), timestamp, sequence)

    def _state_from_payload(self, payload: dict) -> TaskState:
        if not isinstance(payload.get("task"), str) or not payload["task"].strip():
            raise PersistenceError("persisted task name is invalid")
        if not isinstance(payload.get("project_root"), str) or not payload["project_root"].strip():
            raise PersistenceError("persisted project root is invalid")
        iteration = payload.get("iteration")
        if type(iteration) is not int or iteration < 0:
            raise PersistenceError("persisted task iteration must be a non-negative integer")
        raw_events = payload.get("events", [])
        if not isinstance(raw_events, list):
            raise PersistenceError("persisted task events must be a list")
        try:
            status = TaskStatus(payload["status"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PersistenceError("persisted task status is invalid") from exc
        events = [self._event_from_dict(event) for event in raw_events]
        for index, event in enumerate(events, start=1):
            event.sequence = index
        return TaskState(
            payload["task"],
            payload["project_root"],
            status,
            iteration,
            events,
        )

    def _fsync_directory(self) -> None:
        if os.name == "nt":
            return
        try:
            directory_fd = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass


def _board_from_dict(payload: dict | None) -> TaskBoard | None:
    if payload is None:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("subtasks"), list):
        raise PersistenceError("persisted subtask board must contain a subtasks list")

    def string_list(value, field_name: str) -> tuple[str, ...]:
        if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() for item in value
        ):
            raise PersistenceError(f"persisted subtask {field_name} must be a list of non-empty strings")
        return tuple(item.strip() for item in value)

    board = TaskBoard()
    for item in payload["subtasks"]:
        if not isinstance(item, dict):
            raise PersistenceError("persisted subtask entry must be an object")
        for field_name in ("id", "title", "objective"):
            value = item.get(field_name)
            if not isinstance(value, str) or not value.strip():
                raise PersistenceError(f"persisted subtask {field_name} is invalid")
        plan_steps = item.get("plan_steps", [])
        if not isinstance(plan_steps, list) or any(
            type(step) is not int or step < 1 for step in plan_steps
        ):
            raise PersistenceError("persisted subtask plan_steps must contain positive integers")
        iterations = item.get("iterations", 0)
        current_step = item.get("current_step", 1)
        if type(iterations) is not int or iterations < 0:
            raise PersistenceError("persisted subtask iterations must be a non-negative integer")
        if type(current_step) is not int or current_step < 1:
            raise PersistenceError("persisted subtask current_step must be a positive integer")
        try:
            status = SubtaskStatus(item.get("status", "pending"))
        except (TypeError, ValueError) as exc:
            raise PersistenceError("persisted subtask status is invalid") from exc
        role = item.get("role", "developer")
        if not isinstance(role, str) or not role.strip():
            raise PersistenceError("persisted subtask role is invalid")
        result = item.get("result")
        if result is not None and not isinstance(result, str):
            raise PersistenceError("persisted subtask result must be text or null")
        evidence = string_list(item.get("evidence", []), "evidence")
        execution_steps = string_list(item.get("execution_steps", []), "execution_steps")
        parent_id = item.get("parent_id")
        if parent_id is not None and (
            not isinstance(parent_id, str) or not parent_id.strip() or len(parent_id) > 40
        ):
            raise PersistenceError("persisted subtask parent_id is invalid")
        depth = item.get("depth", 0)
        if type(depth) is not int or not 0 <= depth <= 5:
            raise PersistenceError("persisted subtask depth must be between 0 and 5")
        board.add(Subtask(
            id=item["id"].strip(),
            title=item["title"].strip(),
            objective=item["objective"].strip(),
            role=role,
            scope=string_list(item.get("scope", []), "scope"),
            dependencies=string_list(item.get("dependencies", []), "dependencies"),
            completion_criteria=string_list(item.get("completion_criteria", []), "completion_criteria"),
            plan_steps=tuple(plan_steps),
            execution_steps=execution_steps,
            parent_id=parent_id,
            depth=depth,
            status=status,
            result=result,
            evidence=list(evidence),
            iterations=iterations,
            current_step=current_step,
        ))

    metadata = payload.get("execution_metadata", {})
    if not isinstance(metadata, dict) or any(
        not isinstance(key, str) or not key.strip()
        or not isinstance(value, (str, int, float, bool, type(None)))
        for key, value in metadata.items()
    ):
        raise PersistenceError("persisted task execution_metadata is invalid")
    board.execution_metadata = dict(metadata)

    child_boards = payload.get("child_boards", {})
    if not isinstance(child_boards, dict):
        raise PersistenceError("persisted child_boards must be an object")
    for parent_id, child_payload in child_boards.items():
        if not isinstance(parent_id, str) or parent_id not in board.subtasks:
            raise PersistenceError("persisted child board references an unknown parent subtask")
        child_board = _board_from_dict(child_payload)
        if child_board is None:
            raise PersistenceError("persisted child board cannot be null")
        try:
            board.attach_child_board(parent_id, child_board)
        except ValueError as exc:
            raise PersistenceError(f"persisted child board hierarchy is invalid: {exc}") from exc
    return board


def _event_from_journal_record(record: dict) -> AgentEvent:
    event = record["event"]
    return AgentEvent(
        int(event["iteration"]),
        event["event_type"],
        event["message"],
        dict(event.get("data", {})),
        str(event.get("timestamp", "")),
        int(event.get("sequence", 0)),
    )


def journal_cursor_from_event(
    event: AgentEvent,
    *,
    current_plan_step: int,
    current_subtask_id: str | None,
    current_subtask_step: int,
) -> dict:
    """Apply one event to the durable execution cursor."""
    plan_step = current_plan_step
    subtask_id = current_subtask_id
    subtask_step = current_subtask_step
    data = event.data
    if event.event_type == "plan_step_started":
        step = data.get("step")
        if type(step) is int and step > 0:
            plan_step = step
    elif event.event_type == "plan_step_completed":
        step = data.get("step")
        if type(step) is int and step > 0:
            plan_step = step + 1
    elif event.event_type in {"recovery_completed", "subtask_resume_retry_started"}:
        step = data.get("resume_step")
        if type(step) is int and step > 0:
            plan_step = step
    if event.event_type == "subtask_started":
        value = data.get("subtask_id")
        subtask_id = value if isinstance(value, str) else None
        subtask_step = 1
        steps = data.get("plan_steps")
        if isinstance(steps, list) and steps and type(steps[0]) is int and steps[0] > 0:
            plan_step = steps[0]
    elif event.event_type == "subtask_progress":
        if data.get("subtask_id") == subtask_id:
            step = data.get("plan_step")
            if type(step) is int and step > 0:
                subtask_step = step
            parent_step = data.get("parent_plan_step")
            if type(parent_step) is int and parent_step > 0:
                plan_step = parent_step
    elif event.event_type == "subtask_retry_started":
        if data.get("subtask_id") == subtask_id:
            step = data.get("resume_step")
            if type(step) is int and step > 0:
                subtask_step = step
            parent_step = data.get("parent_plan_step")
            if type(parent_step) is int and parent_step > 0:
                plan_step = parent_step
    elif event.event_type in {"subtask_completed", "subtask_failed", "subtask_blocked"}:
        if data.get("subtask_id") == subtask_id:
            subtask_id = None
            subtask_step = 1
    return {"plan_step": plan_step, "subtask_id": subtask_id, "subtask_step": subtask_step}


def replay_journal_cursor(records: list[dict]) -> dict:
    """Reconstruct the latest execution cursor exclusively from journal events."""
    cursor = {"plan_step": 1, "subtask_id": None, "subtask_step": 1}
    for record in records:
        cursor = journal_cursor_from_event(
            _event_from_journal_record(record),
            current_plan_step=cursor["plan_step"],
            current_subtask_id=cursor["subtask_id"],
            current_subtask_step=cursor["subtask_step"],
        )
    return cursor
