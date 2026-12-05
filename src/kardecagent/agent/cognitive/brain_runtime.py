"""Persistent, tool-free cognitive brain for bounded task coordination.

The brain produces decisions only. It never executes tools, grants permissions,
or replaces the existing AgentLoop executor. The runtime is opt-in until the
KIP and existing executor adapters are wired in a later integration slice.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
from typing import Any, Protocol


class BrainRuntimeError(ValueError):
    """The brain response is invalid or cannot be safely interpreted."""


class BrainAction(str, Enum):
    EXECUTE = "execute"
    DELEGATE = "delegate"
    DECOMPOSE = "decompose"
    INVESTIGATE = "investigate"
    WAIT = "wait"
    REQUEST_APPROVAL = "request_approval"
    RECOVER = "recover"
    FINISH = "finish"


@dataclass(frozen=True, slots=True)
class BrainContext:
    task_id: str
    goal: str
    current_state: str
    authorized_model: str
    available_specialists: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    verified_completion: bool = False

    def __post_init__(self) -> None:
        for name in ("task_id", "goal", "current_state", "authorized_model"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise BrainRuntimeError(f"{name} must be non-empty text")
        if type(self.verified_completion) is not bool:
            raise BrainRuntimeError("verified_completion must be a boolean")
        for name in ("available_specialists", "constraints"):
            values = getattr(self, name)
            if not isinstance(values, (tuple, list)) or any(
                not isinstance(item, str) or not item.strip() for item in values
            ):
                raise BrainRuntimeError(f"{name} must contain non-empty strings")
            if len(values) > 32:
                raise BrainRuntimeError(f"{name} exceeds the supported item limit")


@dataclass(frozen=True, slots=True)
class BrainDecision:
    action: BrainAction
    objective: str
    specialist_id: str | None = None
    reason_code: str = "unspecified"
    requires_user_approval: bool = False


class BrainModel(Protocol):
    """Minimal chat surface; implementations are isolated from tool execution."""

    def chat(self, messages: list[dict[str, Any]], *, temperature: float = 0.0) -> Any: ...


class CognitiveBrainRuntime:
    """Ask a configured small model for one compact, schema-validated decision."""

    _SYSTEM = (
        "You are the KardecAgent cognitive coordinator. Return only one JSON object "
        "with keys action, objective, specialist_id, reason_code, requires_user_approval. "
        "Allowed actions: execute, delegate, decompose, investigate, wait, "
        "request_approval, recover, finish. Never claim a tool was executed. "
        "Never grant permissions. FINISH is allowed only when current_state explicitly "
        "contains verified completion evidence. If escalation is declined, keep the "
        "authorized model and choose decompose or execute. Do not output chain of thought."
    )

    def __init__(self, model: BrainModel, *, max_response_chars: int = 4000) -> None:
        if not callable(getattr(model, "chat", None)):
            raise TypeError("model must expose chat(messages, temperature=...)")
        if type(max_response_chars) is not int or not 128 <= max_response_chars <= 16000:
            raise ValueError("max_response_chars must be between 128 and 16000")
        self._model = model
        self._max_response_chars = max_response_chars

    def decide(self, context: BrainContext) -> BrainDecision:
        if not isinstance(context, BrainContext):
            raise TypeError("context must be a BrainContext")
        # Compact, explicit facts only; no conversation transcript or hidden reasoning.
        payload = {
            "task_id": context.task_id,
            "goal": context.goal[:6000],
            "current_state": context.current_state[:6000],
            "authorized_model": context.authorized_model,
            "available_specialists": list(context.available_specialists),
            "constraints": list(context.constraints),
            "verified_completion": context.verified_completion,
        }
        response = self._model.chat(
            [
                {"role": "system", "content": self._SYSTEM},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            temperature=0.0,
        )
        content = response if isinstance(response, str) else getattr(response, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise BrainRuntimeError("brain model returned an empty or non-text decision")
        if len(content) > self._max_response_chars:
            raise BrainRuntimeError("brain decision exceeds the response size limit")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise BrainRuntimeError("brain decision is not valid JSON") from exc
        expected = {
            "action", "objective", "specialist_id", "reason_code",
            "requires_user_approval",
        }
        if not isinstance(data, dict) or set(data) != expected:
            raise BrainRuntimeError("brain decision has missing or unexpected fields")
        try:
            action = BrainAction(data["action"])
        except (ValueError, TypeError) as exc:
            raise BrainRuntimeError("brain decision contains an unsupported action") from exc
        objective = data["objective"]
        specialist_id = data["specialist_id"]
        reason_code = data["reason_code"]
        approval = data["requires_user_approval"]
        if not isinstance(objective, str) or not objective.strip() or len(objective) > 4000:
            raise BrainRuntimeError("brain objective must be non-empty text within 4000 characters")
        if specialist_id is not None and (
            not isinstance(specialist_id, str) or not specialist_id.strip()
        ):
            raise BrainRuntimeError("specialist_id must be null or non-empty text")
        if not isinstance(reason_code, str) or not reason_code.strip() or len(reason_code) > 128:
            raise BrainRuntimeError("reason_code must be non-empty text within 128 characters")
        if type(approval) is not bool:
            raise BrainRuntimeError("requires_user_approval must be a boolean")
        if action is not BrainAction.DELEGATE and specialist_id is not None:
            raise BrainRuntimeError("only delegate decisions may select a specialist")
        if action is BrainAction.FINISH and not context.verified_completion:
            raise BrainRuntimeError("finish requires independently verified completion evidence")
        if action is BrainAction.DELEGATE and specialist_id not in context.available_specialists:
            raise BrainRuntimeError("brain selected a specialist outside the available registry")
        if action is BrainAction.REQUEST_APPROVAL and not approval:
            raise BrainRuntimeError("request_approval must explicitly request user approval")
        return BrainDecision(action, objective.strip(), specialist_id, reason_code.strip(), approval)
