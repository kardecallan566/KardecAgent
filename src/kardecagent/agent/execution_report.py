from __future__ import annotations

from typing import Any


def _latest_event(state, event_type: str) -> dict[str, Any] | None:
    for event in reversed(state.events):
        if event.event_type == event_type:
            return {"message": event.message, **event.data}
    return None


def _normalize_criteria_evidence(state) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    for event in state.events:
        if event.event_type != "completed":
            continue
        for item in event.data.get("criteria_evidence", []):
            if isinstance(item, str):
                evidence.append({"criterion": None, "evidence": item.strip()})
            elif isinstance(item, dict):
                criterion = item.get("criterion")
                value = item.get("evidence")
                evidence.append({
                    "criterion": criterion.strip() if isinstance(criterion, str) else None,
                    "evidence": value.strip() if isinstance(value, str) else None,
                })
    return evidence


def _reconcile_completion(plan, state, completed_steps, criteria_evidence,
                          verification, review, board_complete,
                          subtask_evidence_consistent=True) -> dict[str, Any]:
    reasons: list[str] = []
    expected_steps = list(getattr(plan, "steps", []) or []) if plan is not None else []
    completed_step_numbers = {
        item.get("step") for item in completed_steps
        if type(item.get("step")) is int and item["step"] > 0
    }
    missing_steps = [
        index for index in range(1, len(expected_steps) + 1)
        if index not in completed_step_numbers
    ]

    expected_criteria = [
        str(item).strip() for item in (getattr(plan, "completion_criteria", []) or [])
        if str(item).strip()
    ] if plan is not None else []
    evidence_by_criterion: dict[str, list[str]] = {}
    malformed_evidence = 0
    for item in criteria_evidence:
        criterion, evidence = item.get("criterion"), item.get("evidence")
        if not isinstance(criterion, str) or not criterion.strip() or not isinstance(evidence, str) or not evidence.strip():
            malformed_evidence += 1
            continue
        evidence_by_criterion.setdefault(criterion.strip().casefold(), []).append(evidence.strip())
    missing_criteria = [
        criterion for criterion in expected_criteria
        if len(evidence_by_criterion.get(criterion.casefold(), [])) != 1
    ]
    unexpected_criteria = [
        criterion for criterion in evidence_by_criterion
        if criterion not in {value.casefold() for value in expected_criteria}
    ]
    duplicate_criteria = [
        criterion for criterion, values in evidence_by_criterion.items()
        if len(values) > 1
    ]

    verification_passed = isinstance(verification, dict) and verification.get("verified") is True
    review_passed = (
        isinstance(review, dict)
        and review.get("status") == "pass"
        and not review.get("findings")
    )
    deterministic_microtask_passed = bool(
        plan is not None
        and getattr(plan, "deterministic_operation", None) is not None
        and any(
            event.event_type == "deterministic_microtask_completed"
            and event.data.get("readback_verified") is True
            and event.data.get("model_inference_used") is False
            for event in state.events
        )
    )
    review_required = not deterministic_microtask_passed

    if state.status.value == "completed":
        if plan is None:
            reasons.append("approved_plan_missing")
        if missing_steps:
            reasons.append("plan_steps_missing_completion_events")
        if not expected_criteria:
            reasons.append("completion_criteria_missing")
        if missing_criteria:
            reasons.append("completion_criteria_missing_or_ambiguous_evidence")
        if malformed_evidence:
            reasons.append("malformed_completion_evidence")
        if unexpected_criteria:
            reasons.append("evidence_for_unapproved_criteria")
        if duplicate_criteria:
            reasons.append("duplicate_completion_criteria_evidence")
        if not verification_passed:
            reasons.append("verification_not_passed")
        if review_required and not review_passed:
            reasons.append("independent_review_not_passed")
        if board_complete is False:
            reasons.append("subtask_board_incomplete")
        if subtask_evidence_consistent is False:
            reasons.append("subtask_evidence_missing_or_inconsistent")

    return {
        "completion_consistent": state.status.value != "completed" or not reasons,
        "blocking_reasons": reasons,
        "approved_plan_available": plan is not None,
        "planned_steps_total": len(expected_steps),
        "completed_step_numbers": sorted(completed_step_numbers),
        "missing_step_numbers": missing_steps,
        "completion_criteria_total": len(expected_criteria),
        "completion_criteria_evidence_count": len(criteria_evidence),
        "missing_criteria": missing_criteria,
        "unexpected_criteria": unexpected_criteria,
        "duplicate_criteria": duplicate_criteria,
        "malformed_evidence_count": malformed_evidence,
        "verification_passed": verification_passed if verification is not None else None,
        "independent_review_status": review.get("status") if isinstance(review, dict) else None,
        "independent_review_passed": review_passed if review is not None else None,
        "review_required": review_required,
        "review_gate_status": (
            "not_required_deterministic_microtask"
            if deterministic_microtask_passed
            else "passed" if review_passed else "pending_or_failed"
        ),
        "subtask_board_complete": board_complete,
    }


def _reconcile_workspace_snapshot(state, workspace_root) -> dict[str, Any]:
    """Compare journal fingerprints with the current workspace without following symlinks."""
    if workspace_root is None:
        return {"available": False, "verified": None, "files": [], "blocking_reasons": []}
    from pathlib import Path
    import hashlib
    root = Path(workspace_root).resolve()
    latest = {}
    journal_paths = set()
    for event in state.events:
        if event.event_type == "file_change":
            for item in event.data.get("files", event.data.get("changes", [])):
                if isinstance(item, dict) and isinstance(item.get("path"), str): journal_paths.add(item["path"])
        if event.event_type == "integrity_change":
            for item in event.data.get("changes", []):
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    journal_paths.add(item["path"]); latest[item["path"]] = dict(item)
    results, blockers = [], []
    for relative in sorted(journal_paths):
        record = latest.get(relative)
        if record is None:
            results.append({"path": relative, "status": "unverifiable", "reason": "integrity_fingerprint_missing"})
            blockers.append("workspace_fingerprint_missing"); continue
        candidate = root / relative
        try:
            resolved = candidate.resolve(strict=False)
            if resolved != root and root not in resolved.parents: raise ValueError("path escapes workspace")
            current = candidate
            while current != root:
                if current.is_symlink(): raise ValueError("symlink path is not trusted for reconciliation")
                current = current.parent
            expected_exists, expected_digest = record.get("exists_after"), record.get("sha256_after")
            exists = candidate.is_file()
            if expected_exists is False:
                actual_digest, matched = None, not candidate.exists()
            elif expected_exists is True and exists and isinstance(expected_digest, str):
                actual_digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
                matched = actual_digest == expected_digest
            else: actual_digest, matched = None, False
            results.append({"path": relative, "status": "matched" if matched else "mismatch",
                "expected_exists": expected_exists, "actual_exists": candidate.exists(),
                "expected_sha256": expected_digest, "actual_sha256": actual_digest})
            if not matched: blockers.append("workspace_state_mismatch")
        except (OSError, ValueError) as exc:
            results.append({"path": relative, "status": "unverifiable", "reason": str(exc)[:200]})
            blockers.append("workspace_path_unverifiable")
    return {"available": True, "verified": not blockers, "files": results,
            "blocking_reasons": sorted(set(blockers))}


def _aggregate_subtask_evidence(state, board_data) -> dict[str, Any]:
    """Reconcile completed board entries with durable parent-journal evidence."""
    if not isinstance(board_data, dict):
        return {"available": False, "consistent": None, "items": [], "blocking_reasons": []}
    board_items = board_data.get("subtasks", [])
    if not isinstance(board_items, list):
        return {"available": True, "consistent": False, "items": [],
                "blocking_reasons": ["subtask_board_malformed"]}
    completed_events: dict[str, dict[str, Any]] = {}
    for event in state.events:
        if event.event_type == "subtask_completed":
            identifier = event.data.get("subtask_id")
            if isinstance(identifier, str) and identifier.strip():
                completed_events[identifier] = dict(event.data)
    items, blockers = [], []
    known_ids = set()
    for item in board_items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            blockers.append("subtask_board_malformed")
            continue
        identifier = item["id"]
        known_ids.add(identifier)
        if item.get("status") != "completed":
            continue
        event = completed_events.get(identifier)
        event_evidence = event.get("evidence") if isinstance(event, dict) else None
        board_evidence = item.get("evidence")
        valid_event = isinstance(event_evidence, list) and bool(event_evidence) and all(
            isinstance(value, str) and value.strip() for value in event_evidence
        )
        valid_board = isinstance(board_evidence, list) and bool(board_evidence) and all(
            isinstance(value, str) and value.strip() for value in board_evidence
        )
        matched = valid_event and valid_board and event_evidence == board_evidence
        if not matched:
            blockers.append("subtask_evidence_missing_or_inconsistent")
        items.append({
            "subtask_id": identifier,
            "title": item.get("title"),
            "status": item.get("status"),
            "plan_steps": list(item.get("plan_steps", [])) if isinstance(item.get("plan_steps"), list) else [],
            "evidence": list(event_evidence) if valid_event else [],
            "journal_event_present": isinstance(event, dict),
            "board_evidence_matches_journal": bool(matched),
        })
    return {
        "available": True,
        "consistent": not blockers,
        "items": items,
        "blocking_reasons": sorted(set(blockers)),
    }

def build_execution_report(
    task: str,
    plan,
    state,
    *,
    verification: dict | None = None,
    review: dict | None = None,
    board=None,
    workspace_root=None,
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
    criteria_evidence = _normalize_criteria_evidence(state)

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
    subtask_evidence = _aggregate_subtask_evidence(state, board_data)
    reconciliation = _reconcile_completion(
        plan, state, completed_steps, criteria_evidence,
        verification, review, board_complete,
        subtask_evidence_consistent=subtask_evidence.get("consistent"),
    )
    workspace_reconciliation = _reconcile_workspace_snapshot(state, workspace_root)
    if state.status.value == "completed" and workspace_reconciliation["available"] and not workspace_reconciliation["verified"]:
        reconciliation["completion_consistent"] = False
        reconciliation["blocking_reasons"] = sorted(set(
            reconciliation["blocking_reasons"] + workspace_reconciliation["blocking_reasons"]
        ))

    return {
        "schema_version": 2,
        "task": task,
        "status": state.status.value,
        "plan": plan.as_dict() if plan is not None else None,
        "completed_steps": completed_steps,
        "completion_criteria_evidence": criteria_evidence,
        "changed_files": sorted(changed_files.values(), key=lambda item: item.get("path", "")),
        "verification": verification,
        "verification_checks": checks,
        "independent_review": review,
        "subtask_board": board_data,
        "subtask_evidence": subtask_evidence,
        "reconciliation": reconciliation,
        "workspace_reconciliation": workspace_reconciliation,
        "model_activity": model_events,
        "context_budget_measurements": context_events,
        "resource_measurements": resource_events,
    }
