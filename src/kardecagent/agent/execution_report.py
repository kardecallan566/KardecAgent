from __future__ import annotations

from typing import Any


def _latest_event(state, event_type: str) -> dict[str, Any] | None:
    for event in reversed(state.events):
        if event.event_type == event_type:
            return {"message": event.message, **event.data}
    return None


def build_execution_report(
    task: str,
    plan,
    state,
    *,
    verification: dict | None = None,
    review: dict | None = None,
    board=None,
) -> dict[str, Any]:
    """Build a reproducible delivery report from the task journal, not model claims."""
    verification = verification or (
        (_latest_event(state, "verification") or {}).get("verification")
    )
    review_event = _latest_event(state, "independent_review")
    review = review or (review_event or {}).get("review")

    changed_files: dict[str, dict[str, Any]] = {}
    for event in state.events:
        if event.event_type == "file_change":
            items = event.data.get("files", event.data.get("changes", []))
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    changed_files[item["path"]] = dict(item)
        elif event.event_type == "integrity_change":
            for item in event.data.get("changes", []):
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    changed_files.setdefault(item["path"], dict(item))

    completed_steps = [
        {
            "step": event.data.get("step"),
            "evidence": event.data.get("evidence"),
            "subtask_id": event.data.get("subtask_id"),
        }
        for event in state.events
        if event.event_type in {"plan_step_completed", "review_correction_plan_step_completed"}
    ]
    criteria_evidence = []
    for event in state.events:
        if event.event_type != "completed":
            continue
        for item in event.data.get("criteria_evidence", []):
            if isinstance(item, str):
                criteria_evidence.append({"criterion": None, "evidence": item})
            elif isinstance(item, dict):
                criteria_evidence.append({
                    "criterion": item.get("criterion"),
                    "evidence": item.get("evidence"),
                })

    checks = verification.get("checks", []) if isinstance(verification, dict) else []
    model_events = [
        {"type": event.event_type, "data": dict(event.data)}
        for event in state.events
        if event.event_type in {
            "model_request_started", "model_response_received", "model_request_failed",
            "model_switch_approved", "model_switch_rejected", "model_escalated",
            "subtask_model_selected", "subtask_model_switch_rejected",
        }
    ]
    context_events = [
        dict(event.data)
        for event in state.events
        if event.event_type == "context_budget_measured"
    ]
    resource_events = [
        {"type": event.event_type, "data": dict(event.data)}
        for event in state.events
        if event.event_type in {"resource_metrics", "process_metrics", "telemetry_snapshot"}
    ]

    board_data = board.as_dict() if board is not None and hasattr(board, "as_dict") else None
    board_complete = (
        board.completed if board is not None and hasattr(board, "completed") else None
    )
    review_status = review.get("status") if isinstance(review, dict) else None
    verified = bool(verification.get("verified")) if isinstance(verification, dict) else None
    reconciliation = {
        "plan_available": plan is not None,
        "completed_step_events": len(completed_steps),
        "completion_criteria_evidence_count": len(criteria_evidence),
        "subtask_board_complete": board_complete,
        "verification_passed": verified,
        "independent_review_status": review_status,
        "completion_consistent": (
            state.status.value != "completed"
            or (
                verified is True
                and review_status == "pass"
                and board_complete in {True, None}
            )
        ),
    }

    return {
        "schema_version": 1,
        "task": task,
        "status": state.status.value,
        "plan": plan.as_dict() if plan is not None else None,
        "completed_steps": completed_steps,
        "completion_criteria_evidence": criteria_evidence,
        "changed_files": sorted(changed_files.values(), key=lambda item: item.get("path", "")),
        "verification": verification,
        "independent_review": review,
        "subtask_board": board_data,
        "reconciliation": reconciliation,
        "model_activity": model_events,
        "context_budget_measurements": context_events,
        "resource_measurements": resource_events,
    }
