from __future__ import annotations

"""Deterministic, explainable inference of task-level model requirements."""

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .context_budget import ContextBudgetManager
from .context_compiler import ContextCompiler
from .model_registry import ModelRequirements


@dataclass(frozen=True, slots=True)
class TaskCapabilityAnalysis:
    task_type: str
    requirements: ModelRequirements
    estimated_prompt_tokens: int
    output_reserve: int
    confidence: str
    signals: tuple[str, ...]

    @property
    def minimum_context_window(self) -> int:
        return self.requirements.min_context_window or 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_type": self.task_type,
            "requirements": {
                "tool_calling": self.requirements.tool_calling,
                "vision": self.requirements.vision,
                "embeddings": self.requirements.embeddings,
                "structured_output": self.requirements.structured_output,
                "min_context_window": self.requirements.min_context_window,
            },
            "estimated_prompt_tokens": self.estimated_prompt_tokens,
            "output_reserve": self.output_reserve,
            "confidence": self.confidence,
            "signals": list(self.signals),
        }


class TaskCapabilityAnalyzer:
    """Infer only requirements evidenced by the request and message structure.

    It does not inspect model names or guess hidden provider features. Unclear
    task categories remain conversational; only explicit multimodal/tool/JSON
    protocol signals create capability requirements.
    """

    _TASK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("security_review", re.compile(r"\b(security|seguran[cç]a|vulnerabil|owasp|threat model)\b", re.I)),
        ("debugging", re.compile(r"\b(debug|debugging|traceback|exception|erro|falha|bug|corrija|corrigir)\b", re.I)),
        ("testing", re.compile(r"\b(test|tests|testing|pytest|unit test|teste|testes|coverage)\b", re.I)),
        ("review", re.compile(r"\b(review|revis[aã]o|audite|auditar|inspect|inspecione)\b", re.I)),
        ("planning", re.compile(r"\b(plan|planning|roadmap|planeje|planejar|plano|etapas)\b", re.I)),
        ("coding", re.compile(r"\b(implement|implementation|code|coding|refactor|crie|criar|implemente|implementar|altere|alterar|arquivo|arquivos|feature)\b", re.I)),
    )

    @staticmethod
    def _message_text(messages: Sequence[Mapping[str, Any]]) -> str:
        def without_image_payload(value: Any) -> Any:
            if isinstance(value, list):
                return [without_image_payload(item) for item in value]
            if isinstance(value, Mapping):
                kind = str(value.get("type", "")).casefold()
                if kind in {"image", "image_url", "input_image"} or any(key in value for key in ("image", "images", "image_url")):
                    return {"type": "image", "payload": "[image payload omitted from text estimate]"}
                result = {}
                for key, item in value.items():
                    if key in {"data", "b64_json", "base64"} and isinstance(item, str) and len(item) > 256:
                        result[key] = "[binary payload omitted from text estimate]"
                    else:
                        result[key] = without_image_payload(item)
                return result
            return value

        parts: list[str] = []
        for message in messages:
            content = message.get("content", "")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, (dict, list)):
                try:
                    parts.append(json.dumps(without_image_payload(content), ensure_ascii=False, default=str))
                except (TypeError, ValueError):
                    parts.append(str(content))
            else:
                parts.append(str(content))
        return "\n".join(parts)

    @staticmethod
    def _contains_image(messages: Sequence[Mapping[str, Any]]) -> bool:
        for message in messages:
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if not isinstance(part, Mapping):
                        continue
                    if part.get("type") in {"image", "image_url", "input_image"}:
                        return True
                    if "image_url" in part or "image" in part:
                        return True
            if isinstance(content, Mapping) and any(
                key in content for key in ("image", "image_url", "images")
            ):
                return True
        return False

    @classmethod
    def analyze(
        cls,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        output_reserve: int = 512,
        safety_ratio: float = 0.10,
    ) -> TaskCapabilityAnalysis:
        if isinstance(output_reserve, bool) or not isinstance(output_reserve, int) or output_reserve < 1:
            raise ValueError("output_reserve must be a positive integer")
        if not isinstance(safety_ratio, (int, float)) or isinstance(safety_ratio, bool) or not 0 <= safety_ratio < 1:
            raise ValueError("safety_ratio must be between 0 and 1")

        text = cls._message_text(messages)
        normalized = text.casefold()
        signals: list[str] = []
        task_type, metadata_source = ContextCompiler.task_type_from_messages(
            [dict(message) for message in messages]
        )
        if metadata_source == "message_metadata":
            signals.append(f"task_type:{task_type}:explicit_metadata")
        else:
            task_type = "conversation"
            for candidate, pattern in cls._TASK_PATTERNS:
                if pattern.search(normalized):
                    task_type = candidate
                    signals.append(f"task_type:{candidate}:heuristic")
                    break

        tool_protocol = bool(tools) or any(
            marker in normalized
            for marker in (
                "kardecagent_tool_json",
                "tool_calls",
                '"tool":',
                "available tools",
                "ferramentas disponíveis",
            )
        )
        vision = cls._contains_image(messages)
        # A supplied native tool schema already defines the executable action
        # contract. KARDECAGENT_TOOL_JSON is then only the validated fallback
        # envelope, not a separate provider-side JSON-schema requirement.
        explicit_response_format = "response_format" in normalized
        tool_json_fallback = "kardecagent_tool_json" in normalized and bool(tools)
        structured = explicit_response_format or (
            "kardecagent_tool_json" in normalized and not tools
        )

        if tools:
            signals.append("tool_schema_supplied")
        elif tool_protocol:
            signals.append("tool_protocol_marker")
        if vision:
            signals.append("image_payload_detected")
        if structured:
            signals.append("structured_output_protocol")
        elif tool_json_fallback:
            signals.append("tool_json_fallback_protocol")

        prompt_tokens = ContextBudgetManager.estimate_tokens(text)
        if tools:
            prompt_tokens += ContextBudgetManager.estimate_tokens(
                json.dumps(list(tools), ensure_ascii=False, default=str)
            )
        safety_tokens = max(1, int(prompt_tokens * safety_ratio))
        minimum_context = prompt_tokens + output_reserve + safety_tokens

        # A task label inferred from a single lexical signal is intentionally
        # marked heuristic. Capability signals come from protocol structure.
        confidence = "high" if metadata_source == "message_metadata" or tools or vision or structured else (
            "medium" if task_type != "conversation" else "low"
        )
        return TaskCapabilityAnalysis(
            task_type=task_type,
            requirements=ModelRequirements(
                tool_calling=True if tool_protocol else None,
                vision=True if vision else None,
                structured_output=True if structured else None,
                min_context_window=minimum_context,
            ),
            estimated_prompt_tokens=prompt_tokens,
            output_reserve=output_reserve,
            confidence=confidence,
            signals=tuple(signals),
        )
