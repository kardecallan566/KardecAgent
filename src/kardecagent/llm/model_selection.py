from __future__ import annotations

"""Evidence-backed model candidate planning; planning never switches models."""

import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .context_budget import ContextBudgetManager
from .model_capabilities import ModelCapabilityProfile
from .model_registry import CapabilityAssessment, ModelCapabilityRegistry
from .task_capabilities import TaskCapabilityAnalysis, TaskCapabilityAnalyzer


@dataclass(frozen=True, slots=True)
class ModelCandidateAssessment:
    provider: str
    model: str
    eligible: bool
    reasons: tuple[str, ...]
    prompt_tokens: int
    input_limit: int
    overflow_tokens: int
    context_count_kind: str
    trimmed_sources: tuple[str, ...]
    ephemeral_messages_removed: int
    profile: ModelCapabilityProfile

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "eligible": self.eligible,
            "reasons": list(self.reasons),
            "prompt_tokens": self.prompt_tokens,
            "input_limit": self.input_limit,
            "overflow_tokens": self.overflow_tokens,
            "context_count_kind": self.context_count_kind,
            "trimmed_sources": list(self.trimmed_sources),
            "ephemeral_messages_removed": self.ephemeral_messages_removed,
            "capabilities": self.profile.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class ModelSelectionPlan:
    analysis: TaskCapabilityAnalysis
    candidates: tuple[ModelCandidateAssessment, ...]
    recommended_provider: str | None
    recommended_model: str | None

    @property
    def has_eligible_candidate(self) -> bool:
        return self.recommended_model is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "analysis": self.analysis.as_dict(),
            "recommended_provider": self.recommended_provider,
            "recommended_model": self.recommended_model,
            "has_eligible_candidate": self.has_eligible_candidate,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
        }


class ModelSelectionPlanner:
    """Rank only candidates with provider evidence and sufficient context headroom."""

    def __init__(
        self,
        registry: ModelCapabilityRegistry,
        budget_manager: ContextBudgetManager | None = None,
    ) -> None:
        self.registry = registry
        self.budget_manager = budget_manager or ContextBudgetManager()

    @staticmethod
    def _provider(client: object) -> str:
        value = getattr(client, "provider_name", None)
        if isinstance(value, str) and value.strip():
            return value.strip().casefold()
        return type(client).__name__.casefold()

    def plan(
        self,
        messages: Sequence[Mapping[str, Any]],
        clients: Sequence[object],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        output_reserve: int = 512,
    ) -> ModelSelectionPlan:
        analysis = TaskCapabilityAnalyzer.analyze(
            messages, tools=tools, output_reserve=output_reserve
        )
        candidates: list[ModelCandidateAssessment] = []
        for client in clients:
            provider = self._provider(client)
            model = getattr(client, "model", None)
            if not isinstance(model, str) or not model.strip():
                continue
            profile = self.registry.discover(provider, client)
            capability: CapabilityAssessment = self.registry.assess(
                profile, analysis.requirements
            )
            candidate_budget = self.budget_manager.budget_for_profile(
                profile, output_reserve=output_reserve
            )
            measured_messages, source_reports = self.budget_manager.trim_structured_context(
                [dict(message) for message in messages],
                input_limit=candidate_budget.input_limit,
                task_type=analysis.task_type,
                metadata_source="task_capability_analyzer",
            )
            trimmed_sources = tuple(sorted({
                source
                for report in source_reports
                for source, details in report.get("sources", {}).items()
                if details.get("removed_items", 0) > 0
            }))
            if tools:
                measured_messages.append({
                    "role": "system",
                    "content": "KARDECAGENT_TOOL_SCHEMA " + json.dumps(
                        list(tools), ensure_ascii=False, separators=(",", ":"), default=str
                    ),
                })
            measured_messages, removed_ephemeral = self.budget_manager.trim_ephemeral(
                measured_messages, input_limit=candidate_budget.input_limit
            )
            measured_messages, _compaction_report = self.budget_manager.compact_optional_context(
                measured_messages, input_limit=candidate_budget.input_limit
            )
            measurement = self.budget_manager.measure_for_profile(
                measured_messages, profile, output_reserve=output_reserve
            )
            reasons = list(capability.reasons)
            if measurement.overflow_tokens:
                reasons.append(
                    f"context_overflow: {measurement.overflow_tokens} estimated token(s)"
                )
            if measurement.count_kind == "estimated":
                reasons.append("prompt_token_count_is_estimated")
            eligible = capability.eligible and measurement.overflow_tokens == 0
            candidates.append(ModelCandidateAssessment(
                provider=provider,
                model=model,
                eligible=eligible,
                reasons=tuple(reasons),
                prompt_tokens=measurement.prompt_tokens,
                input_limit=measurement.budget.input_limit,
                overflow_tokens=measurement.overflow_tokens,
                context_count_kind=measurement.count_kind,
                trimmed_sources=trimmed_sources,
                ephemeral_messages_removed=len(removed_ephemeral),
                profile=profile,
            ))

        # Preserve provider inventory order for equally eligible candidates.
        # Exact token counts and larger remaining headroom are preferred.
        eligible_candidates = [item for item in candidates if item.eligible]
        eligible_candidates.sort(key=lambda item: (
            item.context_count_kind != "exact",
            item.input_limit - item.prompt_tokens,
        ), reverse=True)
        winner = eligible_candidates[0] if eligible_candidates else None
        return ModelSelectionPlan(
            analysis=analysis,
            candidates=tuple(candidates),
            recommended_provider=winner.provider if winner else None,
            recommended_model=winner.model if winner else None,
        )
