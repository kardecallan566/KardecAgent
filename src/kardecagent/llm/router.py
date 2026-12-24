from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from typing import Any, Callable, Protocol
from threading import RLock

from .model_registry import ModelCapabilityRegistry, ModelRequirements
from .provider_contract import validate_chat_response

logger = logging.getLogger(__name__)


def _provider_id(client: object) -> str:
    declared = getattr(client, "provider_name", None)
    return declared.strip().casefold() if isinstance(declared, str) and declared.strip() else type(client).__name__.casefold()


class ChatClient(Protocol):
    model: str

    def chat(self, messages: list[dict[str, Any]], *, temperature: float = 0.2): ...


@dataclass(frozen=True)
class RoutingDecision:
    tier: str
    model: str
    reason: str

@dataclass(frozen=True)
class ModelSwitchRequest:
    current_model: str
    target_model: str
    reason: str
    trigger: str = "capability"

    @property
    def security_level(self) -> str:
        return "normal"

    def format_for_review(self) -> str:
        return (
            "Solicitação de troca de modelo\n"
            f"Modelo atual: {self.current_model}\n"
            f"Modelo sugerido: {self.target_model}\n"
            f"Motivo: {self.reason}\n"
            f"Gatilho: {self.trigger}\n"
            "A conversa e as evidências da tarefa serão preservadas. "
            "Nenhuma troca ocorrerá sem aprovação."
        )


class EscalatingLLMClient:
    """Bounded model escalation that never changes models without explicit consent."""

    def __init__(
        self,
        primary: ChatClient,
        alternatives: list[ChatClient] | None = None,
        *,
        alternatives_provider: Callable[[], list[ChatClient]] | None = None,
    ) -> None:
        self.clients = [primary, *(alternatives or [])]
        self.alternatives_provider = alternatives_provider
        self.active_index = 0
        self.approval_callback: Callable[[ModelSwitchRequest], bool] | None = None
        self._lock = RLock()
        self.last_switch: dict[str, str] | None = None
        self._switch_used = False
        self.capability_registry = ModelCapabilityRegistry()

    @property
    def model(self) -> str:
        return str(getattr(self.clients[self.active_index], "model", "unknown"))

    def set_approval_callback(self, callback: Callable[[ModelSwitchRequest], bool] | None) -> None:
        with self._lock:
            self.approval_callback = callback
            # Each task starts from the configured primary model; approvals
            # authorize switches for the current task, not future tasks.
            self.active_index = 0
            self.last_switch = None
            self._switch_used = False
            for client in self.clients:
                setter = getattr(client, "set_approval_callback", None)
                if callable(setter):
                    setter(callback)

    def clear_approval_callback(self) -> None:
        """Revoke future consent prompts without changing the model already selected."""
        with self._lock:
            self.approval_callback = None
            for client in self.clients:
                setter = getattr(client, "set_approval_callback", None)
                if callable(setter):
                    setter(None)

    def refresh_inventory(self) -> list[ChatClient]:
        """Refresh provider-discovered alternatives without changing the active client."""
        with self._lock:
            if self.alternatives_provider is None:
                return list(self.clients)
            try:
                discovered = self.alternatives_provider()
                active_clients = self.clients[: self.active_index + 1]
                active_names = {
                    str(getattr(client, "model", "unknown"))
                    for client in active_clients
                }
                reusable = {
                    str(getattr(client, "model", "unknown")): client
                    for client in self.clients[self.active_index + 1 :]
                }
                refreshed = []
                for candidate in discovered:
                    candidate_name = str(getattr(candidate, "model", "unknown"))
                    if candidate_name in active_names:
                        continue
                    refreshed.append(reusable.get(candidate_name, candidate))
                self.clients = [*active_clients, *refreshed]
            except Exception:
                logger.exception("Could not refresh Ollama model inventory")
            return list(self.clients)

    def plan_task_route(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        output_reserve: int = 512,
    ):
        """Explain the best evidence-backed model for a task without switching."""
        from .model_selection import ModelSelectionPlanner

        self.refresh_inventory()
        planner = ModelSelectionPlanner(self.capability_registry)
        with self._lock:
            clients = tuple(self.clients)
        return planner.plan(
            messages, clients, tools=tools, output_reserve=output_reserve
        )

    def request_task_capability_escalation(
        self,
        messages: list[dict[str, Any]],
        reason: str,
        *,
        tools: list[dict[str, Any]] | None = None,
        output_reserve: int = 512,
    ) -> tuple[bool, ModelSwitchRequest | None]:
        """Ask approval before switching to the best task-compatible candidate."""
        with self._lock:
            if self._switch_used:
                return False, None
        plan = self.plan_task_route(
            messages, tools=tools, output_reserve=output_reserve
        )
        if not plan.has_eligible_candidate:
            return False, None
        with self._lock:
            target_index = next(
                (
                    index for index, client in enumerate(self.clients)
                    if str(getattr(client, "model", "")) == plan.recommended_model
                    and _provider_id(client) == plan.recommended_provider
                ),
                None,
            )
            if target_index is None or target_index == self.active_index:
                return False, None
            current = self.model
            target = str(getattr(self.clients[target_index], "model", "unknown"))
            request = ModelSwitchRequest(
                current, target, reason, trigger="task_capability"
            )
            callback = self.approval_callback
            if callback is None or not bool(callback(request)):
                return False, request
            self.active_index = target_index
            self._switch_used = True
            self.last_switch = {
                "from_model": current,
                "to_model": target,
                "reason": reason,
                "trigger": "task_capability",
            }
            return True, request

    def eligible_clients(self, requirements: ModelRequirements) -> tuple[ChatClient, ...]:
        """Return alternatives whose provider metadata proves every requested capability."""
        self.refresh_inventory()
        eligible: list[ChatClient] = []
        with self._lock:
            candidates = list(enumerate(self.clients[self.active_index + 1 :], self.active_index + 1))
        for _index, candidate in candidates:
            profile = self.capability_registry.discover(_provider_id(candidate), candidate)
            if self.capability_registry.assess(profile, requirements).eligible:
                eligible.append(candidate)
        return tuple(eligible)

    def request_capability_escalation(
        self,
        requirements: ModelRequirements,
        reason: str,
    ) -> tuple[bool, ModelSwitchRequest | None]:
        """Request approval to switch only to an alternative proven to meet requirements."""
        with self._lock:
            if self._switch_used:
                return False, None
            candidates = self.eligible_clients(requirements)
            if not candidates:
                return False, None
            target_client = candidates[0]
            target_index = next(
                index for index, client in enumerate(self.clients)
                if client is target_client
            )
            current = self.model
            target = str(getattr(target_client, "model", "unknown"))
            request = ModelSwitchRequest(current, target, reason, trigger="capability")
            callback = self.approval_callback
            if callback is None or not bool(callback(request)):
                return False, request
            self.active_index = target_index
            self._switch_used = True
            self.last_switch = {
                "from_model": current,
                "to_model": target,
                "reason": reason,
                "trigger": "capability",
            }
            return True, request

    def request_escalation(self, reason: str, *, trigger: str = "capability") -> tuple[bool, ModelSwitchRequest | None]:
        with self._lock:
            if self._switch_used:
                return False, None
            self.refresh_inventory()
            index = next((i for i in range(self.active_index + 1, len(self.clients))
                          if not _tiny_model(getattr(self.clients[i], "model", ""))), None)
            if index is None:
                return False, None
            current = self.model
            target = str(getattr(self.clients[index], "model", "unknown"))
            request = ModelSwitchRequest(current, target, reason, trigger)
            callback = self.approval_callback
            if callback is None or not bool(callback(request)):
                return False, request
            self.active_index = index
            self._switch_used = True
            self.last_switch = {
                "from_model": current,
                "to_model": target,
                "reason": reason,
                "trigger": trigger,
            }
            return True, request

    def chat_with_tools(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, temperature: float = 0.2):
        """Delegate native function calling to the active provider when available."""
        while True:
            with self._lock:
                selected_index = self.active_index
                client = self.clients[selected_index]
            try:
                native = getattr(client, "chat_with_tools", None)
                response = native(messages, tools, temperature=temperature) if callable(native) else client.chat(messages, temperature=temperature)
                response = validate_chat_response(
                    response, provider=_provider_id(client),
                    model=str(getattr(client, "model", "unknown")),
                )
                raw = dict(getattr(response, "raw", {}) or {})
                with self._lock:
                    if self.last_switch:
                        raw["_kardecagent_escalation"] = dict(self.last_switch)
                        self.last_switch = None
                try:
                    return replace(response, raw=raw)
                except TypeError:
                    response.raw = raw
                    return response
            except Exception as exc:
                # Preserve the identity of the provider that actually failed.
                # The executor's pre-call model snapshot may differ if this
                # request was explicitly approved to switch during the call.
                try:
                    setattr(exc, "kardecagent_model", str(getattr(client, "model", "unknown")))
                    setattr(exc, "kardecagent_provider", _provider_id(client))
                except Exception:
                    pass
                if isinstance(exc, RuntimeError) and "not approved" in str(exc).lower():
                    raise
                with self._lock:
                    if self.active_index != selected_index:
                        continue
                    approved, _request = self.request_escalation(
                        f"Falha do modelo {getattr(client, 'model', self.model)}: {type(exc).__name__}: {exc}",
                        trigger="provider_error",
                    )
                if not approved:
                    raise

    def chat(self, messages: list[dict[str, Any]], *, temperature: float = 0.2):
        while True:
            with self._lock:
                selected_index = self.active_index
                client = self.clients[selected_index]
            try:
                # Inference calls remain concurrent. A model switch affects only
                # requests started after the approval, never an in-flight call.
                response = client.chat(messages, temperature=temperature)
                response = validate_chat_response(
                    response, provider=_provider_id(client),
                    model=str(getattr(client, "model", "unknown")),
                )
                raw = dict(getattr(response, "raw", {}) or {})
                with self._lock:
                    if self.last_switch:
                        raw["_kardecagent_escalation"] = dict(self.last_switch)
                        self.last_switch = None
                try:
                    return replace(response, raw=raw)
                except TypeError:
                    response.raw = raw
                    return response
            except Exception as exc:
                if isinstance(exc, RuntimeError) and "not approved" in str(exc).lower():
                    raise
                with self._lock:
                    if self.active_index != selected_index:
                        continue
                    approved, _request = self.request_escalation(
                        f"Falha do modelo {self.model}: {type(exc).__name__}: {exc}",
                        trigger="provider_error",
                    )
                if not approved:
                    raise


def _tiny_model(name: object) -> bool:
    """Below 2B parameters a model cannot drive tools; never offer it as a fallback."""
    match = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)b\b", str(name).lower())
    return bool(match and float(match[1]) < 2)


_COMPLEX_SIGNALS = (
    "implement", "create", "build", "fix", "bug", "refactor", "debug", "code",
    "repository", "project", "test", "security", "architecture", "migrate",
    "optimize", "traceback", "compile", "function", "class", "api", "feature",
    "plan", "change", "modify", "update", "crie", "criar", "implemente",
    "implementar", "corrija", "corrigir", "refatore", "refatorar", "projeto",
    "código", "codigo", "arquivo", "arquivos", "teste", "testes", "segurança",
    "seguranca", "arquitetura", "migre", "migrar", "otimize", "otimizar",
    "erro", "aplicativo", "função", "funcao", "classe", "recurso", "plano",
    "altere", "alterar", "modifique", "modificar", "construa", "construir",
    "adicione", "adicionar",
)
_CODE_OR_PATH = re.compile(
    r"\x60\x60\x60|(?:^|\s)(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]+|\b(?:def|class|function|import)\s+\w+",
    re.IGNORECASE,
)


def _latest_task_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content", "")
        if not isinstance(content, str):
            return str(content)
        try:
            payload = json.loads(content)
        except (TypeError, ValueError):
            return content
        if isinstance(payload, dict):
            task = payload.get("task")
            if isinstance(task, str) and task.strip():
                return task
            instruction = payload.get("instruction")
            if isinstance(instruction, str) and instruction.strip():
                return instruction
        return content
    return ""


class ModelRouter:
    """Deterministic complexity router; it never sends source to an external classifier."""

    def __init__(self, primary_model: str, fast_model: str) -> None:
        self.primary_model = primary_model
        self.fast_model = fast_model

    def decide(self, messages: list[dict[str, Any]]) -> RoutingDecision:
        if not self.fast_model or self.fast_model == self.primary_model:
            return RoutingDecision("primary", self.primary_model, "fast model is not configured")

        system_text = "\n".join(
            str(message.get("content", ""))
            for message in messages
            if message.get("role") == "system"
        ).lower()
        if "kardecagent_planning" in system_text or "planning phase" in system_text or "implementation phase" in system_text:
            return RoutingDecision("primary", self.primary_model, "agent execution phase requires the primary model")

        protocol_markers = ("list_files", "read_file", "search_files", "complete_step", "write_file", "apply_patch", "run_command", "criteria_evidence")
        transcript = "\n".join(str(message.get("content", "")) for message in messages[-6:])
        if any(marker in transcript for marker in protocol_markers):
            return RoutingDecision("primary", self.primary_model, "agent tool protocol detected")

        task = _latest_task_text(messages).strip()
        normalized = task.casefold()
        if not normalized:
            return RoutingDecision("primary", self.primary_model, "no user task available")
        if len(task) > 600 or task.count("\n") >= 4 or _CODE_OR_PATH.search(task):
            return RoutingDecision("primary", self.primary_model, "long or code-oriented request")

        signal = next((word for word in _COMPLEX_SIGNALS if re.search(r"\b" + re.escape(word) + r"\b", normalized)), None)
        if signal:
            return RoutingDecision("primary", self.primary_model, f"software-work signal: {signal}")

        return RoutingDecision("fast", self.fast_model, "short conversational request")

    def chat(self, primary: ChatClient, fast: ChatClient, messages: list[dict[str, Any]], *, temperature: float = 0.2):
        decision = self.decide(messages)
        logger.info("Model route: tier=%s model=%s reason=%s", decision.tier, decision.model, decision.reason)
        selected = fast if decision.tier == "fast" else primary
        fallback_reason = ""
        try:
            response = selected.chat(messages, temperature=temperature)
        except Exception:
            # A route change is a user-visible decision. The adaptive client
            # owns the approval gate and may retry on the primary model.
            raise

        raw = dict(getattr(response, "raw", {}) or {})
        raw["_kardecagent_routing"] = {
            "tier": decision.tier,
            "model": decision.model,
            "reason": decision.reason,
            "fallback": bool(fallback_reason),
        }
        try:
            return replace(response, raw=raw)
        except TypeError:
            response.raw = raw
            return response


class AdaptiveLLMClient:
    """Drop-in chat client that routes short conversation to a fast model."""

    def __init__(self, primary: ChatClient, fast: ChatClient) -> None:
        self.primary = primary
        self.fast = fast
        self.model = primary.model
        self.router = ModelRouter(primary.model, fast.model)
        self.fast_disabled_reason: str | None = None
        self.approval_callback: Callable[[ModelSwitchRequest], bool] | None = None

    def set_approval_callback(self, callback: Callable[[ModelSwitchRequest], bool] | None) -> None:
        self.approval_callback = callback
        self.fast_disabled_reason = None

    def chat(self, messages: list[dict[str, Any]], *, temperature: float = 0.2):
        decision = self.router.decide(messages)
        if decision.tier == "primary":
            return self.primary.chat(messages, temperature=temperature)
        if self.fast_disabled_reason:
            response = self.primary.chat(messages, temperature=temperature)
            raw = dict(getattr(response, "raw", {}) or {})
            raw["_kardecagent_routing"] = {
                "tier": "primary",
                "model": self.primary.model,
                "reason": "fast model disabled after an earlier failure: " + self.fast_disabled_reason,
                "fallback": True,
            }
            return replace(response, raw=raw)
        try:
            response = self.fast.chat(messages, temperature=temperature)
        except Exception as exc:
            request = ModelSwitchRequest(
                self.fast.model,
                self.primary.model,
                f"O modelo rápido falhou: {type(exc).__name__}: {exc}",
                trigger="provider_error",
            )
            if self.approval_callback is None or not self.approval_callback(request):
                raise RuntimeError("Model switch was not approved; the fast-model failure was not retried.") from exc
            self.fast_disabled_reason = str(exc)
            response = self.primary.chat(messages, temperature=temperature)
            raw = dict(getattr(response, "raw", {}) or {})
            raw["_kardecagent_routing"] = {
                "tier": "primary",
                "model": self.primary.model,
                "reason": request.reason,
                "fallback": True,
            }
            raw["_kardecagent_escalation"] = {
                "from_model": self.fast.model,
                "to_model": self.primary.model,
                "reason": request.reason,
                "trigger": "provider_error",
            }
            return replace(response, raw=raw)
        raw = dict(getattr(response, "raw", {}) or {})
        raw["_kardecagent_routing"] = {
            "tier": "fast",
            "model": self.fast.model,
            "reason": decision.reason,
            "fallback": False,
        }
        return replace(response, raw=raw)
