from __future__ import annotations

"""Evidence-backed model capability profiles for local inference providers."""

from dataclasses import dataclass
import re
from typing import Any


def _positive_context_window(model_info: Any) -> int | None:
    if not isinstance(model_info, dict):
        return None
    values = [
        value for key, value in model_info.items()
        if isinstance(key, str)
        and (key == "context_length" or key.endswith(".context_length"))
        and isinstance(value, int) and not isinstance(value, bool) and value > 0
    ]
    return min(values) if values else None


def _parameter_billions(details: Any) -> float | None:
    if not isinstance(details, dict):
        return None
    value = details.get("parameter_size")
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([BM])\s*", value, re.IGNORECASE)
    if not match:
        return None
    amount = float(match.group(1))
    return amount if match.group(2).upper() == "B" else amount / 1000.0


@dataclass(frozen=True, slots=True)
class ModelCapabilityProfile:
    """Facts reported by the local runtime; absence is represented as unknown."""

    model: str
    family: str | None = None
    parameter_billions: float | None = None
    quantization: str | None = None
    context_window: int | None = None
    capabilities: tuple[str, ...] = ()
    tool_calling: bool | None = None
    vision: bool | None = None
    embeddings: bool | None = None
    structured_output: bool | None = None
    metadata_available: bool = False
    evidence: tuple[tuple[str, str], ...] = ()

    @property
    def strengths(self) -> tuple[str, ...]:
        return tuple(
            name for name, supported in (
                ("tool_calling", self.tool_calling),
                ("vision", self.vision),
                ("embeddings", self.embeddings),
                ("structured_output", self.structured_output),
            ) if supported is True
        )

    @classmethod
    def unknown(cls, model: str) -> "ModelCapabilityProfile":
        return cls(model=model)

    @classmethod
    def from_ollama_show(
        cls, model: str, data: dict[str, Any]
    ) -> "ModelCapabilityProfile":
        details = data.get("details") if isinstance(data, dict) else None
        model_info = data.get("model_info") if isinstance(data, dict) else None
        raw_capabilities = data.get("capabilities") if isinstance(data, dict) else None
        capabilities = tuple(sorted({
            item.strip().casefold()
            for item in raw_capabilities
            if isinstance(item, str) and item.strip()
        })) if isinstance(raw_capabilities, list) else ()
        family = details.get("family") if isinstance(details, dict) else None
        quantization = details.get("quantization_level") if isinstance(details, dict) else None
        family = family.strip() if isinstance(family, str) and family.strip() else None
        quantization = quantization.strip() if isinstance(quantization, str) and quantization.strip() else None
        capability_set = set(capabilities)
        evidence = []
        if isinstance(raw_capabilities, list):
            evidence.append(("capabilities", "ollama_api_show"))
        if _positive_context_window(model_info) is not None:
            evidence.append(("context_window", "ollama_model_info"))
        if _parameter_billions(details) is not None:
            evidence.append(("parameter_billions", "ollama_details"))
        if family:
            evidence.append(("family", "ollama_details"))
        if quantization:
            evidence.append(("quantization", "ollama_details"))
        return cls(
            model=model,
            family=family,
            parameter_billions=_parameter_billions(details),
            quantization=quantization,
            context_window=_positive_context_window(model_info),
            capabilities=capabilities,
            tool_calling=("tools" in capability_set) if isinstance(raw_capabilities, list) else None,
            vision=("vision" in capability_set) if isinstance(raw_capabilities, list) else None,
            embeddings=("embedding" in capability_set or "embeddings" in capability_set) if isinstance(raw_capabilities, list) else None,
            # Ollama's advertised capability list does not currently prove JSON
            # schema adherence; keep this unknown until a separate behavioral probe.
            structured_output=None,
            metadata_available=True,
            evidence=tuple(evidence),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "family": self.family,
            "parameter_billions": self.parameter_billions,
            "quantization": self.quantization,
            "context_window": self.context_window,
            "capabilities": list(self.capabilities),
            "tool_calling": self.tool_calling,
            "vision": self.vision,
            "embeddings": self.embeddings,
            "structured_output": self.structured_output,
            "strengths": list(self.strengths),
            "metadata_available": self.metadata_available,
            "evidence": {key: source for key, source in self.evidence},
        }
