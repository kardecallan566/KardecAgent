from __future__ import annotations

import logging
import os
import re
import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..cancellation import run_cancellable
from .context_budget import ContextBudgetManager
from .context_compiler import ContextCompiler
from .cleaner import extract_json_payload
from .model_capabilities import ModelCapabilityProfile
from .hardware import HardwareSnapshot, ModelFitEstimate, estimate_model_fit
from .runtime_telemetry import OllamaRuntimeSnapshot, parse_ollama_ps_response
from .ollama_service import OllamaServiceManager


@dataclass
class OllamaResponse:
    content: str
    raw: dict[str, Any]


class OllamaClient:
    """Client for Ollama's native local HTTP API."""

    provider_name = "ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen3.5:4b",
        timeout: float = 120.0,
        context_budget_manager: ContextBudgetManager | None = None,
        service_manager: OllamaServiceManager | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.context_budget_manager = context_budget_manager or ContextBudgetManager()
        self.service_manager = service_manager or OllamaServiceManager(self.base_url)
        self._context_profile: dict[str, Any] | None = None
        self._capability_profile: ModelCapabilityProfile | None = None
        self._model_metadata: dict[str, Any] | None = None

    def _request(self, method: str, path: str, **kwargs):
        """Issue one API request; recover once only from a refused local connection."""
        url = f"{self.base_url}/{path.lstrip('/')}"
        request = getattr(httpx, method)
        try:
            response = request(url, **kwargs)
            return response
        except httpx.ConnectError as exc:
            recovery = self.service_manager.ensure_running()
            if not recovery.started and not recovery.already_running:
                raise RuntimeError(
                    "Ollama is not reachable and automatic startup did not succeed: "
                    + recovery.detail
                ) from exc
            try:
                response = request(url, **kwargs)
                return response
            except httpx.ConnectError as retry_exc:
                raise RuntimeError(
                    "Ollama was started or detected, but the original API request "
                    "still could not connect. " + recovery.detail
                ) from retry_exc

    def _get(self, path: str, **kwargs):
        return self._request("get", path, **kwargs)

    def _post(self, path: str, **kwargs):
        response = run_cancellable(lambda: self._request("post", path, **kwargs))
        status = getattr(response, "status_code", 200)
        if (path == "/api/chat" and status == 400 and (kwargs.get("json") or {}).get("think")
                and "think" in str(getattr(response, "text", "")).lower()):
            payload = {key: value for key, value in kwargs["json"].items() if key != "think"}
            return run_cancellable(lambda: self._request("post", path, **{**kwargs, "json": payload}))
        if path != "/api/chat" or not isinstance(status, int) or status < 500:
            return response
        # Usually the model ran out of memory or rejected an option: try once lighter.
        logging.getLogger(__name__).warning(
            "Ollama %s for %s: %s", status, self.model, str(getattr(response, "text", ""))[:300])
        payload = dict(kwargs.get("json") or {})
        payload.pop("think", None)
        options = dict(payload.get("options") or {})
        if isinstance(options.get("num_ctx"), int):
            options["num_ctx"] = max(4096, options["num_ctx"] // 2)
            payload["options"] = options
        return run_cancellable(lambda: self._request("post", path, **{**kwargs, "json": payload}))

    def _request_timeout(self, deadline: float) -> float:
        """Return the remaining wall-clock budget shared by all protocol attempts."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(
                f"Ollama model {self.model!r} exceeded the total request deadline "
                f"of {self.timeout:g} seconds across protocol attempts."
            )
        return min(float(self.timeout), remaining)

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        _deadline: float | None = None,
    ) -> OllamaResponse:
        deadline = _deadline if _deadline is not None else time.monotonic() + self.timeout
        prepared, budget_info = self.prepare_context(messages)
        effective_output_reserve = budget_info.get(
            "effective_output_reserve", budget_info["output_reserve"]
        )
        if effective_output_reserve < 64:
            compaction = budget_info.get("optional_context_compaction", {})
            raise RuntimeError(
                f"Ollama model {self.model!r} has insufficient safe output-token headroom "
                f"({effective_output_reserve} tokens; prompt={budget_info.get('prompt_tokens', 'unknown')}, "
                f"input_limit={budget_info.get('input_limit', 'unknown')}, "
                f"working_limit={budget_info.get('working_limit', 'unknown')}, "
                f"remaining_overflow={budget_info.get('remaining_overflow_tokens', 'unknown')}, "
                f"compaction_passes={compaction.get('passes', 'unknown')}). "
                "The request was blocked before reaching Ollama because required context still exceeds "
                "the active model budget after optional-context compaction. Reduce optional context or "
                "resume with a fresh, bounded task context; do not blindly retry or silently switch models."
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
            "think": os.getenv("KARDECAGENT_THINK") == "1",
            "options": options,
        }
        if any(
            isinstance(message, dict)
            and message.get("role") == "system"
            and "KARDECAGENT_TOOL_JSON" in str(message.get("content", ""))
            for message in messages
        ):
            payload["format"] = "json"
        response = self._post("/api/chat",
            json=payload,
            timeout=self._request_timeout(deadline),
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
            response = self._post("/api/chat",
                json=retry_payload,
                timeout=self._request_timeout(deadline),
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
                    response = self._post("/api/chat",
                        json=retry_payload,
                        timeout=self._request_timeout(deadline),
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
        data["_kardecagent_request_deadline"] = {
            "configured_seconds": self.timeout,
            "scope": "native_tool_call_and_all_fallback_attempts",
        }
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
        deadline = time.monotonic() + self.timeout
        prepared, budget_info = self.prepare_context(
            messages,
            reserved_tokens=self.context_budget_manager.estimate_tokens(
                json.dumps(tools, separators=(",", ":"))
            ),
        )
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
            "think": os.getenv("KARDECAGENT_THINK") == "1",
            "options": options,
        }
        try:
            response = self._post("/api/chat", json=payload, timeout=self._request_timeout(deadline)
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = str(getattr(exc.response, "text", "")).casefold()
            if exc.response.status_code in {400, 422} and "tool" in detail:
                return self.chat(messages, temperature=temperature, _deadline=deadline)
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
                fallback = self.chat(
                    retry_messages, temperature=temperature, _deadline=deadline
                )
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
                fallback.raw["_kardecagent_request_deadline"] = {
                    "configured_seconds": self.timeout,
                    "scope": "native_tool_call_and_all_fallback_attempts",
                }
                fallback.raw["_kardecagent_tool_fallback"] = {
                    "reason": "native_tool_call_missing_or_non_executable_content",
                    "attempts": 1,
                }
                return fallback
        data["_kardecagent_context_budget"] = budget_info
        data["_kardecagent_request_deadline"] = {
            "configured_seconds": self.timeout,
            "scope": "native_tool_call_and_all_fallback_attempts",
        }
        return OllamaResponse(content=content, raw=data)

    def prepare_context(
        self, messages: list[dict[str, Any]], *, reserved_tokens: int = 0
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Measure every Ollama request and trim only explicitly ephemeral turns."""
        capability_profile = self.get_model_capability_profile()
        profile = self.get_context_profile()
        task_type, task_type_source = ContextCompiler.task_type_from_messages(messages)
        initial_measurement = self.context_budget_manager.measure_for_profile(messages, capability_profile)
        context_compilation = ContextCompiler.compile(
            input_limit=max(1, initial_measurement.budget.input_limit - reserved_tokens),
            configured_budgets=self.context_budget_manager.source_budgets,
            task_type=task_type,
            metadata_source=task_type_source,
        )
        structured_messages, source_budget_reports = (
            self.context_budget_manager.trim_structured_context(
                messages,
                input_limit=max(1, initial_measurement.budget.input_limit - reserved_tokens),
                task_type=task_type,
                metadata_source=task_type_source,
            )
        )
        measurement = self.context_budget_manager.measure_for_profile(structured_messages, capability_profile)
        prepared, removed = self.context_budget_manager.trim_ephemeral(
            structured_messages,
            input_limit=max(1, measurement.budget.input_limit - reserved_tokens),
        )
        prepared, compaction_report = self.context_budget_manager.compact_optional_context(
            prepared,
            input_limit=max(1, measurement.budget.input_limit - reserved_tokens),
        )
        final_measurement = self.context_budget_manager.measure_for_profile(prepared, capability_profile)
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
            clean.pop("kardecagent_task_type", None)
            api_messages.append(clean)
        available_output_tokens = max(
            0,
            final_measurement.budget.working_limit
            - final_measurement.prompt_tokens
            - reserved_tokens
            - final_measurement.budget.safety_margin,
        )
        effective_output_reserve = min(
            final_measurement.budget.output_reserve,
            available_output_tokens,
        )
        info = {
            "model": self.model,
            "task_type": task_type,
            "task_type_source": task_type_source,
            "context_compiler": context_compilation.as_dict(),
            "context_window": profile.get("context_window"),
            "context_window_source": profile.get("context_window_source"),
            "parameter_billions": profile.get("parameter_billions"),
            "metadata_available": profile.get("metadata_available", False),
            "ollama_template_status": profile.get("ollama_template_status", "unknown"),
            "prompt_tokens": final_measurement.prompt_tokens + reserved_tokens,
            "tool_schema_tokens": reserved_tokens,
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
            "initial_overflow_tokens": initial_measurement.overflow_tokens,
            "overflow_tokens": final_measurement.overflow_tokens,
            "remaining_overflow_tokens": final_measurement.overflow_tokens,
            "removed_ephemeral_message_indexes": list(removed),
            "removed_ephemeral_sources": removed_sources,
            "source_budget_reports": source_budget_reports,
            "optional_context_compaction": compaction_report,
            "compaction_overflow_tokens": compaction_report["overflow_tokens"],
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
        """Compatibility view over the canonical evidence-backed model profile."""
        profile = self.get_model_capability_profile(refresh=refresh)
        evidence = dict(profile.evidence)
        return {
            "context_window": profile.context_window,
            "context_window_source": evidence.get("context_window", "unknown"),
            "parameter_billions": profile.parameter_billions,
            "metadata_available": profile.metadata_available,
            # This is Ollama's /api/show Modelfile template field, not proof
            # that the model manifest contains tokenizer.chat_template.
            "ollama_template_status": (
                "unknown" if self._model_metadata is None
                else "available" if isinstance(self._model_metadata.get("template"), str)
                and bool(self._model_metadata["template"].strip())
                else "missing"
            ),
        }

    def list_running_models(self) -> dict[str, Any]:
        """Return the live Ollama /api/ps payload without caching stale observations."""
        response = self._get("/api/ps", timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise RuntimeError("Ollama returned an invalid running-model list.")
        return data

    def get_runtime_memory_snapshot(self) -> OllamaRuntimeSnapshot:
        """Measure loaded-model memory and context from the local Ollama daemon."""
        return parse_ollama_ps_response(self.list_running_models())

    def get_model_fit_estimate(
        self,
        hardware: HardwareSnapshot,
        *,
        context_tokens: int | None = None,
        kv_cache_type: str = "f16",
    ) -> ModelFitEstimate:
        """Combine reported model metadata with hardware and optional KV-cache estimate."""
        profile = self.get_model_capability_profile()
        model_info = (
            self._model_metadata.get("model_info")
            if isinstance(self._model_metadata, dict) else None
        )
        return estimate_model_fit(
            profile,
            hardware,
            context_tokens=context_tokens,
            model_info=model_info,
            kv_cache_type=kv_cache_type,
        )

    def list_models(self) -> list[dict[str, Any]]:
        response = self._get("/api/tags", timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        models = data.get("models")
        if not isinstance(models, list):
            raise RuntimeError("Ollama returned an invalid model list.")
        return models

    def get_model_digest(self) -> str | None:
        """Return the exact Ollama manifest digest for the currently selected model."""
        for item in self.list_models():
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            digest = item.get("digest")
            if name == self.model and isinstance(digest, str) and digest.strip():
                return digest.strip()
        return None

    def show_model(self, model: str | None = None) -> dict[str, Any]:
        """Return Ollama metadata for a model (family, quantization, context, capabilities)."""
        response = self._post("/api/show",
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
            self._model_metadata = None
            profile = ModelCapabilityProfile.unknown(self.model)
        else:
            self._model_metadata = metadata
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
        response = self._get("/api/version", timeout=self.timeout)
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
