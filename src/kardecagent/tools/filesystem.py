from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from pathlib import Path

from .transaction_journal import FileTransactionJournal


_UNSET = object()


class ProjectFilesystem:
    """Filesystem access constrained to one project root.

    Mutations use same-directory temporary files and atomic replacement. Every
    write is read back before success is reported, so callers never need to
    treat an unchecked write as completed.
    """

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.recovery_conflicts = FileTransactionJournal(self.root).recover_pending()

    def safe_path(self, relative_path: str) -> Path:
        if not isinstance(relative_path, str) or not relative_path or chr(0) in relative_path:
            raise ValueError("Path must be a non-empty relative path.")
        # Tool paths are workspace-relative POSIX paths on every platform.
        normalized = relative_path.replace(chr(92), "/")
        lexical = Path(normalized)
        if lexical.is_absolute() or (lexical.parts and ":" in lexical.parts[0]) or ".." in lexical.parts:
            raise ValueError("Path escapes the configured project root.")
        candidate = self.root
        for part in lexical.parts:
            if part in {"", "."}:
                continue
            candidate = candidate / part
            # Refuse symlinks even when they point back inside the workspace:
            # this avoids aliasing and symlink-swap surprises during mutations.
            if candidate.is_symlink():
                raise ValueError("Symbolic links are not supported in workspace paths.")
        resolved = candidate.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("Path escapes the configured project root.") from exc
        return resolved

    @staticmethod
    def _digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def file_fingerprint(self, relative_path: str) -> dict:
        path = self.safe_path(relative_path)
        if not path.is_file():
            raise FileNotFoundError(relative_path)
        data = path.read_bytes()
        return {
            "path": Path(relative_path).as_posix(),
            "sha256": self._digest(data),
            "size_bytes": len(data),
            "encoding": "utf-8",
        }

    def read_file(self, relative_path: str) -> str:
        path = self.safe_path(relative_path)
        if not path.is_file():
            raise FileNotFoundError(relative_path)
        return path.read_bytes().decode("utf-8")

    def _atomic_write(self, path: Path, content: str, expected_sha256=_UNSET) -> None:
        if path.exists() and not path.is_file():
            raise IsADirectoryError(str(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = content.encode("utf-8")
        original_mode = None
        if path.exists():
            original_mode = path.stat().st_mode

        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".kardecagent-tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if original_mode is not None:
                os.chmod(temporary, original_mode)
            if expected_sha256 is not _UNSET:
                current_digest = (
                    self._digest(path.read_bytes()) if path.is_file() else None
                )
                if current_digest != expected_sha256:
                    raise RuntimeError(
                        f"file changed concurrently before write: {path.name}"
                    )
            os.replace(temporary, path)
            # Verify the bytes on disk, not merely the in-memory value.
            actual = path.read_bytes()
            if actual != encoded:
                raise IOError(f"post-write verification failed for {path.name}")
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def write_file(
        self, relative_path: str, content: str, *, expected_sha256=_UNSET
    ) -> None:
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        path = self.safe_path(relative_path)
        self._atomic_write(path, content, expected_sha256=expected_sha256)

    def delete_file(self, relative_path: str, *, expected_sha256=_UNSET) -> None:
        path = self.safe_path(relative_path)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(relative_path)
        current = path.read_bytes()
        digest = self._digest(current)
        if expected_sha256 is not _UNSET and digest != expected_sha256:
            raise RuntimeError(f"file changed concurrently before delete: {path.name}")
        path.unlink()
        if path.exists():
            raise IOError(f"delete verification failed for {relative_path}")

    def create_directory(self, relative_path: str) -> bool:
        path = self.safe_path(relative_path)
        if path.exists() and not path.is_dir():
            raise NotADirectoryError(relative_path)
        created = not path.exists()
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise IOError(f"directory verification failed for {relative_path}")
        return created

    def write_files_transaction(self, changes: list[dict]) -> dict:
        """Commit coordinated replacements with crash-recoverable rollback.

        A durable prepared journal containing original and replacement bytes
        is fsynced before any destination is replaced. Startup recovery rolls
        back interrupted commits without overwriting unrelated external edits.
        """
        if not isinstance(changes, list) or not changes:
            raise ValueError("transaction requires at least one file change")
        prepared = []
        seen = set()
        for change in changes:
            if not isinstance(change, dict) or set(change) != {"path", "content", "expected_sha256"}:
                raise ValueError("transaction change has an invalid shape")
            relative = change["path"]
            content = change["content"]
            expected = change["expected_sha256"]
            if (
                not isinstance(relative, str) or not relative
                or not isinstance(content, str)
                or not isinstance(expected, str)
                or len(expected) != 64
                or any(char not in "0123456789abcdef" for char in expected)
            ):
                raise ValueError("transaction change contains invalid values")
            path = self.safe_path(relative)
            key = path.as_posix()
            if key in seen:
                raise ValueError("transaction contains duplicate file paths")
            seen.add(key)
            if not path.is_file():
                raise FileNotFoundError(relative)
            original = path.read_bytes()
            if self._digest(original) != expected:
                raise RuntimeError(f"file changed concurrently before transaction: {relative}")
            original.decode("utf-8")
            encoded = content.encode("utf-8")
            temporary = path.parent / (
                f".{path.name}.{uuid.uuid4().hex}.kardecagent-tmp"
            )
            prepared.append({
                "relative": relative,
                "path": path,
                "original": original,
                "expected_sha256": expected,
                "encoded": encoded,
                "mode": path.stat().st_mode,
                "temporary": temporary,
            })

        journal = FileTransactionJournal(self.root)
        transaction_id = None
        try:
            # Persist the rollback material and deterministic staging paths
            # before creating or replacing any workspace destination.
            transaction_id = journal.prepare([
                {
                    "path": item["path"],
                    "temporary": item["temporary"],
                    "original": item["original"],
                    "replacement": item["encoded"],
                    "mode": item["mode"],
                }
                for item in prepared
            ])

            for item in prepared:
                with item["temporary"].open("xb") as stream:
                    stream.write(item["encoded"])
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(item["temporary"], item["mode"])

            # Recheck every source before the first replacement and again
            # immediately before each replacement to preserve concurrent edits.
            for item in prepared:
                if (
                    not item["path"].is_file()
                    or self._digest(item["path"].read_bytes()) != item["expected_sha256"]
                ):
                    raise RuntimeError(
                        f"file changed concurrently before transaction commit: {item['relative']}"
                    )

            for item in prepared:
                if (
                    not item["path"].is_file()
                    or self._digest(item["path"].read_bytes()) != item["expected_sha256"]
                ):
                    raise RuntimeError(
                        f"file changed concurrently during transaction: {item['relative']}"
                    )
                os.replace(item["temporary"], item["path"])
                self._fsync_parent(item["path"].parent)

            for item in prepared:
                if item["path"].read_bytes() != item["encoded"]:
                    raise IOError(
                        f"transaction read-back verification failed for {item['relative']}"
                    )

            # If the process stops after this durable marker, startup recovery
            # only removes the journal; it never rolls back committed content.
            journal.finish(transaction_id)
            return {
                "committed": True,
                "transaction_id": transaction_id,
                "changed_paths": [item["relative"] for item in prepared],
                "file_count": len(prepared),
                "sha256": {
                    item["relative"]: self._digest(item["encoded"])
                    for item in prepared
                },
            }
        except Exception as exc:
            if transaction_id is not None:
                try:
                    journal.rollback(transaction_id)
                except Exception as rollback_exc:
                    raise RuntimeError(
                        f"file transaction failed ({exc}); durable recovery is pending: {rollback_exc}"
                    ) from exc
            raise
        finally:
            for item in prepared:
                try:
                    item["temporary"].unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _fsync_parent(directory: Path) -> None:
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

    def append_file(self, relative_path: str, content: str, *, expected_sha256=_UNSET) -> None:
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        path = self.safe_path(relative_path)
        if path.exists() and not path.is_file():
            raise IsADirectoryError(relative_path)
        before_bytes = path.read_bytes() if path.exists() else None
        before = before_bytes.decode("utf-8") if before_bytes is not None else ""
        expected = before + content
        expected_digest = self._digest(before_bytes) if before_bytes is not None else None
        if expected_sha256 is not _UNSET and expected_digest != expected_sha256:
            raise RuntimeError(f"file changed concurrently before append: {path.name}")
        self._atomic_write(path, expected, expected_sha256=expected_digest)
        actual = self.read_file(relative_path)
        if actual != expected:
            raise IOError(f"append verification failed for {relative_path}")

    def replace_in_file(
        self,
        relative_path: str,
        find: str,
        replacement: str,
        replace_all: bool = False,
        *,
        expected_sha256=_UNSET,
    ) -> int:
        if not find:
            raise ValueError("find must not be empty")
        path = self.safe_path(relative_path)
        if not path.is_file():
            raise FileNotFoundError(relative_path)
        original_bytes = path.read_bytes()
        original = original_bytes.decode("utf-8")
        original_digest = self._digest(original_bytes)
        if expected_sha256 is not _UNSET and original_digest != expected_sha256:
            raise RuntimeError(f"file changed concurrently before replacement: {path.name}")
        count = original.count(find)
        if count == 0 and "\r\n" in original:
            # Models write "\n"; files saved on Windows use "\r\n".
            find, replacement = (text.replace("\r\n", "\n").replace("\n", "\r\n") for text in (find, replacement))
            count = original.count(find)
        if count == 0:
            return 0
        expected = (
            original.replace(find, replacement)
            if replace_all
            else original.replace(find, replacement, 1)
        )
        self._atomic_write(path, expected, expected_sha256=original_digest)
        actual = self.read_file(relative_path)
        if actual != expected:
            raise IOError(f"replacement verification failed for {relative_path}")
        return count if replace_all else 1

    def list_files(self, limit: int = 500, relative_path: str = ".") -> list[str]:
        from ..project.context import iter_project_files

        base = self.safe_path(relative_path)
        if not base.is_dir():
            raise NotADirectoryError(relative_path)
        files = []
        for path in iter_project_files(self.root):
            try:
                path.relative_to(base)
            except ValueError:
                continue
            files.append(path.relative_to(self.root).as_posix())
        return sorted(files)[:limit]
