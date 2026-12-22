from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .project_memory import ProjectMemoryStore


class AgentMemoryError(ValueError):
    """Raised when persistent agent memory cannot be read or updated."""


class AgentMemoryCatalog:
    """Read and forget explicit user preferences and project knowledge.

    Project knowledge is stored in the workspace's .kardecagent/memory.json.
    Global preferences use the same filename under the user's profile folder.
    This catalog does not infer or create memories from arbitrary model output.
    Records remain until explicitly forgotten; automatic expiry is not implemented.
    """

    VERSION = 1

    def __init__(self, project_root: Path, *, profile_root: Path | None = None) -> None:
        self.project = ProjectMemoryStore(project_root)
        self.profile_root = (profile_root or Path.home() / ".kardecagent").resolve()
        self.user_path = self.profile_root / "memory.json"

    @staticmethod
    def _canonical(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @classmethod
    def _identifier(cls, scope: str, category: str, value: Any) -> str:
        digest = hashlib.sha256(
            f"{scope}\0{category}\0{cls._canonical(value)}".encode("utf-8")
        ).hexdigest()[:24]
        return f"{scope}:{category}:{digest}"

    def _load_user(self) -> list[dict[str, Any]]:
        if not self.user_path.exists():
            return []
        try:
            payload = json.loads(self.user_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AgentMemoryError("Não foi possível ler a memória geral do perfil.") from exc
        if isinstance(payload, list):
            items = payload  # Backward-compatible import of the early list format.
        elif isinstance(payload, dict) and payload.get("version") == self.VERSION and isinstance(payload.get("items"), list):
            supplied = payload.get("checksum")
            unsigned = {"version": payload["version"], "items": payload["items"]}
            expected = hashlib.sha256(self._canonical(unsigned).encode("utf-8")).hexdigest()
            if supplied is not None and supplied != expected:
                raise AgentMemoryError("A memória geral do perfil possui checksum inválido.")
            items = payload["items"]
        else:
            raise AgentMemoryError("Formato inválido da memória geral do perfil.")
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                continue
            content = item.get("content", item.get("text", item.get("value")))
            category = item.get("category", "preferência")
            if not isinstance(content, str) or not content.strip():
                continue
            if not isinstance(category, str) or not category.strip():
                category = "preferência"
            identifier = item.get("id")
            if not isinstance(identifier, str) or not identifier:
                identifier = self._identifier("user", category, item)
            normalized.append({
                "id": identifier,
                "scope": "user",
                "category": category,
                "content": content.strip(),
                "updated_at": item.get("updated_at") if isinstance(item.get("updated_at"), str) else "",
            })
        return normalized

    def _save_user(self, items: list[dict[str, Any]]) -> None:
        unsigned = {"version": self.VERSION, "items": items}
        checksum = hashlib.sha256(self._canonical(unsigned).encode("utf-8")).hexdigest()
        payload = {**unsigned, "checksum": checksum}
        temp_name: str | None = None
        try:
            self.profile_root.mkdir(parents=True, exist_ok=True)
            if self.profile_root.is_symlink() or self.user_path.is_symlink():
                raise OSError("memory path cannot be a symlink")
            fd, temp_name = tempfile.mkstemp(prefix="memory.", suffix=".tmp", dir=self.profile_root)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.user_path)
        except OSError as exc:
            raise AgentMemoryError("Não foi possível atualizar a memória geral do perfil.") from exc
        finally:
            if temp_name and os.path.exists(temp_name):
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass

    def list_items(self) -> list[dict[str, Any]]:
        items = self._load_user()
        project = self.project.load()
        field_labels = {
            "requirements": "Requisito",
            "decisions": "Decisão",
            "acceptance_criteria": "Critério de aceitação",
            "milestones": "Marco",
            "pending_questions": "Pergunta pendente",
        }
        for field, label in field_labels.items():
            values = project.get(field, [])
            for value in values:
                if isinstance(value, dict):
                    content = value.get("text") or value.get("title") or value.get("question")
                    updated_at = value.get("updated_at") or project.get("updated_at") or ""
                else:
                    content = value if isinstance(value, str) else None
                    updated_at = project.get("updated_at") or ""
                if not isinstance(content, str) or not content.strip():
                    continue
                items.append({
                    "id": self._identifier("project", field, value),
                    "scope": "project",
                    "category": label,
                    "content": content.strip(),
                    "updated_at": updated_at if isinstance(updated_at, str) else "",
                })
        return sorted(items, key=lambda item: (item["scope"], item["category"], item["content"].casefold()))

    def forget(self, memory_id: str) -> list[dict[str, Any]]:
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise AgentMemoryError("memory_id é obrigatório.")
        if memory_id.startswith("user:"):
            existing = self._load_user()
            remaining = [item for item in existing if item["id"] != memory_id]
            if len(remaining) == len(existing):
                raise AgentMemoryError("Registro de memória geral não encontrado.")
            self._save_user(remaining)
        elif memory_id.startswith("project:"):
            memory = self.project.load()
            field_labels = {
                "requirements": "Requisito",
                "decisions": "Decisão",
                "acceptance_criteria": "Critério de aceitação",
                "milestones": "Marco",
                "pending_questions": "Pergunta pendente",
            }
            removed = False
            for field, _label in field_labels.items():
                current = memory.get(field, [])
                remaining = [
                    value for value in current
                    if self._identifier("project", field, value) != memory_id
                ]
                if len(remaining) != len(current):
                    memory[field] = remaining
                    removed = True
                    break
            if not removed:
                raise AgentMemoryError("Registro de memória do projeto não encontrado.")
            self.project.save(memory)
        else:
            raise AgentMemoryError("Identificador de memória inválido.")
        return self.list_items()
