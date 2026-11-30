from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from .context_budget import ContextBudgetManager
from .cleaner import extract_json_payload
from .model_capabilities import ModelCapabilityProfile


@dataclass
class OllamaResponse:
    content: str
    raw: dict[str, Any]


class OllamaClient:
    """Client for Ollama's native local HTTP API."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen3.5:4b",
        timeout: float = 120.0,
        context_budget_manager: ContextBudgetManager | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.context_budget_manager = context_budget_manager or ContextBudgetManager()
        self._context_profile: dict[str, Any] | None = None
        self._capability_profile: ModelCapabilityProfile | None = None

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
    ) -> OllamaResponse:
        prepared, budget_info = self.prepare_context(messages)
        effective_output_reserve = budget_info.get(
            "effective_output_reserve", budget_info["output_reserve"]
        )
        if effective_output_reserve < 64:
            raise RuntimeError(
                f"Ollama model {self.model!r} has insufficient safe output-token headroom "
                f"({effective_output_reserve} tokens; prompt={budget_info.get('prompt_tokens', 'unknown')}, "
                f"working_limit={budget_info.get('working_limit', 'unknown')}). "
                "Reduce optional context or start a fresh conversation."
            )
        options = {
            "temperature": temperature,
            "num_predict": effective_output_reserve,
        }
        if budget_info["context_window"] is not None:
            # Apply a bounded runtime context only when /api/show supplies an
            # authoritative model limit; never increase an unknown model's allocation.
            options["num_ctx"] = budget_info["working_limit"]
        payload = {
            "model": self.model,
            "messages": prepared,
            "stream": False,
            "options": options,
        }
        if any(
            isinstance(message, dict)
            and message.get("role") == "system"
            and "KARDECAGENT_TOOL_JSON" in str(message.get("content", ""))
            for message in messages
        ):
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
        # Some local model templates return HTTP 200 with an empty body when
        # constrained JSON mode is unsupported or incompatible. Retry once
        # without the provider-side format constraint, preserving the prompt.
        empty_length_observed = False
        if not content.strip():
            initial_reason = data.get("done_reason") or message.get("done_reason") or "unknown"
            empty_length_observed = str(initial_reason).casefold() == "length"
        if not content.strip() and payload.get("format") == "json":
            retry_payload = dict(payload)
            retry_payload.pop("format", None)
            response = httpx.post(
                f"{self.base_url}/api/chat",
                json=retry_payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
            message = data.get("message") or {}
            content = message.get("content", "")
            if not isinstance(content, str):
                raise RuntimeError("Ollama returned non-text content.")
        length_retry = None
        if not content.strip():
            done_reason = data.get("done_reason") or message.get("done_reason") or "unknown"
            if empty_length_observed or str(done_reason).casefold() == "length":
                # Retry exactly once on the same model and same prepared prompt.
                # The larger generation budget is bounded by measured context
                # headroom and a conservative fraction of the model working limit.
                working_limit = budget_info.get("working_limit", 0)
                prompt_tokens = budget_info.get("prompt_tokens", working_limit)
                safety_margin = budget_info.get("safety_margin", 0)
                current_predict = payload["options"]["num_predict"]
                available_predict = max(0, working_limit - prompt_tokens - safety_margin)
                retry_predict = min(int(working_limit * 0.40), available_predict)
                if isinstance(retry_predict, int) and retry_predict > current_predict:
                    retry_payload = dict(payload)
                    retry_options = dict(payload.get("options", {}))
                    retry_options["num_predict"] = retry_predict
                    retry_payload["options"] = retry_options
                    retry_payload.pop("format", None)
                    response = httpx.post(
                        f"{self.base_url}/api/chat",
                        json=retry_payload,
                        timeout=self.timeout,
                    )
                    response.raise_for_status()
                    data = response.json()
                    message = data.get("message") or {}
                    content = message.get("content", "")
                    if not isinstance(content, str):
                        raise RuntimeError("Ollama returned non-text content.")
                    length_retry = {
                        "attempts": 1,
                        "previous_num_predict": current_predict,
                        "retry_num_predict": retry_predict,
                        "same_model": self.model,
                        "same_prepared_context": True,
                        "available_predict_headroom": available_predict,
                    }
                if not content.strip():
                    final_reason = data.get("done_reason") or message.get("done_reason") or done_reason
                    headroom_note = (
                        " A single bounded retry was attempted."
                        if length_retry is not None
                        else " No safe output-token headroom was available for a retry."
                    )
                    raise RuntimeError(
                        f"Ollama model {self.model!r} returned an empty response "
                        f"(done_reason={final_reason}).{headroom_note}"
                    )
            else:
                raise RuntimeError(
                    f"Ollama model {self.model!r} returned an empty response "
                    f"(done_reason={done_reason})."
                )
        data["_kardecagent_context_budget"] = budget_info
        if length_retry is not None:
            data["_kardecagent_length_retry"] = length_retry
        return OllamaResponse(content=content, raw=data)

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
    ) -> OllamaResponse:
        """Use Ollama's native function-calling interface and normalize its first call."""
        prepared, budget_info = self.prepare_context(messages)
        effective_output_reserve = budget_info.get(
            "effective_output_reserve", budget_info["output_reserve"]
        )
        if effective_output_reserve < 64:
            raise RuntimeError(
                f"Ollama model {self.model!r} has insufficient safe output-token headroom "
                f"({effective_output_reserve} tokens; prompt={budget_info.get('prompt_tokens', 'unknown')}, "
                f"working_limit={budget_info.get('working_limit', 'unknown')}). "
                "Reduce optional context or start a fresh conversation."
            )
        options = {
            "temperature": temperature,
            "num_predict": effective_output_reserve,
        }
        if budget_info["context_window"] is not None:
            options["num_ctx"] = budget_info["working_limit"]
        payload = {
            "model": self.model,
            "messages": prepared,
            "tools": tools,
            "stream": False,
            "options": options,
        }
        try:
            response = httpx.post(
                f"{self.base_url}/api/chat", json=payload, timeout=self.timeout
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = str(getattr(exc.response, "text", "")).casefold()
            if exc.response.status_code in {400, 422} and "tool" in detail:
                return self.chat(messages, temperature=temperature)
            raise
        data = response.json()
        message = data.get("message") or {}
        calls = message.get("tool_calls") or []
        if not isinstance(calls, list):
            raise RuntimeError("Ollama returned native tool_calls in an invalid non-list format.")
        if len(calls) > 1:
            raise RuntimeError(
                f"Ollama model {self.model!r} returned {len(calls)} native tool calls; "
                "KardecAgent accepts exactly one action per execution turn."
            )
        if calls:
            call = calls[0]
            if not isinstance(call, dict):
                raise RuntimeError("Ollama returned a malformed native tool call.")
            function = call.get("function") or {}
            if not isinstance(function, dict):
                raise RuntimeError("Ollama returned a malformed native tool function.")
            name = function.get("name")
            if not isinstance(name, str) or not name.strip():
                raise RuntimeError("Ollama native tool call is missing a valid function name.")
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = __import__("json").loads(arguments)
                except ValueError as exc:
                    raise RuntimeError("Ollama native tool arguments are not valid JSON.") from exc
            if not isinstance(arguments, dict):
                raise RuntimeError("Ollama native tool arguments must be a JSON object.")
            args = dict(arguments)
            plan_step = args.pop("plan_step", None)
            normalized = {"tool": name, "arguments": args}
            if plan_step is not None:
                normalized["plan_step"] = plan_step
            content = __import__("json").dumps(normalized, ensure_ascii=False)
        else:
            content = message.get("content", "")
            if not isinstance(content, str):
                raise RuntimeError("Ollama returned non-text content.")
            # Some models accept the native tools payload but answer in prose
            # instead of emitting tool_calls. Retry once using KardecAgent's
            # provider-neutral JSON action protocol on the same model.
            action_payload = None
            if content.strip():
                try:
                    action_payload = extract_json_payload(content)
                except Exception:
                    action_payload = None
            valid_action_envelope = (
                isinstance(action_payload, dict)
                and isinstance(action_payload.get("tool"), str)
                and bool(action_payload.get("tool").strip())
                and isinstance(action_payload.get("arguments", {}), dict)
            )
            if not valid_action_envelope:
                retry_messages = list(messages) + [
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": (
                            "Your previous response did not contain an executable tool action. "
                            "Continue the current approved plan step. Return ONLY one JSON object "
                            "with fields tool, arguments, and plan_step. Use a supported tool, "
                            "put named parameters inside arguments, and do not include prose or Markdown. "
                            "Do not claim that an action was executed."
                        ),
                    },
                ]
                fallback = self.chat(retry_messages, temperature=temperature)
                try:
                    fallback_payload = extract_json_payload(fallback.content)
                except Exception as exc:
                    raise RuntimeError(
                        f"Ollama model {self.model!r} did not produce a valid JSON tool action "
                        "after native tool calling and one protocol fallback."
                    ) from exc
                if (
                    not isinstance(fallback_payload, dict)
                    or not isinstance(fallback_payload.get("tool"), str)
                    or not fallback_payload.get("tool", "").strip()
                    or not isinstance(fallback_payload.get("arguments", {}), dict)
                ):
                    raise RuntimeError(
                        f"Ollama model {self.model!r} did not produce a valid JSON tool action "
                        "after native tool calling and one protocol fallback."
                    )
                fallback.raw["_kardecagent_context_budget"] = budget_info
                fallback.raw["_kardecagent_tool_fallback"] = {
                    "reason": "native_tool_call_missing_or_non_executable_content",
                    "attempts": 1,
                }
                return fallback
        data["_kardecagent_context_budget"] = budget_info
        return OllamaResponse(content=content, raw=data)

    def prepare_context(
        self, messages: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Measure every Ollama request and trim only explicitly ephemeral turns."""
        profile = self.get_context_profile()
        initial_measurement = self.context_budget_manager.measure(
            messages,
            context_window=profile.get("context_window"),
            parameter_billions=profile.get("parameter_billions"),
        )
        structured_messages, source_budget_reports = (
            self.context_budget_manager.trim_structured_context(
                messages, input_limit=initial_measurement.budget.input_limit
            )
        )
        measurement = self.context_budget_manager.measure(
            structured_messages,
            context_window=profile.get("context_window"),
            parameter_billions=profile.get("parameter_billions"),
        )
        prepared, removed = self.context_budget_manager.trim_ephemeral(
            structured_messages,
            input_limit=measurement.budget.input_limit,
        )
        final_measurement = self.context_budget_manager.measure(
            prepared,
            context_window=profile.get("context_window"),
            parameter_billions=profile.get("parameter_billions"),
        )
        removed_sources = [
            {
                "message_index": index,
                "source": structured_messages[index].get("kardecagent_context_source", "ephemeral"),
            }
            for index in removed
            if 0 <= index < len(structured_messages)
        ]
        # Internal retention metadata must never be sent to Ollama.
        api_messages = []
        for message in prepared:
            clean = dict(message)
            clean.pop("kardecagent_ephemeral", None)
            clean.pop("kardecagent_context_source", None)
            clean.pop("kardecagent_canonical", None)
            api_messages.append(clean)
        available_output_tokens = max(
            0,
            final_measurement.budget.working_limit
            - final_measurement.prompt_tokens
            - final_measurement.budget.safety_margin,
        )
        effective_output_reserve = min(
            final_measurement.budget.output_reserve,
            available_output_tokens,
        )
        info = {
            "model": self.model,
            "context_window": profile.get("context_window"),
            "context_window_source": profile.get("context_window_source"),
            "parameter_billions": profile.get("parameter_billions"),
            "metadata_available": profile.get("metadata_available", False),
            "prompt_tokens": final_measurement.prompt_tokens,
            "count_kind": final_measurement.count_kind,
            "working_limit": final_measurement.budget.working_limit,
            "runtime_context_window": (
                final_measurement.budget.working_limit
                if profile.get("context_window") is not None else None
            ),
            "input_limit": final_measurement.budget.input_limit,
            "output_reserve": final_measurement.budget.output_reserve,
            "effective_output_reserve": effective_output_reserve,
            "available_output_tokens": available_output_tokens,
            "safety_margin": final_measurement.budget.safety_margin,
            "overflow_tokens": final_measurement.overflow_tokens,
            "removed_ephemeral_message_indexes": list(removed),
            "removed_ephemeral_sources": removed_sources,
            "source_budget_reports": source_budget_reports,
        }
        return api_messages, info

    @staticmethod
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

    def get_context_profile(self, *, refresh: bool = False) -> dict[str, Any]:
        """Read model limits from /api/show; never guess capabilities from a tag."""
        if self._context_profile is not None and not refresh:
            return dict(self._context_profile)
        try:
            data = self.show_model()
        except Exception:
            # Metadata is advisory; an unavailable Ollama /api/show must not
            # prevent local inference. The budget manager then uses its
            # conservative unknown-model profile.
            profile = {
                "context_window": None,
                "context_window_source": "unknown",
                "parameter_billions": None,
                "metadata_available": False,
            }
        else:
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
            profile = {
                "context_window": min(context_values) if context_values else None,
                "context_window_source": "ollama_model_info" if context_values else "unknown",
                "parameter_billions": self._parameter_billions(data.get("details")),
                "metadata_available": True,
            }
        self._context_profile = profile
        return dict(profile)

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

    def get_model_capability_profile(self, *, refresh: bool = False) -> ModelCapabilityProfile:
        """Return evidence-backed capabilities; unknown facts remain unknown."""
        if self._capability_profile is not None and not refresh:
            return self._capability_profile
        try:
            metadata = self.show_model()
        except Exception:
            profile = ModelCapabilityProfile.unknown(self.model)
        else:
            profile = ModelCapabilityProfile.from_ollama_show(self.model, metadata)
        self._capability_profile = profile
        return profile

    def get_model_capabilities(self) -> dict[str, Any]:
        """Compatibility adapter for existing routing consumers."""
        profile = self.get_model_capability_profile()
        return {
            "strengths": list(profile.strengths),
            "context_window": profile.context_window,
            "parameter_billions": profile.parameter_billions,
            "tool_calling": profile.tool_calling,
            "reasoning_level": "unknown",
            "latency_tier": "unknown",
            "family": profile.family,
            "quantization": profile.quantization,
            "capabilities": list(profile.capabilities),
            "structured_output": profile.structured_output,
            "metadata_available": profile.metadata_available,
            "evidence": dict(profile.evidence),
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
