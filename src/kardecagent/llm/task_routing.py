from __future__ import annotations

"""Runtime integration for evidence-backed task-aware model routing."""

from typing import Any, Mapping, Sequence


def evaluate_task_model_route(
    llm: object,
    messages: Sequence[Mapping[str, Any]],
    *,
    tools: Sequence[Mapping[str, Any]] | None = None,
    output_reserve: int = 512,
) -> dict[str, Any]:
    """Plan a task route and request approval before changing the active model.

    Routing is advisory when the client does not expose the capability planner.
    Provider inventory, capability discovery, and approval failures never block
    the task; the normal active-model path remains available.
    """
    planner = getattr(llm, "plan_task_route", None)
    if not callable(planner):
        return {"available": False, "status": "unsupported_client"}

    current_model = str(getattr(llm, "model", "unknown"))
    try:
        plan = planner(
            [dict(message) for message in messages],
            tools=[dict(tool) for tool in tools] if tools else None,
            output_reserve=output_reserve,
        )
    except Exception as exc:
        return {
            "available": False,
            "status": "planning_failed",
            "current_model": current_model,
            "error": f"{type(exc).__name__}: {str(exc)[:500]}",
        }

    result: dict[str, Any] = {
        "available": True,
        "status": "planned",
        "current_model": current_model,
        "recommended_provider": getattr(plan, "recommended_provider", None),
        "recommended_model": getattr(plan, "recommended_model", None),
        "selection_plan": plan.as_dict() if callable(getattr(plan, "as_dict", None)) else {},
    }
    target_model = result["recommended_model"]
    clients = getattr(llm, "clients", None)
    active_index = getattr(llm, "active_index", 0)
    active_client = (
        clients[active_index]
        if isinstance(clients, list) and isinstance(active_index, int)
        and 0 <= active_index < len(clients)
        else None
    )
    active_provider = getattr(active_client, "provider_name", None)
    active_provider = (
        active_provider.strip().casefold()
        if isinstance(active_provider, str) and active_provider.strip()
        else type(active_client).__name__.casefold() if active_client is not None else None
    )
    candidates = getattr(plan, "candidates", ())
    current_candidate = next(
        (
            candidate for candidate in candidates
            if getattr(candidate, "model", None) == current_model
            and (
                active_provider is None
                or getattr(candidate, "provider", None) == active_provider
            )
        ),
        None,
    )
    if current_candidate is not None and bool(getattr(current_candidate, "eligible", False)):
        result["status"] = "current_model_eligible"
        result["current_model_eligible"] = True
        return result
    if not isinstance(target_model, str) or not target_model or target_model == current_model:
        result["status"] = "current_model_recommended" if target_model == current_model else "no_eligible_candidate"
        return result

    result["current_model_eligible"] = (
        bool(getattr(current_candidate, "eligible", False))
        if current_candidate is not None else None
    )
    escalate = getattr(llm, "request_task_capability_escalation", None)
    if not callable(escalate):
        result["status"] = "approval_flow_unavailable"
        return result
    try:
        approved, request = escalate(
            [dict(message) for message in messages],
            "A task-aware capability and context assessment recommends a different configured model.",
            tools=[dict(tool) for tool in tools] if tools else None,
            output_reserve=output_reserve,
        )
    except Exception as exc:
        result["status"] = "escalation_failed"
        result["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
        return result

    result["switch_approved"] = bool(approved)
    result["switch_request"] = (
        {
            "current_model": getattr(request, "current_model", current_model),
            "target_model": getattr(request, "target_model", target_model),
            "reason": getattr(request, "reason", ""),
            "trigger": getattr(request, "trigger", "task_capability"),
        }
        if request is not None else None
    )
    result["status"] = "switch_approved" if approved else (
        "approval_required_or_rejected" if request is not None else "switch_unavailable"
    )
    result["active_model_after_decision"] = str(getattr(llm, "model", current_model))
    return result
