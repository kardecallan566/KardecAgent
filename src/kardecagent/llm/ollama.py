from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class OllamaResponse:
    content: str
    raw: dict[str, Any]


class OllamaClient:
    """Client for Ollama's native local HTTP API."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5-coder:3b",
        timeout: float = 120.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
    ) -> OllamaResponse:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": 2048},
        }
        if any(
            isinstance(message, dict)
            and message.get("role") == "system"
            and "KARDECAGENT_TOOL_JSON" in str(message.get("content", ""))
            for message in messages
        ):
            # Constrained JSON mode improves tool-call reliability for small local models.
            payload["format"] = "json"
        response = httpx.post(
            f"{self.base_url}/api/chat",
            json=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()
        message = data.get("message") or {}
        content = message.get("content", "")
        if not isinstance(content, str):
            raise RuntimeError("Ollama returned non-text content.")
        return OllamaResponse(content=content, raw=data)


    def chat_with_tools(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, temperature: float = 0.2) -> OllamaResponse:
        """Use Ollama's native function-calling interface and normalize its first call."""
        payload = {"model": self.model, "messages": messages, "tools": tools, "stream": False,
                   "options": {"temperature": temperature, "num_predict": 2048}}
        try:
            response = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = str(getattr(exc.response, "text", "")).casefold()
            if exc.response.status_code in {400, 422} and "tool" in detail:
                return self.chat(messages, temperature=temperature)
            raise
        data = response.json()
        message = data.get("message") or {}
        calls = message.get("tool_calls") or []
        if calls:
            function = (calls[0].get("function") or {})
            name = function.get("name")
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = __import__("json").loads(arguments)
                except ValueError:
                    arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            args = dict(arguments)
            plan_step = args.pop("plan_step", None)
            normalized = {"tool": name, "arguments": args}
            if plan_step is not None:
                normalized["plan_step"] = plan_step
            content = __import__("json").dumps(normalized, ensure_ascii=False)
            return OllamaResponse(content=content, raw=data)
        content = message.get("content", "")
        if not isinstance(content, str):
            raise RuntimeError("Ollama returned non-text content.")
        return OllamaResponse(content=content, raw=data)

    def list_models(self) -> list[dict[str, Any]]:
        response = httpx.get(f"{self.base_url}/api/tags", timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        models = data.get("models")
        if not isinstance(models, list):
            raise RuntimeError("Ollama returned an invalid model list.")
        return models

    def show_model(self, model: str | None = None) -> dict[str, Any]:
        """Return Ollama metadata for a model (family, quantization, context, capabilities)."""
        response = httpx.post(
            f"{self.base_url}/api/show",
            json={"model": model or self.model},
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError("Ollama returned invalid model metadata.")
        return data

    def get_model_capabilities(self) -> dict[str, Any]:
        """Translate explicit Ollama /api/show metadata into conservative routing facts."""
        data = self.show_model()
        raw_capabilities = data.get("capabilities")
        capabilities = {
            item.strip().casefold()
            for item in raw_capabilities
            if isinstance(item, str) and item.strip()
        } if isinstance(raw_capabilities, list) else set()
        model_info = data.get("model_info")
        context_values = []
        if isinstance(model_info, dict):
            for key, value in model_info.items():
                if (
                    isinstance(key, str)
                    and (key == "context_length" or key.endswith(".context_length"))
                    and isinstance(value, int)
                    and not isinstance(value, bool)
                    and value > 0
                ):
                    context_values.append(value)
        strengths = ["vision"] if "vision" in capabilities else []
        return {
            "strengths": strengths,
            "context_window": min(context_values) if context_values else None,
            "tool_calling": ("tools" in capabilities) if isinstance(raw_capabilities, list) else None,
            "reasoning_level": "unknown",
            "latency_tier": "unknown",
        }

    def server_version(self) -> str:
        """Return the Ollama server version without loading a model."""
        response = httpx.get(f"{self.base_url}/api/version", timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        version = data.get("version") if isinstance(data, dict) else None
        if not isinstance(version, str) or not version:
            raise RuntimeError("Ollama returned an invalid server version.")
        return version

    def health_check(self) -> OllamaResponse:
        return self.chat(
            [
                {"role": "system", "content": "Reply with exactly: KARDECAGENT_OK"},
                {"role": "user", "content": "Health check."},
            ],
            temperature=0.0,
        )
