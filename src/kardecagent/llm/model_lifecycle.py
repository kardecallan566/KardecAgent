"""Explicit Ollama model residency controls for the M5 cognitive runtime.

Admission and user policy must run before load(). This component only controls
model residency; it never creates an executor or changes task permissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True, slots=True)
class ModelResidencyResult:
    model: str
    operation: str
    success: bool
    detail: str


class OllamaModelLifecycleManager:
    """Warm and unload on-demand models while protecting the persistent brain."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        *,
        brain_model: str,
        timeout: float = 120.0,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be an HTTP(S) URL")
        if not isinstance(brain_model, str) or not brain_model.strip():
            raise ValueError("brain_model must be non-empty text")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.base_url = base_url.rstrip("/")
        self.brain_model = brain_model.strip()
        self.timeout = float(timeout)

    def load(self, model: str, *, keep_alive: str = "10m") -> ModelResidencyResult:
        model = self._model_name(model)
        if model == self.brain_model:
            return self.retain_brain()
        if not isinstance(keep_alive, str) or not keep_alive.strip():
            raise ValueError("keep_alive must be a non-empty Ollama duration")
        return self._request(
            model, "load", {"model": model, "prompt": "", "stream": False, "keep_alive": keep_alive}
        )

    def retain_brain(self) -> ModelResidencyResult:
        """Load the configured brain and ask Ollama to keep it resident indefinitely."""
        return self._request(
            self.brain_model,
            "retain_brain",
            {"model": self.brain_model, "prompt": "", "stream": False, "keep_alive": -1},
        )

    def unload(self, model: str) -> ModelResidencyResult:
        model = self._model_name(model)
        if model == self.brain_model:
            return ModelResidencyResult(model, "unload", False, "persistent_brain_model_cannot_be_unloaded")
        return self._request(
            model, "unload", {"model": model, "prompt": "", "stream": False, "keep_alive": 0}
        )

    @staticmethod
    def _model_name(model: str) -> str:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model must be non-empty text")
        return model.strip()

    def _request(self, model: str, operation: str, payload: dict[str, Any]) -> ModelResidencyResult:
        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            return ModelResidencyResult(model, operation, False, str(exc)[:1000])
        data = response.json()
        if not isinstance(data, dict):
            return ModelResidencyResult(model, operation, False, "Ollama returned an invalid response")
        return ModelResidencyResult(model, operation, True, "accepted_by_ollama")
