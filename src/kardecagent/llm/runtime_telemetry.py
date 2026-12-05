from __future__ import annotations

"""Typed, evidence-preserving snapshots of models loaded by Ollama."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


@dataclass(frozen=True, slots=True)
class LoadedModelMemory:
    name: str
    model: str | None
    digest: str | None
    size_bytes: int | None
    size_vram_bytes: int | None
    context_length: int | None
    expires_at: str | None
    details: tuple[tuple[str, str], ...] = ()

    @property
    def ram_resident_bytes(self) -> int | None:
        if self.size_bytes is None or self.size_vram_bytes is None:
            return None
        return max(0, self.size_bytes - self.size_vram_bytes)

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["details"] = dict(self.details)
        result["ram_resident_bytes"] = self.ram_resident_bytes
        return result


@dataclass(frozen=True, slots=True)
class OllamaRuntimeSnapshot:
    models: tuple[LoadedModelMemory, ...]
    observed_at: str
    source: str = "ollama_api_ps"

    @staticmethod
    def _complete_sum(values: list[int | None]) -> int | None:
        if not values:
            return 0
        if any(value is None for value in values):
            return None
        return sum(value for value in values if value is not None)

    @property
    def total_model_bytes(self) -> int | None:
        return self._complete_sum([model.size_bytes for model in self.models])

    @property
    def total_vram_bytes(self) -> int | None:
        return self._complete_sum([model.size_vram_bytes for model in self.models])

    @property
    def total_ram_resident_bytes(self) -> int | None:
        return self._complete_sum([model.ram_resident_bytes for model in self.models])

    def as_dict(self) -> dict[str, Any]:
        return {
            "models": [model.as_dict() for model in self.models],
            "observed_at": self.observed_at,
            "source": self.source,
            "total_model_bytes": self.total_model_bytes,
            "total_vram_bytes": self.total_vram_bytes,
            "total_ram_resident_bytes": self.total_ram_resident_bytes,
        }


def parse_ollama_ps_response(
    payload: Any, *, observed_at: str | None = None
) -> OllamaRuntimeSnapshot:
    """Parse GET /api/ps without inventing values absent from the runtime response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise ValueError("Ollama /api/ps response must contain a models array.")

    models: list[LoadedModelMemory] = []
    for item in payload["models"]:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name") or item.get("model")
        name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else "unknown"
        raw_model = item.get("model")
        model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
        raw_digest = item.get("digest")
        digest = raw_digest.strip() if isinstance(raw_digest, str) and raw_digest.strip() else None
        raw_expiry = item.get("expires_at")
        expires_at = raw_expiry.strip() if isinstance(raw_expiry, str) and raw_expiry.strip() else None
        details = item.get("details")
        detail_pairs = tuple(sorted(
            (str(key), str(value))
            for key, value in details.items()
            if isinstance(key, str) and isinstance(value, (str, int, float, bool))
        )) if isinstance(details, dict) else ()
        models.append(LoadedModelMemory(
            name=name,
            model=model,
            digest=digest,
            size_bytes=_non_negative_int(item.get("size")),
            size_vram_bytes=_non_negative_int(item.get("size_vram")),
            context_length=_non_negative_int(item.get("context_length")),
            expires_at=expires_at,
            details=detail_pairs,
        ))

    timestamp = observed_at or datetime.now(timezone.utc).isoformat()
    return OllamaRuntimeSnapshot(models=tuple(models), observed_at=timestamp)
