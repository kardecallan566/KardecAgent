from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from pathlib import Path


class TransactionJournalError(RuntimeError):
    """A durable file-transaction journal is malformed or cannot be recovered."""


class FileTransactionJournal:
    """Crash-recovery journal for coordinated workspace file replacements.

    A prepared record is fsynced before any destination is replaced. Recovery
    rolls prepared transactions back only when the current bytes still match
    the transaction's replacement; unrelated external edits are never clobbered.
    """

    VERSION = 1

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.directory = self.root / ".kardecagent" / "transactions"

    @staticmethod
    def _digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def _canonical(payload: dict) -> bytes:
        return json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def _seal(cls, payload: dict) -> dict:
        unsigned = dict(payload)
        unsigned.pop("checksum", None)
        sealed = dict(unsigned)
        sealed["checksum"] = hashlib.sha256(cls._canonical(unsigned)).hexdigest()
        return sealed

    def _journal_path(self, identifier: str) -> Path:
        if (
            not isinstance(identifier, str)
            or len(identifier) != 32
            or any(char not in "0123456789abcdef" for char in identifier)
        ):
            raise TransactionJournalError("invalid transaction identifier")
        return self.directory / (identifier + ".json")

    def _atomic_json(self, path: Path, payload: dict) -> None:
        metadata = self.root / ".kardecagent"
        if metadata.is_symlink() or self.directory.is_symlink():
            raise TransactionJournalError("transaction journal directory cannot be a symbolic link")
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=self.directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
                handle.write("\\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, path)
            self._fsync_directory(self.directory)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        if os.name == "nt":
            return
        try:
            descriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError:
            pass

    def prepare(self, entries: list[dict]) -> str:
        import uuid

        identifier = uuid.uuid4().hex
        serialized = []
        for entry in entries:
            original = entry["original"]
            replacement = entry["replacement"]
            relative = entry["path"].relative_to(self.root).as_posix()
            staged = entry["temporary"].relative_to(self.root).as_posix()
            serialized.append({
                "path": relative,
                "staged_path": staged,
                "original_b64": base64.b64encode(original).decode("ascii"),
                "replacement_b64": base64.b64encode(replacement).decode("ascii"),
                "original_sha256": self._digest(original),
                "replacement_sha256": self._digest(replacement),
                "mode": int(entry["mode"]),
            })
        payload = self._seal({
            "version": self.VERSION,
            "transaction_id": identifier,
            "state": "prepared",
            "entries": serialized,
        })
        self._atomic_json(self._journal_path(identifier), payload)
        return identifier

    def finish(self, identifier: str) -> None:
        path = self._journal_path(identifier)
        payload = self._read(path)
        payload["state"] = "committed"
        payload = self._seal(payload)
        self._atomic_json(path, payload)
        try:
            path.unlink()
            self._fsync_directory(self.directory)
        except OSError:
            # The committed marker is durable. A later startup can safely
            # finish cleanup without reverting already committed file bytes.
            pass

    def rollback(self, identifier: str) -> None:
        path = self._journal_path(identifier)
        if not path.is_file():
            return
        payload = self._read(path)
        conflicts = self._recover_payload(payload)
        if conflicts:
            raise TransactionJournalError(
                "transaction rollback requires recovery because a target changed externally: "
                + ", ".join(conflicts)
            )
        path.unlink(missing_ok=True)
        self._fsync_directory(self.directory)

    def recover_pending(self) -> list[dict]:
        metadata = self.root / ".kardecagent"
        if metadata.is_symlink() or self.directory.is_symlink():
            raise TransactionJournalError("transaction journal directory cannot be a symbolic link")
        if not self.directory.exists():
            return []
        if self.directory.is_symlink() or not self.directory.is_dir():
            raise TransactionJournalError("transaction journal directory is unsafe")
        conflicts = []
        for path in sorted(self.directory.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                raise TransactionJournalError("transaction journal entry is not a regular file")
            payload = self._read(path)
            if payload["state"] == "committed":
                self._cleanup_staged(payload)
                path.unlink()
                self._fsync_directory(self.directory)
                continue
            found = self._recover_payload(payload)
            if found:
                conflicts.append({
                    "transaction_id": payload["transaction_id"],
                    "paths": found,
                    "status": "conflict",
                })
            else:
                path.unlink()
                self._fsync_directory(self.directory)
        return conflicts

    def _read(self, path: Path) -> dict:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise TransactionJournalError(
                "transaction journal is unreadable; workspace writes are blocked"
            ) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("version") != self.VERSION
            or payload.get("transaction_id") != path.stem
            or payload.get("state") not in {"prepared", "committed"}
            or not isinstance(payload.get("entries"), list)
            or not payload["entries"]
        ):
            raise TransactionJournalError("transaction journal has an invalid schema")
        unsigned = dict(payload)
        supplied_checksum = unsigned.pop("checksum", None)
        expected_checksum = hashlib.sha256(self._canonical(unsigned)).hexdigest()
        if not isinstance(supplied_checksum, str) or supplied_checksum != expected_checksum:
            raise TransactionJournalError("transaction journal checksum mismatch")
        seen_paths = set()
        for entry in payload["entries"]:
            if not isinstance(entry, dict):
                raise TransactionJournalError("transaction journal entry is invalid")
            try:
                original = base64.b64decode(entry["original_b64"], validate=True)
                replacement = base64.b64decode(entry["replacement_b64"], validate=True)
                if (
                    self._digest(original) != entry["original_sha256"]
                    or self._digest(replacement) != entry["replacement_sha256"]
                    or type(entry["mode"]) is not int
                ):
                    raise ValueError("digest or mode mismatch")
                target = self._safe_target(entry["path"])
                self._safe_target(entry["staged_path"])
                if target.as_posix() in seen_paths:
                    raise ValueError("duplicate transaction target")
                seen_paths.add(target.as_posix())
            except (KeyError, TypeError, ValueError) as exc:
                raise TransactionJournalError("transaction journal entry failed validation") from exc
        return payload

    def _safe_target(self, relative: str) -> Path:
        if not isinstance(relative, str) or not relative or chr(0) in relative:
            raise TransactionJournalError("transaction journal contains an invalid path")
        normalized = relative.replace(chr(92), "/")
        lexical = Path(normalized)
        if lexical.is_absolute() or ".." in lexical.parts or (lexical.parts and ":" in lexical.parts[0]):
            raise TransactionJournalError("transaction journal path escapes the workspace")
        candidate = self.root
        for part in lexical.parts:
            if part in {"", "."}:
                continue
            candidate = candidate / part
            if candidate.is_symlink():
                raise TransactionJournalError("transaction journal path contains a symbolic link")
        try:
            candidate.resolve().relative_to(self.root)
        except ValueError as exc:
            raise TransactionJournalError("transaction journal path escapes the workspace") from exc
        return candidate

    def _recover_payload(self, payload: dict) -> list[str]:
        conflicts = []
        for entry in reversed(payload["entries"]):
            target = self._safe_target(entry["path"])
            staged = self._safe_target(entry["staged_path"])
            original = base64.b64decode(entry["original_b64"], validate=True)
            replacement = base64.b64decode(entry["replacement_b64"], validate=True)
            try:
                if target.is_file():
                    current = target.read_bytes()
                    digest = self._digest(current)
                    if digest == entry["replacement_sha256"]:
                        self._restore(target, original, entry["mode"])
                    elif digest != entry["original_sha256"]:
                        conflicts.append(entry["path"])
                else:
                    conflicts.append(entry["path"])
                staged.unlink(missing_ok=True)
            except OSError:
                conflicts.append(entry["path"])
        return conflicts

    def _cleanup_staged(self, payload: dict) -> None:
        for entry in payload["entries"]:
            self._safe_target(entry["staged_path"]).unlink(missing_ok=True)

    def _restore(self, target: Path, content: bytes, mode: int) -> None:
        fd, temporary_name = tempfile.mkstemp(
            prefix="." + target.name + ".recovery.", suffix=".tmp", dir=target.parent
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary_name, mode)
            os.replace(temporary_name, target)
            if target.read_bytes() != content:
                raise OSError("recovery read-back mismatch")
            self._fsync_directory(target.parent)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
