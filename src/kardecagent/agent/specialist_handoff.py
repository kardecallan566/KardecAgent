"""Typed, scope-bounded contracts for local specialist handoffs.

A handoff carries approved task context only. It never grants tools, permissions,
model changes, or authority beyond the parent plan and the declared file scope.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

SPECIALIST_ROLES = frozenset({
    "architect", "developer", "debugger", "tester", "reviewer",
    "security_reviewer", "documenter", "planner",
})


class SpecialistHandoffError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class DependencyEvidence:
    subtask_id: str
    summary: str
    evidence: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "subtask_id": self.subtask_id,
            "summary": self.summary,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True, slots=True)
class SpecialistHandoff:
    handoff_id: str
    parent_task: str
    subtask_id: str
    role: str
    objective: str
    approved_plan_steps: tuple[int, ...]
    allowed_paths: tuple[str, ...]
    dependencies: tuple[DependencyEvidence, ...] = ()
    authority: str = "approved_plan_and_declared_scope_only"

    @classmethod
    def build(cls, parent_task, parent_plan, subtask, board) -> "SpecialistHandoff":
        if not isinstance(parent_task, str) or not parent_task.strip():
            raise SpecialistHandoffError("parent_task must be non-empty text")
        role = getattr(subtask, "role", None)
        if role not in SPECIALIST_ROLES:
            raise SpecialistHandoffError(f"unsupported specialist role: {role!r}")
        steps = tuple(getattr(subtask, "plan_steps", ()))
        if not steps or any(type(step) is not int or step < 1 for step in steps):
            raise SpecialistHandoffError("handoff requires approved positive plan-step numbers")
        plan_steps = getattr(parent_plan, "steps", ())
        if any(step > len(plan_steps) for step in steps):
            raise SpecialistHandoffError("handoff references a step outside the approved parent plan")
        paths = tuple(getattr(subtask, "scope", ()))
        if not paths or any(not isinstance(path, str) or not path.strip() for path in paths):
            raise SpecialistHandoffError("handoff requires a non-empty declared file scope")
        dependency_context = []
        for dependency_id in getattr(subtask, "dependencies", ()):
            dependency = board.get(dependency_id)
            if getattr(dependency.status, "value", dependency.status) != "completed":
                raise SpecialistHandoffError(
                    f"dependency {dependency_id!r} is not completed; handoff cannot proceed"
                )
            evidence = tuple(
                value for value in getattr(dependency, "evidence", ())
                if isinstance(value, str) and value.strip()
            )
            if not evidence:
                raise SpecialistHandoffError(
                    f"dependency {dependency_id!r} has no durable evidence"
                )
            dependency_context.append(DependencyEvidence(
                subtask_id=dependency.id,
                summary=dependency.result or dependency.title,
                evidence=evidence,
            ))
        identity = {
            "parent_task": parent_task,
            "subtask_id": subtask.id,
            "role": role,
            "steps": list(steps),
            "paths": list(paths),
        }
        handoff_id = hashlib.sha256(
            json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:20]
        return cls(
            handoff_id=handoff_id,
            parent_task=parent_task,
            subtask_id=subtask.id,
            role=role,
            objective=subtask.objective,
            approved_plan_steps=steps,
            allowed_paths=paths,
            dependencies=tuple(dependency_context),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "handoff_id": self.handoff_id,
            "parent_task": self.parent_task,
            "subtask_id": self.subtask_id,
            "role": self.role,
            "objective": self.objective,
            "approved_plan_steps": list(self.approved_plan_steps),
            "allowed_paths": list(self.allowed_paths),
            "dependencies": [item.as_dict() for item in self.dependencies],
            "authority": self.authority,
            "permissions_granted": [],
            "model_switch_approval_required": True,
            "skill_approval_required": True,
        }


@dataclass(frozen=True, slots=True)
class SpecialistOutcome:
    handoff_id: str
    subtask_id: str
    role: str
    status: str
    summary: str
    evidence: tuple[str, ...]

    @classmethod
    def validate(cls, handoff: SpecialistHandoff, *, subtask_id, status, summary, evidence):
        if subtask_id != handoff.subtask_id:
            raise SpecialistHandoffError("specialist outcome subtask_id does not match handoff")
        if status not in {"completed", "failed", "blocked", "max_iterations", "running", "verifying", "verified", "recovering", "resuming"}:
            raise SpecialistHandoffError("specialist outcome has an unsupported status")
        if not isinstance(summary, str) or not summary.strip():
            raise SpecialistHandoffError("specialist outcome summary must be non-empty")
        if not isinstance(evidence, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() for item in evidence
        ):
            raise SpecialistHandoffError("specialist outcome evidence must contain non-empty strings")
        if status == "completed" and not evidence:
            raise SpecialistHandoffError("completed specialist outcome requires evidence")
        return cls(
            handoff_id=handoff.handoff_id,
            subtask_id=subtask_id,
            role=handoff.role,
            status=status,
            summary=summary,
            evidence=tuple(evidence),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "handoff_id": self.handoff_id,
            "subtask_id": self.subtask_id,
            "role": self.role,
            "status": self.status,
            "summary": self.summary,
            "evidence": list(self.evidence),
        }
