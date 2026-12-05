from __future__ import annotations
from dataclasses import dataclass
from typing import Any
import httpx

@dataclass
class LLMResponse:
    content: str
    raw: dict[str, Any]

class LocalLLMClient:
    """Minimal OpenAI-compatible client for a local inference server."""

    provider_name = "openai-compatible"
    def __init__(self, base_url: str, model: str, api_key: str = "local", timeout: float = 120.0) -> None:
        self.base_url, self.model, self.api_key, self.timeout = base_url.rstrip("/"), model, api_key, timeout


    def chat_with_tools(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, temperature: float = 0.2) -> LLMResponse:
        """Use OpenAI-compatible native function calling and normalize the first call."""
        payload = {"model": self.model, "messages": messages, "temperature": temperature,
                   "tools": tools, "tool_choice": "auto"}
        try:
            response = httpx.post(f"{self.base_url}/chat/completions", json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"}, timeout=self.timeout)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = str(getattr(exc.response, "text", "")).casefold()
            if exc.response.status_code in {400, 422} and "tool" in detail:
                return self.chat(messages, temperature=temperature)
            raise
        data = response.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Local LLM returned no choices.")
        message = choices[0].get("message") or {}
        calls = message.get("tool_calls") or []
        if calls:
            function = calls[0].get("function") or {}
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
            return LLMResponse(content=content, raw=data)
        content = message.get("content", "")
        if not isinstance(content, str):
            raise RuntimeError("Local LLM returned non-text content.")
        return LLMResponse(content=content, raw=data)

    def chat(self, messages: list[dict[str, Any]], *, temperature: float = 0.2) -> LLMResponse:
        payload = {"model": self.model, "messages": messages, "temperature": temperature}
        if any(
            isinstance(message, dict)
            and message.get("role") == "system"
            and "KARDECAGENT_TOOL_JSON" in str(message.get("content", ""))
            for message in messages
        ):
            payload["response_format"] = {"type": "json_object"}
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {self.api_key}"}, timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()
        choices = data.get("choices") or []
        if not choices: raise RuntimeError("Local LLM returned no choices.")
        content = (choices[0].get("message") or {}).get("content", "")
        if not isinstance(content, str): raise RuntimeError("Local LLM returned non-text content.")
        return LLMResponse(content=content, raw=data)
