"""Conservative specialist routing recommendations for classified failures.

This policy only recommends a role. It never reassigns work, switches models,
loads Skills, retries, or changes permissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


_ROLE_BY_FAILURE = {
    "model_protocol": "debugger",
    "model_provider": "debugger",
    "model_context_exhausted": "planner",
    "model_empty_response": "debugger",
    "model_output_truncated": "planner",
    "tool_protocol": "developer",
    "tool_execution": "debugger",
    "verification": "tester",
    "recovery_conflict": "reviewer",
    "iteration_limit": "planner",
    "plan": "architect",
    "unknown": "reviewer",
}


@dataclass(frozen=True, slots=True)
class FailureRouteRecommendation:
    failure_category: str
    current_role: str
    suggested_role: str
    reason: str
    requires_user_approval: bool = True
    automatic_reassignment: bool = False
    model_switch_performed: bool = False
    skill_activation_performed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "failure_category": self.failure_category,
            "current_role": self.current_role,
            "suggested_role": self.suggested_role,
            "reason": self.reason,
            "requires_user_approval": self.requires_user_approval,
            "automatic_reassignment": self.automatic_reassignment,
            "model_switch_performed": self.model_switch_performed,
            "skill_activation_performed": self.skill_activation_performed,
        }


class SpecialistFailureRouter:
    """Map a failure diagnostic to a bounded, approval-gated role suggestion."""

    @staticmethod
    def recommend(diagnostic: dict | None, *, current_role: str) -> FailureRouteRecommendation:
        payload = diagnostic if isinstance(diagnostic, dict) else {}
        raw_category = payload.get("category", "unknown")
        category = raw_category.value if hasattr(raw_category, "value") else str(raw_category)
        if category not in _ROLE_BY_FAILURE:
            category = "unknown"
        suggested = _ROLE_BY_FAILURE[category]
        if not isinstance(current_role, str) or not current_role.strip():
            current_role = "developer"
        guidance = payload.get("recovery_guidance")
        reason = (
            f"Failure category '{category}' is better triaged by the '{suggested}' specialist."
        )
        if isinstance(guidance, str) and guidance.strip():
            reason += " Existing recovery guidance: " + guidance.strip()[:500]
        return FailureRouteRecommendation(
            failure_category=category,
            current_role=current_role,
            suggested_role=suggested,
            reason=reason,
        )
