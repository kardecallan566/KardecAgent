from __future__ import annotations

"""Task-aware context allocation driven only by explicit Core metadata."""

from dataclasses import dataclass
from typing import Any, Mapping


TASK_TYPES = frozenset({
    "conversation",
    "planning",
    "coding",
    "debugging",
    "testing",
    "review",
    "security_review",
})


# Shares apply only to optional sources. Canonical policy, approved plans,
# latest user input, tool evidence and protected project memory are never
# reduced by these percentages.
_TASK_SOURCE_SHARES: dict[str, dict[str, float]] = {
    "conversation": {
        "project_files": 0.15,
        "conversation_history": 0.25,
        "available_skills": 0.10,
    },
    "planning": {
        "project_files": 0.22,
        "conversation_history": 0.18,
        "available_skills": 0.18,
    },
    "coding": {
        "project_files": 0.32,
        "conversation_history": 0.12,
        "available_skills": 0.12,
    },
    "debugging": {
        "project_files": 0.30,
        "conversation_history": 0.14,
        "available_skills": 0.10,
    },
    "testing": {
        "project_files": 0.26,
        "conversation_history": 0.10,
        "available_skills": 0.12,
    },
    "review": {
        "project_files": 0.30,
        "conversation_history": 0.10,
        "available_skills": 0.08,
    },
    "security_review": {
        "project_files": 0.28,
        "conversation_history": 0.08,
        "available_skills": 0.08,
    },
}


@dataclass(frozen=True, slots=True)
class ContextCompilation:
    task_type: str
    source_shares: tuple[tuple[str, float], ...]
    source_budgets: tuple[tuple[str, int], ...]
    metadata_source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_type": self.task_type,
            "source_shares": dict(self.source_shares),
            "source_budgets": dict(self.source_budgets),
            "metadata_source": self.metadata_source,
            "protected_sources": [
                "system_policy",
                "latest_user_request",
                "approved_plan",
                "completion_criteria",
                "tool_evidence",
                "project_memory",
                "project_brief",
                "project_map",
                "active_editor",
            ],
        }


class ContextCompiler:
    """Compile deterministic per-task source budgets without prompt guessing."""

    @staticmethod
    def normalize_task_type(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
        return normalized if normalized in TASK_TYPES else None

    @classmethod
    def task_type_from_messages(cls, messages: list[Mapping[str, Any]]) -> tuple[str, str]:
        # Explicit Core metadata wins. Never infer task type from natural-language
        # prompts, model names, filenames or role wording.
        for message in reversed(messages):
            value = cls.normalize_task_type(message.get("kardecagent_task_type"))
            if value is not None:
                return value, "message_metadata"
        return "conversation", "conservative_default"

    @classmethod
    def compile(
        cls,
        *,
        input_limit: int,
        configured_budgets: Mapping[str, int],
        task_type: str | None = None,
        metadata_source: str = "explicit_argument",
    ) -> ContextCompilation:
        normalized = cls.normalize_task_type(task_type) or "conversation"
        shares = _TASK_SOURCE_SHARES[normalized]
        budgets: dict[str, int] = {}
        for source, share in shares.items():
            configured = configured_budgets.get(source, 0)
            budgets[source] = min(configured, max(1, int(input_limit * share)))
        return ContextCompilation(
            task_type=normalized,
            source_shares=tuple(sorted(shares.items())),
            source_budgets=tuple(sorted(budgets.items())),
            metadata_source=metadata_source,
        )
