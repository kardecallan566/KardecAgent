"""Project-scoped, validated persistence for cognitive model and specialist registries.

Registry data is declarative metadata only. Loading it never imports code, grants
permissions, loads models, or activates specialists.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

from .contracts import (
    ContractError,
    ModelRegistrySnapshot,
    SpecialistRegistrySnapshot,
)


class CognitiveRegistryStoreError(ValueError):
    """Raised when a cognitive registry cannot be safely read or written."""


@dataclass(frozen=True, slots=True)
class CognitiveRegistrySnapshot:
    models: ModelRegistrySnapshot
    specialists: SpecialistRegistrySnapshot
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.models, ModelRegistrySnapshot):
            raise CognitiveRegistryStoreError("models must be a ModelRegistrySnapshot")
        if not isinstance(self.specialists, SpecialistRegistrySnapshot):
            raise CognitiveRegistryStoreError("specialists must be a SpecialistRegistrySnapshot")
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise CognitiveRegistryStoreError("unsupported cognitive registry schema version")
        model_ids = {item.profile_id for item in self.models.profiles}
        for specialist in self.specialists.specialists:
            if specialist.model_profile_id is not None and specialist.model_profile_id not in model_ids:
                raise CognitiveRegistryStoreError(
                    f"specialist {specialist.specialist_id!r} references an unknown model profile"
                )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "models": self.models.as_dict(),
            "specialists": self.specialists.as_dict(),
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "CognitiveRegistrySnapshot":
        if not isinstance(payload, dict):
            raise CognitiveRegistryStoreError("cognitive registry must be a JSON object")
        if set(payload) != {"schema_version", "models", "specialists"}:
            raise CognitiveRegistryStoreError("cognitive registry contains missing or unknown fields")
        try:
            return cls(
                schema_version=payload["schema_version"],
                models=ModelRegistrySnapshot.from_dict(payload["models"]),
                specialists=SpecialistRegistrySnapshot.from_dict(payload["specialists"]),
            )
        except (ContractError, TypeError, ValueError) as exc:
            raise CognitiveRegistryStoreError(f"invalid cognitive registry contract: {exc}") from exc


class CognitiveRegistryStore:
    """Atomic project-local registry storage with strict path and schema checks."""

    DIRECTORY = ".kardecagent"
    FILENAME = "cognitive-registry.json"\n    MAX_REGISTRY_BYTES = 2 * 1024 * 1024

    def __init__(self, project_root: str | Path) -> None:
        root = Path(project_root).expanduser()
        try:
            self._root = root.resolve(strict=True)
        except OSError as exc:
            raise CognitiveRegistryStoreError(f"project root is unavailable: {exc}") from exc
        if not self._root.is_dir():
            raise CognitiveRegistryStoreError("project root must be a directory")
        self._path = self._root / self.DIRECTORY / self.FILENAME
        self._lock = RLock()

    @property
    def path(self) -> Path:
        return self._path

    def _validate_path(self, *, writing: bool) -> None:
        parent = self._path.parent
        if parent.exists() and parent.is_symlink():
            raise CognitiveRegistryStoreError("registry directory must not be a symlink")
        if self._path.is_symlink():
            raise CognitiveRegistryStoreError("registry file must not be a symlink")
        try:
            resolved_parent = parent.resolve(strict=parent.exists())
            if resolved_parent != self._root / self.DIRECTORY:
                raise CognitiveRegistryStoreError("registry directory escaped the project root")
            if self._path.exists() and self._path.resolve(strict=True).parent != resolved_parent:
                raise CognitiveRegistryStoreError("registry file escaped the project root")
        except OSError as exc:
            raise CognitiveRegistryStoreError(f"registry path could not be validated: {exc}") from exc
        if writing and self._path.exists() and not self._path.is_file():
            raise CognitiveRegistryStoreError("registry path is not a regular file")

    def load(self) -> CognitiveRegistrySnapshot:
        with self._lock:
            self._validate_path(writing=False)
            try:
                if self._path.exists() and self._path.stat().st_size > self.MAX_REGISTRY_BYTES:
                    raise CognitiveRegistryStoreError("cognitive registry exceeds the 2 MiB size limit")
                raw = self._path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return CognitiveRegistrySnapshot(
                    models=ModelRegistrySnapshot(profiles=()),
                    specialists=SpecialistRegistrySnapshot(specialists=()),
                )
            except OSError as exc:
                raise CognitiveRegistryStoreError(f"could not read cognitive registry: {exc}") from exc
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise CognitiveRegistryStoreError("cognitive registry contains invalid JSON") from exc
            return CognitiveRegistrySnapshot.from_dict(payload)

    def save(self, snapshot: CognitiveRegistrySnapshot) -> Path:
        if not isinstance(snapshot, CognitiveRegistrySnapshot):
            raise CognitiveRegistryStoreError("snapshot must be a CognitiveRegistrySnapshot")
        with self._lock:
            self._validate_path(writing=True)
            temporary: Path | None = None
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._validate_path(writing=True)
                descriptor, name = tempfile.mkstemp(
                    prefix=f".{self.FILENAME}.", suffix=".tmp", dir=self._path.parent
                )
                temporary = Path(name)
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(snapshot.as_dict(), stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self._path)
                temporary = None
                try:
                    directory_fd = os.open(self._path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError:
                    # Some platforms/filesystems do not support directory fsync.
                    pass
                return self._path
            except OSError as exc:
                raise CognitiveRegistryStoreError(f"could not write cognitive registry: {exc}") from exc
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
