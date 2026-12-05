from __future__ import annotations

from typing import Any

from ..state import TaskState, TaskStatus


class CompletionVerifier:
    """Independently checks runtime evidence before the Core can emit FINISH."""

    def verify(self, state: TaskState) -> dict[str, Any]:
        if state.status is not TaskStatus.COMPLETED:
            return {
                "verified": False,
                "reason": "task status is not completed",
                "status": state.status.value,
                "verification_event_sequence": None,
            }

        verified_transition = None
        completed_transition = None
        for event in state.events:
            if event.event_type != "status_changed":
                continue
            target = event.data.get("to_status")
            if target == TaskStatus.VERIFIED.value:
                verified_transition = event.sequence
            elif target == TaskStatus.COMPLETED.value:
                completed_transition = event.sequence

        if (
            verified_transition is None
            or completed_transition is None
            or verified_transition >= completed_transition
        ):
            return {
                "verified": False,
                "reason": "verified and completed lifecycle transitions are missing or out of order",
                "status": state.status.value,
                "verification_event_sequence": None,
            }

        verification_events = [
            event for event in state.events
            if event.event_type == "verification"
            and isinstance(event.data.get("verification"), dict)
        ]
        latest = verification_events[-1] if verification_events else None
        if latest is None:
            return {
                "verified": False,
                "reason": "no structured verification event was recorded",
                "status": state.status.value,
                "verification_event_sequence": None,
            }
        if latest.sequence >= verified_transition:
            return {
                "verified": False,
                "reason": "verification evidence was recorded after the verified lifecycle transition",
                "status": state.status.value,
                "verification_event_sequence": latest.sequence,
            }

        payload = latest.data["verification"]
        summary = payload.get("summary")
        checks = payload.get("checks")
        if payload.get("verified") is not True:
            return {
                "verified": False,
                "reason": "latest verification event did not pass",
                "status": state.status.value,
                "verification_event_sequence": latest.sequence,
            }
        if not isinstance(checks, list) or not checks:
            return {
                "verified": False,
                "reason": "verification contains no check evidence",
                "status": state.status.value,
                "verification_event_sequence": latest.sequence,
            }

        available = [item for item in checks if isinstance(item, dict) and item.get("available") is True]
        failed = [
            item for item in available
            if item.get("passed") is not True
            or item.get("status") == "failed"
        ]
        if not available or failed:
            return {
                "verified": False,
                "reason": "verification checks are missing or contain failures",
                "status": state.status.value,
                "available_checks": len(available),
                "failed_checks": len(failed),
                "verification_event_sequence": latest.sequence,
            }
        if isinstance(summary, dict) and summary.get("failed", 0) != 0:
            return {
                "verified": False,
                "reason": "verification summary reports failed checks",
                "status": state.status.value,
                "verification_event_sequence": latest.sequence,
            }

        return {
            "verified": True,
            "reason": "completed lifecycle and structured verification evidence are consistent",
            "status": state.status.value,
            "available_checks": len(available),
            "failed_checks": 0,
            "verification_event_sequence": latest.sequence,
            "verified_transition_sequence": verified_transition,
            "completed_transition_sequence": completed_transition,
        }
