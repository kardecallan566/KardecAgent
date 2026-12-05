from __future__ import annotations

"""Provider-neutral registry for evidence-backed model capabilities."""

from dataclasses import dataclass
from threading import RLock
from typing import Iterable

from .model_capabilities import ModelCapabilityProfile


@dataclass(frozen=True, slots=True)
class ModelRequirements:
    """Capabilities a task requires; unspecified requirements impose no filter."""

    tool_calling: bool | None = None
    vision: bool | None = None
    embeddings: bool | None = None
    structured_output: bool | None = None
    min_context_window: int | None = None

    def __post_init__(self) -> None:
        for name in ("tool_calling", "vision", "embeddings", "structured_output"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, bool):
                raise ValueError(f"{name} must be true, false, or None")
        if self.min_context_window is not None and (
            isinstance(self.min_context_window, bool)
            or not isinstance(self.min_context_window, int)
            or self.min_context_window < 1
        ):
            raise ValueError("min_context_window must be a positive integer or None")


@dataclass(frozen=True, slots=True)
class CapabilityAssessment:
    eligible: bool
    reasons: tuple[str, ...]


class ModelCapabilityRegistry:
    """Thread-safe registry; unknown metadata is never promoted to a capability."""

    def __init__(self) -> None:
        self._profiles: dict[tuple[str, str], ModelCapabilityProfile] = {}
        self._lock = RLock()

    @staticmethod
    def _key(provider: str, model: str) -> tuple[str, str]:
        provider_key = provider.strip().casefold()
        model_key = model.strip()
        if not provider_key or not model_key:
            raise ValueError("provider and model must be non-empty")
        return provider_key, model_key

    def register(self, provider: str, profile: ModelCapabilityProfile) -> None:
        if not isinstance(profile, ModelCapabilityProfile):
            raise TypeError("profile must be a ModelCapabilityProfile")
        key = self._key(provider, profile.model)
        with self._lock:
            self._profiles[key] = profile

    def get(self, provider: str, model: str) -> ModelCapabilityProfile | None:
        key = self._key(provider, model)
        with self._lock:
            return self._profiles.get(key)

    def discover(
        self,
        provider: str,
        client: object,
        *,
        refresh: bool = False,
    ) -> ModelCapabilityProfile:
        """Read a provider's normalized profile without guessing from its model name."""
        model = getattr(client, "model", None)
        if not isinstance(model, str) or not model.strip():
            raise ValueError("client must expose a non-empty model name")
        if not refresh:
            cached = self.get(provider, model)
            if cached is not None:
                return cached
        getter = getattr(client, "get_model_capability_profile", None)
        if not callable(getter):
            profile = ModelCapabilityProfile.unknown(model)
        else:
            try:
                try:
                    profile = getter(refresh=refresh)
                except TypeError:
                    profile = getter()
            except Exception:
                profile = ModelCapabilityProfile.unknown(model)
            if not isinstance(profile, ModelCapabilityProfile) or profile.model != model:
                profile = ModelCapabilityProfile.unknown(model)
        self.register(provider, profile)
        return profile

    def invalidate(self, provider: str, model: str | None = None) -> None:
        provider_key = provider.strip().casefold()
        if not provider_key:
            raise ValueError("provider must be non-empty")
        with self._lock:
            if model is not None:
                self._profiles.pop(self._key(provider, model), None)
            else:
                self._profiles = {
                    key: value for key, value in self._profiles.items()
                    if key[0] != provider_key
                }

    @staticmethod
    def assess(
        profile: ModelCapabilityProfile,
        requirements: ModelRequirements,
    ) -> CapabilityAssessment:
        reasons: list[str] = []
        for field in ("tool_calling", "vision", "embeddings", "structured_output"):
            required = getattr(requirements, field)
            if required is None:
                continue
            observed = getattr(profile, field)
            if observed is None:
                reasons.append(f"{field}: unknown")
            elif observed is not required:
                reasons.append(f"{field}: reported {observed}, required {required}")
        minimum = requirements.min_context_window
        if minimum is not None:
            if profile.context_window is None:
                reasons.append("context_window: unknown")
            elif profile.context_window < minimum:
                reasons.append(
                    f"context_window: {profile.context_window} is below required {minimum}"
                )
        return CapabilityAssessment(not reasons, tuple(reasons))

    def eligible(
        self,
        provider: str,
        models: Iterable[str],
        requirements: ModelRequirements,
    ) -> tuple[ModelCapabilityProfile, ...]:
        """Return eligible profiles in caller order; missing profiles fail closed."""
        selected: list[ModelCapabilityProfile] = []
        for model in models:
            profile = self.get(provider, model)
            if profile is None:
                profile = ModelCapabilityProfile.unknown(model)
            if self.assess(profile, requirements).eligible:
                selected.append(profile)
        return tuple(selected)

    def snapshot(self) -> tuple[tuple[str, ModelCapabilityProfile], ...]:
        with self._lock:
            return tuple(
                (provider, profile)
                for (provider, _model), profile in sorted(self._profiles.items())
            )
