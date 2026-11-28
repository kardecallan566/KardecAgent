from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Any, Callable, Iterable, Mapping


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

    default_working_limit: int = 8192
    small_model_working_limit: int = 4096
    output_reserve: int = 1024
    safety_ratio: float = 0.10
    tokenizer: TokenCounter | None = None
    _last_measurement: ContextMeasurement | None = field(default=None, init=False)

    @staticmethod
    def estimate_tokens(text: str) -> int:
        if not text:
            return 0
        # UTF-8 byte length is a deliberately high fallback bound when tokenizer
        # identity is unknown; it is still labelled estimated, never exact.
        return max(1, len(text.encode("utf-8")))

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
            self.small_model_working_limit
            if parameter_billions is not None and parameter_billions <= 7.0
            else self.default_working_limit
        )
        if context_window is None:
            return configured
        if isinstance(context_window, bool) or not isinstance(context_window, int) or context_window <= 0:
            raise ValueError("context_window must be a positive integer or None")
        ratio = 0.50 if parameter_billions is not None and parameter_billions <= 7.0 else 0.65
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

    def count_messages(self, messages: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
        total = 0
        kind = "exact" if self.tokenizer else "estimated"
        for message in messages:
            role = str(message.get("role", ""))
            content = message.get("content", "")
            text = content if isinstance(content, str) else repr(content)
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
