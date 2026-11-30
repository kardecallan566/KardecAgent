from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROLE_NAMES = frozenset({"planner", "implementer", "tester", "reviewer", "security_reviewer"})


@dataclass(frozen=True)
class RoleEvidence:
    """A compact, provenance-preserving reference to a task-journal event."""

    sequence: int
    event_type: str
    message: str
    iteration: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SharedTaskContext:
    """Immutable handoff envelope shared by local specialist roles."""

    context_id: str
    task: str
    project_root: str
    recipient_role: str
    plan_summary: str
    approved_steps: tuple[str, ...]
    completion_criteria: tuple[str, ...]
    approved_scope: tuple[str, ...] | None
    evidence: tuple[RoleEvidence, ...]

    def __post_init__(self) -> None:
        if self.recipient_role not in ROLE_NAMES:
            raise ValueError("unknown specialist role")
        if not self.task.strip() or not self.plan_summary.strip():
            raise ValueError("shared task context requires task and approved plan")
        if len(self.evidence) > 100:
            raise ValueError("shared task context exceeds the evidence limit")

    def as_dict(self) -> dict[str, Any]:
        return {
            "context_id": self.context_id,
            "task": self.task,
            "project_root": self.project_root,
            "recipient_role": self.recipient_role,
            "approved_plan": {
                "summary": self.plan_summary,
                "steps": list(self.approved_steps),
                "completion_criteria": list(self.completion_criteria),
            },
            "approved_scope": list(self.approved_scope) if self.approved_scope is not None else None,
            "evidence": [item.as_dict() for item in self.evidence],
        }


@dataclass(frozen=True)
class RoleHandoff:
    """Typed record proving which context produced a specialist result."""

    context_id: str
    from_role: str
    to_role: str
    outcome: str
    evidence_sequences: tuple[int, ...]
    output_sha256: str

    def __post_init__(self) -> None:
        if self.from_role not in ROLE_NAMES or self.to_role not in ROLE_NAMES:
            raise ValueError("unknown specialist role")
        if self.outcome not in {"pass", "findings", "blocked", "failed"}:
            raise ValueError("invalid specialist handoff outcome")
        if not self.context_id or len(self.output_sha256) != 64:
            raise ValueError("handoff requires context identity and output digest")

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["evidence_sequences"] = list(self.evidence_sequences)
        return payload


def build_shared_task_context(
    task: str,
    project_root: Path,
    plan,
    state,
    *,
    recipient_role: str,
    approved_scope: tuple[str, ...] | None,
    max_evidence: int = 80,
) -> SharedTaskContext:
    """Create a bounded context snapshot from the approved plan and journal."""
    if recipient_role not in ROLE_NAMES:
        raise ValueError("unknown specialist role")
    if not 1 <= max_evidence <= 100:
        raise ValueError("max_evidence must be between 1 and 100")

    evidence_types = {
        "plan_step_completed",
        "review_correction_plan_step_completed",
        "tool_result",
        "verification",
        "verification_failed",
        "file_change",
        "integrity_change",
    }
    evidence = tuple(
        RoleEvidence(
            sequence=int(event.sequence),
            event_type=event.event_type,
            message=str(event.message)[:500],
            iteration=int(event.iteration),
        )
        for event in state.events
        if event.event_type in evidence_types
    )[-max_evidence:]

    steps = tuple(plan.steps)
    criteria = tuple(plan.completion_criteria)
    root = str(project_root.resolve())
    identity = {
        "task": task,
        "project_root": root,
        "role": recipient_role,
        "plan_summary": plan.summary,
        "steps": steps,
        "criteria": criteria,
        "scope": approved_scope,
        "evidence": [item.as_dict() for item in evidence],
    }
    context_id = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True, default=list).encode("utf-8")
    ).hexdigest()
    return SharedTaskContext(
        context_id=context_id,
        task=task,
        project_root=root,
        recipient_role=recipient_role,
        plan_summary=plan.summary,
        approved_steps=steps,
        completion_criteria=criteria,
        approved_scope=tuple(approved_scope) if approved_scope is not None else None,
        evidence=evidence,
    )


def build_role_handoff(
    context: SharedTaskContext,
    *,
    from_role: str,
    outcome: str,
    output: dict[str, Any],
) -> RoleHandoff:
    """Bind a role result to its source context and the evidence it consumed."""
    canonical = json.dumps(output, ensure_ascii=False, sort_keys=True, default=str)
    return RoleHandoff(
        context_id=context.context_id,
        from_role=from_role,
        to_role=context.recipient_role,
        outcome=outcome,
        evidence_sequences=tuple(item.sequence for item in context.evidence),
        output_sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )
