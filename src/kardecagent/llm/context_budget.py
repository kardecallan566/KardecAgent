from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from math import isfinite
from typing import Any, Callable, Iterable, Mapping

from .context_compiler import ContextCompiler


TokenCounter = Callable[[str], int]


@dataclass(frozen=True)
class ContextBudget:
    context_window: int | None
    working_limit: int
    output_reserve: int
    safety_margin: int
    input_limit: int
    count_kind: str
    model_parameter_billions: float | None = None


@dataclass(frozen=True)
class ContextMeasurement:
    prompt_tokens: int
    count_kind: str
    budget: ContextBudget
    overflow_tokens: int = 0


@dataclass
class ContextBudgetManager:
    """Conservative token budgeting; model capabilities are never inferred from names."""

    default_working_limit: int = 16384
    small_model_working_limit: int = field(
        default_factory=lambda: int(os.getenv("KARDECAGENT_SMALL_CTX", "16384"))
    )
    output_reserve: int = 4096
    safety_ratio: float = 0.10
    tokenizer: TokenCounter | None = None
    source_budgets: dict[str, int] = field(default_factory=lambda: {
        "project_files": 1200,
        "conversation_history": 900,
        "available_skills": 400,
        "project_memory": 1000,
        "project_brief": 1000,
        "project_map": 900,
        "active_editor": 1200,
    })
    _last_measurement: ContextMeasurement | None = field(default=None, init=False)

    @staticmethod
    def estimate_tokens(text: str) -> int:
        if not text:
            return 0
        # A byte-for-token estimate wastes most of a small model's prompt budget,
        # especially for Portuguese prose. 2.5 UTF-8 bytes/token is a conservative
        # multilingual/code heuristic; it remains explicitly labelled estimated.
        byte_length = len(text.encode("utf-8"))
        return max(1, (byte_length * 2 + 4) // 5)

    def count_text(self, text: str) -> tuple[int, str]:
        if self.tokenizer is None:
            return self.estimate_tokens(text), "estimated"
        try:
            count = self.tokenizer(text)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError("tokenizer returned an invalid token count")
            return count, "exact"
        except Exception:
            return self.estimate_tokens(text), "estimated"

    def _working_limit(self, context_window: int | None, parameter_billions: float | None) -> int:
        configured = (
            self.default_working_limit
            if parameter_billions is not None and parameter_billions > 7.0
            else self.small_model_working_limit
        )
        if context_window is None:
            return configured
        if isinstance(context_window, bool) or not isinstance(context_window, int) or context_window <= 0:
            raise ValueError("context_window must be a positive integer or None")
        ratio = 0.65 if parameter_billions is not None and parameter_billions > 7.0 else 0.90
        return max(1, min(configured, int(context_window * ratio)))

    def budget(
        self,
        *,
        context_window: int | None = None,
        parameter_billions: float | None = None,
        output_reserve: int | None = None,
    ) -> ContextBudget:
        if not isinstance(self.safety_ratio, (int, float)) or not isfinite(self.safety_ratio) or not 0 <= self.safety_ratio < 1:
            raise ValueError("safety_ratio must be between 0 (inclusive) and 1 (exclusive)")
        if parameter_billions is not None and (
            isinstance(parameter_billions, bool)
            or not isinstance(parameter_billions, (int, float))
            or not isfinite(parameter_billions)
            or parameter_billions <= 0
        ):
            raise ValueError("parameter_billions must be positive or None")
        reserve = self.output_reserve if output_reserve is None else output_reserve
        if isinstance(reserve, bool) or not isinstance(reserve, int) or reserve < 0:
            raise ValueError("output_reserve must be a non-negative integer")
        working = self._working_limit(context_window, parameter_billions)
        margin = int(working * self.safety_ratio)
        # Output should not consume nearly all of a short context window.
        # Keep a modest reserve for small windows and preserve a positive input budget.
        reserve = min(
            reserve,
            max(64, int(working * 0.25)),
            max(0, working - margin - 1),
        )
        input_limit = max(1, working - reserve - margin)
        return ContextBudget(
            context_window=context_window,
            working_limit=working,
            output_reserve=reserve,
            safety_margin=margin,
            input_limit=input_limit,
            count_kind="exact" if self.tokenizer else "estimated",
            model_parameter_billions=parameter_billions,
        )

    def budget_for_profile(
        self,
        profile: Any,
        *,
        output_reserve: int | None = None,
    ) -> ContextBudget:
        """Build a conservative budget from an evidence-backed capability profile.

        Profiles may be provider-specific, but must expose normalized fields.
        Missing metadata remains unknown and therefore uses the conservative
        configured working limit; no model-name heuristics are applied.
        """
        context_window = getattr(profile, "context_window", None)
        parameter_billions = getattr(profile, "parameter_billions", None)
        return self.budget(
            context_window=context_window,
            parameter_billions=parameter_billions,
            output_reserve=output_reserve,
        )

    def measure_for_profile(
        self,
        messages: list[Mapping[str, Any]],
        profile: Any,
        *,
        output_reserve: int | None = None,
    ) -> ContextMeasurement:
        budget = self.budget_for_profile(profile, output_reserve=output_reserve)
        count, kind = self.count_messages(messages)
        result = ContextMeasurement(
            prompt_tokens=count,
            count_kind=kind,
            budget=budget,
            overflow_tokens=max(0, count - budget.input_limit),
        )
        self._last_measurement = result
        return result

    @staticmethod
    def _text_count_representation(value: Any) -> str:
        """Represent multimodal content without counting encoded binary payloads as prose."""
        def sanitize(item: Any) -> Any:
            if isinstance(item, list):
                return [sanitize(part) for part in item]
            if isinstance(item, Mapping):
                kind = str(item.get("type", "")).casefold()
                if kind in {"image", "image_url", "input_image"} or any(key in item for key in ("image", "images", "image_url")):
                    return {"type": "image", "payload": "[image payload omitted from text estimate]"}
                result = {}
                for key, child in item.items():
                    if key in {"data", "b64_json", "base64"} and isinstance(child, str) and len(child) > 256:
                        result[key] = "[binary payload omitted from text estimate]"
                    else:
                        result[key] = sanitize(child)
                return result
            return item

        if isinstance(value, str):
            return value
        try:
            return json.dumps(sanitize(value), ensure_ascii=False, separators=(",", ":"), default=str)
        except (TypeError, ValueError):
            return str(sanitize(value))

    def count_messages(self, messages: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
        total = 0
        kind = "exact" if self.tokenizer else "estimated"
        for message in messages:
            role = str(message.get("role", ""))
            text = self._text_count_representation(message.get("content", ""))
            count, item_kind = self.count_text(role + "\n" + text)
            total += count + 4
            if item_kind != "exact":
                kind = "estimated"
        return total, kind

    def measure(
        self,
        messages: list[Mapping[str, Any]],
        *,
        context_window: int | None = None,
        parameter_billions: float | None = None,
        output_reserve: int | None = None,
    ) -> ContextMeasurement:
        budget = self.budget(
            context_window=context_window,
            parameter_billions=parameter_billions,
            output_reserve=output_reserve,
        )
        count, kind = self.count_messages(messages)
        result = ContextMeasurement(
            prompt_tokens=count,
            count_kind=kind,
            budget=budget,
            overflow_tokens=max(0, count - budget.input_limit),
        )
        self._last_measurement = result
        return result

    def trim_structured_context(
        self,
        messages: list[dict[str, Any]],
        *,
        input_limit: int | None = None,
        task_type: str | None = None,
        metadata_source: str = "explicit_argument",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Apply source-specific budgets to optional project-context lists.

        Conversation history is trimmed oldest-first; ranked project paths and
        skill metadata are trimmed from the tail. Approved project memory,
        project brief, project map and active-editor context are protected:
        their overages are reported, never silently discarded.
        """
        if input_limit is not None and (
            isinstance(input_limit, bool) or not isinstance(input_limit, int) or input_limit < 0
        ):
            raise ValueError("input_limit must be a non-negative integer or None")
        result = [dict(message) for message in messages]
        reports: list[dict[str, Any]] = []
        compilation = ContextCompiler.compile(
            input_limit=input_limit if input_limit is not None else self.default_working_limit,
            configured_budgets=self.source_budgets,
            task_type=task_type,
            metadata_source=metadata_source,
        )
        source_shares = dict(compilation.source_shares)
        compiled_budgets = dict(compilation.source_budgets)
        context_keys = {
            "project_files", "conversation_history", "available_skills",
            "project_memory", "project_brief", "project_map", "active_editor",
        }
        trim_from_front = {"conversation_history"}

        for message_index, message in enumerate(result):
            if message.get("role") != "user" or not isinstance(message.get("content"), str):
                continue
            try:
                payload = json.loads(message["content"])
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict) or not (context_keys & set(payload)):
                continue

            source_report: dict[str, Any] = {}
            changed = False
            for source, configured_limit in self.source_budgets.items():
                if isinstance(configured_limit, bool) or not isinstance(configured_limit, int) or configured_limit < 0:
                    raise ValueError(f"source budget for {source} must be a non-negative integer")
                if source not in payload:
                    continue
                share = source_shares.get(source)
                limit = compiled_budgets.get(source, configured_limit) if input_limit is not None else configured_limit

                value = payload[source]
                before_tokens, count_kind = self.count_text(
                    json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                )
                removed_items = 0
                trim_allowed = source in {"project_files", "conversation_history", "available_skills"}
                if trim_allowed and isinstance(value, list):
                    retained = list(value)
                    while len(retained) > 1:
                        current_tokens, _ = self.count_text(
                            json.dumps(retained, ensure_ascii=False, separators=(",", ":"))
                        )
                        if current_tokens <= limit:
                            break
                        if source in trim_from_front:
                            retained.pop(0)
                        else:
                            retained.pop()
                        removed_items += 1
                    if removed_items:
                        payload[source] = retained
                        changed = True

                after_value = payload[source]
                after_tokens, after_kind = self.count_text(
                    json.dumps(after_value, ensure_ascii=False, separators=(",", ":"))
                )
                source_report[source] = {
                    "budget_tokens": limit,
                    "configured_budget_tokens": configured_limit,
                    "input_limit_share": share,
                    "before_tokens": before_tokens,
                    "after_tokens": after_tokens,
                    "removed_items": removed_items,
                    "trimmed": removed_items > 0,
                    "overflow_tokens": max(0, after_tokens - limit),
                    "count_kind": "exact" if count_kind == after_kind == "exact" else "estimated",
                    "policy": (
                        "oldest_first" if source == "conversation_history"
                        else "relevance_ranked_prefix" if source == "project_files"
                        else "catalog_order_prefix" if source == "available_skills"
                        else "preserve_and_report_overflow"
                    ),
                }

            if source_report:
                reports.append({
                    "message_index": message_index,
                    "task_type": compilation.task_type,
                    "compiler": compilation.as_dict(),
                    "sources": source_report,
                })
            if changed:
                message["content"] = json.dumps(payload, ensure_ascii=False)

        return result, reports

    def compact_optional_context(
        self,
        messages: list[dict[str, Any]],
        *,
        input_limit: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Progressively shrink optional nested context without touching task contracts.

        Compaction is repeated with progressively smaller text ceilings. This
        matters when a single retained history/skill/project entry is itself
        oversized: retaining one list item must not make it effectively
        uncompactable. The task, approved plan, active step, scope and system
        policy are outside the optional-context allowlist and remain untouched.
        """
        if isinstance(input_limit, bool) or not isinstance(input_limit, int) or input_limit < 0:
            raise ValueError("input_limit must be a non-negative integer")
        result = [dict(message) for message in messages]
        removed: dict[str, int] = {}
        optional_roots = {
            "conversation_history", "available_skills", "skill_prompt_sections",
            "project_files", "project_symbols", "project_map", "active_editor",
            "project_memory", "project_brief",
        }
        list_sources = {
            "conversation_history", "available_skills", "skill_prompt_sections",
            "project_files", "project_symbols",
        }
        optional_text_keys = {
            "summary", "description", "content", "text", "snippet",
            "documentation", "output", "result", "details", "prompt",
            "instructions", "selection", "selected_text",
        }
        text_limits = (1200, 600, 300, 150)

        def count_removed(key: str, amount: int) -> None:
            if amount > 0:
                removed[key] = removed.get(key, 0) + amount

        def compact(value: Any, *, limit: int, source: str, in_optional: bool = False) -> bool:
            changed = False
            if isinstance(value, list):
                for item in value:
                    changed = compact(item, limit=limit, source=source, in_optional=in_optional) or changed
                return changed
            if not isinstance(value, dict):
                return False
            for key, child in list(value.items()):
                child_optional = in_optional or key in optional_roots
                if key in list_sources and isinstance(child, list) and len(child) > 1:
                    retained = child[-1:] if key == "conversation_history" else child[:1]
                    count_removed(key, len(child) - len(retained))
                    value[key] = retained
                    child = retained
                    changed = True
                elif key == "project_symbols" and isinstance(child, dict) and len(child) > 12:
                    retained_keys = list(child)[:12]
                    count_removed(key, len(child) - len(retained_keys))
                    value[key] = {name: child[name] for name in retained_keys}
                    child = value[key]
                    changed = True
                elif key in {"project_memory", "project_brief"} and isinstance(child, dict):
                    for nested_key, nested_value in list(child.items()):
                        if isinstance(nested_value, list) and len(nested_value) > 8:
                            child[nested_key] = nested_value[:8]
                            count_removed(key + "_items", len(nested_value) - 8)
                            changed = True
                if child_optional and key in optional_text_keys and isinstance(child, str) and len(child) > limit:
                    # Keep the newest end of conversational history; other
                    # optional metadata keeps its leading, most-ranked portion.
                    compacted = child[-limit:] if source == "conversation_history" else child[:limit]
                    value[key] = compacted + "\n[optional context compacted; inspect source for full content]"
                    count_removed(key + "_chars", len(child) - len(compacted))
                    child = value[key]
                    changed = True
                changed = compact(child, limit=limit, source=(key if key in optional_roots else source),
                                  in_optional=child_optional) or changed
            return changed

        before, _ = self.count_messages(result)
        passes = 0
        for limit in text_limits:
            if self.count_messages(result)[0] <= input_limit:
                break
            changed = False
            for message in result:
                if message.get("role") != "user" or not isinstance(message.get("content"), str):
                    continue
                try:
                    payload = json.loads(message["content"])
                except (TypeError, ValueError):
                    continue
                if not isinstance(payload, dict):
                    continue
                if compact(payload, limit=limit, source="optional_context"):
                    message["content"] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                    changed = True
                if self.count_messages(result)[0] <= input_limit:
                    break
            passes += 1
            if not changed:
                break

        after, count_kind = self.count_messages(result)
        return result, {
            "before_tokens": before,
            "after_tokens": after,
            "input_limit": input_limit,
            "overflow_tokens": max(0, after - input_limit),
            "count_kind": count_kind,
            "passes": passes,
            "text_limits": list(text_limits[:passes]),
            "removed": removed,
            "compacted": bool(removed),
            "fit": after <= input_limit,
        }

    def trim_ephemeral(
        self,
        messages: list[dict[str, Any]],
        *,
        input_limit: int,
    ) -> tuple[list[dict[str, Any]], tuple[int, ...]]:
        """Trim only explicitly ephemeral messages; policies, evidence and latest user input stay."""
        if isinstance(input_limit, bool) or not isinstance(input_limit, int) or input_limit < 0:
            raise ValueError("input_limit must be a non-negative integer")
        current_user = next(
            (i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"),
            None,
        )
        candidates = [
            i for i, message in enumerate(messages)
            if message.get("kardecagent_ephemeral") is True
            and message.get("role") not in {"system", "tool", "function"}
            and not message.get("tool_calls")
            and not message.get("kardecagent_canonical")
            and i != current_user
        ]
        removed: set[int] = set()
        while candidates:
            current = [item for i, item in enumerate(messages) if i not in removed]
            if self.count_messages(current)[0] <= input_limit:
                break
            removed.add(candidates.pop(0))
        result = [item for i, item in enumerate(messages) if i not in removed]
        return result, tuple(sorted(removed))
