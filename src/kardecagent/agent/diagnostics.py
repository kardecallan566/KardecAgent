from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable


class FailureCategory(str, Enum):
    MODEL_PROTOCOL = "model_protocol"
    MODEL_PROVIDER = "model_provider"
    MODEL_CONTEXT_EXHAUSTED = "model_context_exhausted"
    MODEL_EMPTY_RESPONSE = "model_empty_response"
    MODEL_OUTPUT_TRUNCATED = "model_output_truncated"
    TOOL_PROTOCOL = "tool_protocol"
    TOOL_EXECUTION = "tool_execution"
    VERIFICATION = "verification"
    RECOVERY_CONFLICT = "recovery_conflict"
    ITERATION_LIMIT = "iteration_limit"
    PLAN = "plan"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FailureDiagnostic:
    """Actionable, serializable explanation for an unsuccessful agent execution."""

    category: FailureCategory
    message: str
    retryable: bool = False
    source_event: str | None = None
    error: str | None = None
    tool: str | None = None
    iteration: int | None = None
    plan_step: int | None = None
    details: dict[str, Any] = field(default_factory=dict)
    recovery_strategy: str = "manual_review"
    recovery_guidance: str = "Interrompa a repetição automática e solicite revisão com a evidência original."

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["category"] = self.category.value
        return payload


_TRANSIENT_MARKERS = (
    "timed out",
    "timeout",
    "temporarily unavailable",
    "temporary failure",
    "connection reset",
    "connection refused",
    "connection error",
    "rate limit",
    "too many requests",
    "http 429",
    "http 502",
    "http 503",
    "http 504",
)


def _is_transient(error: str | None) -> bool:
    normalized = (error or "").casefold()
    return any(marker in normalized for marker in _TRANSIENT_MARKERS)


def diagnose_failure(
    events: Iterable[Any],
    status: str,
    *,
    fallback_message: str | None = None,
) -> FailureDiagnostic:
    """Select the most useful failure event without hiding its original error.

    The retryable flag is advisory only; this function never retries or changes
    task state. Callers remain responsible for approval and side-effect safety.
    """
    all_events = list(events)
    event_list = list(all_events)
    retry_markers = [
        index for index, event in enumerate(event_list)
        if getattr(event, "event_type", None) in {
            "subtask_resume_retry_started", "resume_retry_started"
        }
    ]
    if retry_markers:
        event_list = event_list[retry_markers[-1] + 1:]
    priorities = (
        ("model_request_failed", FailureCategory.MODEL_PROVIDER),
        ("plan_execution_stalled", FailureCategory.PLAN),
        # Prefer the underlying execution failure over a later rollback failure.
        ("model_protocol_stalled", FailureCategory.MODEL_PROTOCOL),
        ("tool_error", FailureCategory.TOOL_EXECUTION),
        ("model_error", FailureCategory.MODEL_PROTOCOL),
        ("verification_failed", FailureCategory.VERIFICATION),
        ("recovery_failed", FailureCategory.RECOVERY_CONFLICT),
        ("max_iterations", FailureCategory.ITERATION_LIMIT),
        ("plan_error", FailureCategory.PLAN),
    )
    selected = None
    category = FailureCategory.UNKNOWN
    for event_type, candidate_category in priorities:
        matches = [event for event in event_list if getattr(event, "event_type", None) == event_type]
        if matches:
            selected = matches[-1]
            category = candidate_category
            break

    if selected is None:
        message = fallback_message or f"Execution ended with status: {status}."
        return FailureDiagnostic(category, message, source_event=None)

    data = getattr(selected, "data", {}) or {}
    error = data.get("error")
    message = str(error or getattr(selected, "message", "") or fallback_message or
                  f"Execution ended with status: {status}.")
    normalized = message.casefold()
    if any(marker in normalized for marker in (
        "insufficient safe output-token headroom", "no safe output-token headroom",
        "context length", "prompt is too large", "context window exceeded",
    )):
        category = FailureCategory.MODEL_CONTEXT_EXHAUSTED
        recovery_strategy = "compact_optional_context"
    elif any(marker in normalized for marker in (
        "returned an empty response", "empty assistant response", "empty model response",
        "returned an empty message",
    )):
        category = FailureCategory.MODEL_EMPTY_RESPONSE
        recovery_strategy = "stop_and_report_empty_model_output"
    elif any(marker in normalized for marker in (
        "done_reason=length", "maximum generation length", "output was truncated",
        "max_tokens limit", "reached the token limit", "generation limit",
        "limite de geração", "limite de tokens",
    )):
        category = FailureCategory.MODEL_OUTPUT_TRUNCATED
        recovery_strategy = "reduce_response_scope_without_model_switch"
    elif category is FailureCategory.MODEL_PROTOCOL and any(marker in normalized for marker in (
        "exactly one action", "invalid tool call", "tool-call envelope", "tool call schema",
    )):
        category = FailureCategory.TOOL_PROTOCOL
        recovery_strategy = "inspect_tool_contract_once"
    elif category is FailureCategory.MODEL_PROVIDER and _is_transient(str(error or message)):
        recovery_strategy = "retry_same_provider_once"
    elif category is FailureCategory.TOOL_EXECUTION and _is_transient(str(error or message)):
        recovery_strategy = "retry_idempotent_tool_once"
    elif category is FailureCategory.VERIFICATION:
        recovery_strategy = "inspect_failed_check_and_apply_scoped_fix"
    elif category is FailureCategory.ITERATION_LIMIT:
        recovery_strategy = "resume_approved_plan_from_last_verified_step"
    elif category is FailureCategory.RECOVERY_CONFLICT:
        recovery_strategy = "stop_and_request_workspace_conflict_resolution"
    else:
        recovery_strategy = "manual_review"
    guidance_by_strategy = {
        "compact_optional_context": "O contexto disponível ficou insuficiente. Preserve a instrução atual e as evidências canônicas; compacte apenas histórico e contexto opcional ou divida a tarefa em etapas.",
        "stop_and_report_empty_model_output": "O modelo devolveu uma resposta vazia. Nenhuma ação será considerada concluída; não repita o mesmo pedido indefinidamente nem troque de modelo sem aprovação.",
        "reduce_response_scope_without_model_switch": "A geração foi interrompida pelo limite. Reduza a saída ou divida a etapa mantendo o modelo atual; não descarte evidências obrigatórias.",
        "inspect_tool_contract_once": "A resposta não respeitou o contrato de ferramenta. Valide o esquema e use no máximo um fallback de protocolo suportado; não repita o mesmo envelope inválido.",
        "retry_same_provider_once": "A falha parece transitória. Uma única repetição no mesmo provedor só é segura quando a operação é idempotente e o orçamento de retry permite.",
        "retry_idempotent_tool_once": "A ferramenta falhou por uma condição transitória. Repita uma vez apenas se não houver efeito externo parcial ou duplicação.",
        "inspect_failed_check_and_apply_scoped_fix": "Inspecione a saída do teste que falhou e corrija somente o escopo aprovado; execute novamente a verificação específica.",
        "resume_approved_plan_from_last_verified_step": "Retome o plano já aprovado a partir da última etapa verificada, sem criar um novo plano nem ampliar o escopo.",
        "stop_and_request_workspace_conflict_resolution": "O workspace mudou desde a auditoria. Interrompa rollback/retry e peça resolução do conflito antes de tocar nos arquivos.",
        "manual_review": "Interrompa a repetição automática e solicite revisão com a evidência original.",
    }
    recovery_guidance = guidance_by_strategy[recovery_strategy]
    details: dict[str, Any] = {}
    for key in ("repeated_count", "conflict_paths", "recovery_id", "limit", "resume_step"):
        if key in data:
            details[key] = data[key]
    related_recovery = next(
        (event for event in reversed(all_events)
         if getattr(event, "event_type", None) == "recovery_failed"),
        None,
    )
    if related_recovery is not None and related_recovery is not selected:
        recovery_data = getattr(related_recovery, "data", {}) or {}
        if recovery_data.get("conflict_paths"):
            details["recovery_conflict_paths"] = recovery_data["conflict_paths"]

    return FailureDiagnostic(
        category=category,
        message=message,
        retryable=_is_transient(str(error or message)),
        source_event=getattr(selected, "event_type", None),
        error=str(error) if error is not None else None,
        tool=str(data["tool"]) if data.get("tool") is not None else None,
        iteration=getattr(selected, "iteration", None),
        plan_step=data.get("plan_step") if isinstance(data.get("plan_step"), int) else None,
        details=details,
        recovery_strategy=recovery_strategy,
        recovery_guidance=recovery_guidance,
    )
