"""Translate bounded specialist handoffs to and from KIP v1 envelopes.

This adapter is a protocol boundary only: it does not start models, execute
specialists, grant tools, approve resources, or mutate task state.
"""
from __future__ import annotations

from .contracts import KIPEnvelope, KIPMessageType
from ..specialist_handoff import (
    SpecialistHandoff,
    SpecialistHandoffError,
    SpecialistOutcome,
)


class KIPAdapterError(ValueError):
    """Raised when a KIP message does not match its specialist handoff."""


class KIPSpecialistAdapter:
    """Serialize existing handoffs as KIP and validate specialist reports."""

    @staticmethod
    def dispatch(handoff: SpecialistHandoff) -> KIPEnvelope:
        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        return KIPEnvelope(
            message_type=KIPMessageType.DISPATCH,
            correlation_id=handoff.handoff_id,
            payload={
                "subtask_id": handoff.subtask_id,
                "role": handoff.role,
                "objective": handoff.objective,
                "allowed_paths": list(handoff.allowed_paths),
                "approved_plan_steps": list(handoff.approved_plan_steps),
            },
        )

    @staticmethod
    def report(handoff: SpecialistHandoff, outcome: SpecialistOutcome) -> KIPEnvelope:
        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        if not isinstance(outcome, SpecialistOutcome):
            raise TypeError("outcome must be a SpecialistOutcome")
        if outcome.handoff_id != handoff.handoff_id:
            raise KIPAdapterError("specialist outcome belongs to a different handoff")
        if outcome.subtask_id != handoff.subtask_id or outcome.role != handoff.role:
            raise KIPAdapterError("specialist outcome identity does not match its handoff")
        if outcome.status not in {"completed", "failed", "blocked"}:
            raise KIPAdapterError("only terminal specialist outcomes can be reported through KIP")
        return KIPEnvelope(
            message_type=KIPMessageType.REPORT,
            correlation_id=handoff.handoff_id,
            payload={
                "subtask_id": outcome.subtask_id,
                "status": outcome.status,
                "summary": outcome.summary,
                "evidence": list(outcome.evidence),
            },
        )

    @staticmethod
    def read_report(
        handoff: SpecialistHandoff, envelope: KIPEnvelope
    ) -> SpecialistOutcome:
        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        if not isinstance(envelope, KIPEnvelope):
            raise TypeError("envelope must be a KIPEnvelope")
        if envelope.message_type is not KIPMessageType.REPORT:
            raise KIPAdapterError("expected a KIP report envelope")
        if envelope.correlation_id != handoff.handoff_id:
            raise KIPAdapterError("KIP report correlation does not match the handoff")
        expected = {"subtask_id", "status", "summary", "evidence"}
        if set(envelope.payload) != expected:
            raise KIPAdapterError("KIP report contains unsupported or missing fields")
        if envelope.payload["subtask_id"] != handoff.subtask_id:
            raise KIPAdapterError("KIP report subtask_id does not match the handoff")
        try:
            return SpecialistOutcome.validate(
                handoff,
                subtask_id=envelope.payload["subtask_id"],
                status=envelope.payload["status"],
                summary=envelope.payload["summary"],
                evidence=envelope.payload["evidence"],
            )
        except SpecialistHandoffError as exc:
            raise KIPAdapterError(str(exc)) from exc

    @staticmethod
    def request_resource(
        handoff: SpecialistHandoff,
        *,
        resource: str,
        amount: int,
        unit: str,
        reason: str,
    ) -> KIPEnvelope:
        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        return KIPEnvelope(
            message_type=KIPMessageType.REQUEST_RESOURCE,
            correlation_id=handoff.handoff_id,
            payload={
                "subtask_id": handoff.subtask_id,
                "resource": resource,
                "amount": amount,
                "unit": unit,
                "reason": reason,
            },
        )

    @staticmethod
    def request_approval(
        handoff: SpecialistHandoff, *, action: str, reason: str
    ) -> KIPEnvelope:
        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        return KIPEnvelope(
            message_type=KIPMessageType.REQUEST_APPROVAL,
            correlation_id=handoff.handoff_id,
            payload={
                "subtask_id": handoff.subtask_id,
                "action": action,
                "reason": reason,
            },
        )
