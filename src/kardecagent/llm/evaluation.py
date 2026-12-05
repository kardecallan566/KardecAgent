from __future__ import annotations

"""Evidence-based per-task model evaluation; deliberately avoids a global model score."""

from dataclasses import dataclass
from math import isfinite
from statistics import fmean
from typing import Any, Iterable


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if isfinite(result) and result >= 0 else None


@dataclass(frozen=True, slots=True)
class CapabilityObservation:
    suite: str
    task: str
    samples: int
    successes: int
    success_rate: float
    confidence: str
    mean_latency_seconds: float | None
    mean_tokens_per_second: float | None
    recovery_rate: float | None = None
    invalid_action_rate: float | None = None
    first_attempt_success_rate: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "task": self.task,
            "samples": self.samples,
            "successes": self.successes,
            "success_rate": self.success_rate,
            "confidence": self.confidence,
            "mean_latency_seconds": self.mean_latency_seconds,
            "mean_tokens_per_second": self.mean_tokens_per_second,
            "recovery_rate": self.recovery_rate,
            "invalid_action_rate": self.invalid_action_rate,
            "first_attempt_success_rate": self.first_attempt_success_rate,
        }


@dataclass(frozen=True, slots=True)
class ModelEvaluationProfile:
    model: str
    observations: tuple[CapabilityObservation, ...]

    def for_task(self, task: str, *, suite: str | None = None) -> CapabilityObservation | None:
        return next(
            (
                item for item in self.observations
                if item.task == task and (suite is None or item.suite == suite)
            ),
            None,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "observations": [item.as_dict() for item in self.observations],
            "overall_score": None,
            "scoring_policy": "per_task_only_no_global_ranking",
        }



@dataclass(frozen=True, slots=True)
class ModelRecommendation:
    """Evidence-backed suggestion; it never performs a model switch."""

    task: str
    suite: str
    current_model: str
    recommended_model: str
    current_success_rate: float
    recommended_success_rate: float
    current_samples: int
    recommended_samples: int
    confidence: str
    reason: str
    requires_approval: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "suite": self.suite,
            "current_model": self.current_model,
            "recommended_model": self.recommended_model,
            "current_success_rate": self.current_success_rate,
            "recommended_success_rate": self.recommended_success_rate,
            "current_samples": self.current_samples,
            "recommended_samples": self.recommended_samples,
            "confidence": self.confidence,
            "reason": self.reason,
            "requires_approval": self.requires_approval,
            "automatic_switch": False,
        }


def recommend_model_for_task(
    profiles: Iterable[ModelEvaluationProfile],
    *,
    task: str,
    current_model: str,
    suite: str = "behavioral",
    min_samples: int = 5,
    min_success_rate: float = 0.8,
    min_improvement: float = 0.1,
) -> ModelRecommendation | None:
    """Suggest a better model only when both sides have strong per-task evidence.

    This function is advisory only. It never changes the active model. The caller
    must obtain explicit user approval before acting on the recommendation.
    """
    if min_samples < 1 or not 0.0 <= min_success_rate <= 1.0 or min_improvement < 0.0:
        raise ValueError("Invalid model recommendation thresholds.")
    by_model = {profile.model: profile for profile in profiles}
    current_profile = by_model.get(current_model)
    if current_profile is None:
        return None
    baseline = current_profile.for_task(task, suite=suite)
    if (
        baseline is None
        or baseline.samples < min_samples
        or baseline.confidence != "high"
    ):
        return None

    candidates: list[CapabilityObservation] = []
    for profile in by_model.values():
        if profile.model == current_model:
            continue
        observation = profile.for_task(task, suite=suite)
        if observation is None:
            continue
        if observation.samples < min_samples or observation.confidence != "high":
            continue
        if observation.success_rate < min_success_rate:
            continue
        if observation.success_rate < baseline.success_rate + min_improvement:
            continue
        candidates.append(observation)
    if not candidates:
        return None

    # Success rate is primary. Latency is only a tie-breaker between equally
    # successful candidates and can never compensate for weaker correctness.
    candidates.sort(key=lambda item: (
        -item.success_rate,
        item.mean_latency_seconds if item.mean_latency_seconds is not None else float("inf"),
        item.task,
    ))
    selected = candidates[0]
    return ModelRecommendation(
        task=task,
        suite=suite,
        current_model=current_model,
        recommended_model=next(
            profile.model for profile in by_model.values()
            if profile.for_task(task, suite=suite) is selected
        ),
        current_success_rate=baseline.success_rate,
        recommended_success_rate=selected.success_rate,
        current_samples=baseline.samples,
        recommended_samples=selected.samples,
        confidence="high",
        reason=(
            f"{selected.success_rate:.0%} observed success across {selected.samples} "
            f"{suite}/{task} samples versus {baseline.success_rate:.0%} across "
            f"{baseline.samples} for the current model. User approval is required."
        ),
    )

def build_model_evaluation_profiles(results: Iterable[Any]) -> tuple[ModelEvaluationProfile, ...]:
    """Aggregate benchmark trials without treating unlike tasks as one score.

    Each result object is one sample. Agentic inner attempts/recoveries are kept as
    diagnostic rates and do not inflate the sample count.
    """
    grouped: dict[tuple[str, str, str], list[Any]] = {}
    for result in results:
        model = getattr(result, "model", None)
        task = getattr(result, "case", None) or getattr(result, "probe", None)
        if not isinstance(model, str) or not model.strip():
            continue
        if not isinstance(task, str) or not task.strip():
            continue
        suite = (
            "agentic" if hasattr(result, "invalid_actions")
            else "behavioral" if hasattr(result, "probe")
            else "capability"
        )
        grouped.setdefault((model, suite, task), []).append(result)

    by_model: dict[str, list[CapabilityObservation]] = {}
    for (model, suite, task), samples in sorted(grouped.items()):
        successes = sum(getattr(item, "passed", False) is True for item in samples)
        count = len(samples)
        latencies = [
            value for item in samples
            if (value := _number(getattr(item, "elapsed_seconds", None))) is not None
        ]
        speeds = [
            value for item in samples
            if (value := _number(getattr(item, "tokens_per_second", None))) is not None
        ]
        recovery_values: list[float] = []
        invalid_values: list[float] = []
        first_pass_values: list[float] = []
        for item in samples:
            if suite != "agentic":
                continue
            attempts = _number(getattr(item, "attempts", None))
            recoveries = _number(getattr(item, "recovery_attempts", None))
            invalid = _number(getattr(item, "invalid_actions", None))
            calls = _number(getattr(item, "tool_calls", None))
            if attempts is not None and recoveries is not None:
                recovery_values.append(1.0 if recoveries > 0 else 0.0)
            if calls is not None and invalid is not None:
                invalid_values.append(invalid / max(1.0, calls))
            first_pass_values.append(
                1.0 if getattr(item, "first_attempt_passed", False) is True else 0.0
            )
        confidence = "low" if count < 2 else "medium" if count < 5 else "high"
        observation = CapabilityObservation(
            suite=suite,
            task=task,
            samples=count,
            successes=successes,
            success_rate=successes / count,
            confidence=confidence,
            mean_latency_seconds=fmean(latencies) if latencies else None,
            mean_tokens_per_second=fmean(speeds) if speeds else None,
            recovery_rate=fmean(recovery_values) if recovery_values else None,
            invalid_action_rate=fmean(invalid_values) if invalid_values else None,
            first_attempt_success_rate=fmean(first_pass_values) if first_pass_values else None,
        )
        by_model.setdefault(model, []).append(observation)

    return tuple(
        ModelEvaluationProfile(model, tuple(sorted(observations, key=lambda item: (item.suite, item.task))))
        for model, observations in sorted(by_model.items())
    )
