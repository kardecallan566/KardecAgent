from types import SimpleNamespace

import pytest

from kardecagent.agent.cognitive.contracts import KIPEnvelope, KIPMessageType
from kardecagent.agent.cognitive.kip_adapter import KIPAdapterError, KIPSpecialistAdapter
from kardecagent.agent.specialist_handoff import SpecialistHandoff, SpecialistOutcome


def make_handoff():
    subtask = SimpleNamespace(
        id="subtask-1",
        role="developer",
        objective="Implement the bounded feature",
        plan_steps=(1, 2),
        scope=("src/feature.py", "tests/test_feature.py"),
        dependencies=(),
    )
    board = SimpleNamespace(get=lambda _identifier: None)
    return SpecialistHandoff.build(
        "Add a bounded feature",
        SimpleNamespace(steps=("Inspect", "Implement", "Verify")),
        subtask,
        board,
    )


def test_dispatch_serializes_only_approved_scope_and_plan():
    handoff = make_handoff()

    envelope = KIPSpecialistAdapter.dispatch(handoff)

    assert envelope.message_type is KIPMessageType.DISPATCH
    assert envelope.correlation_id == handoff.handoff_id
    assert envelope.payload == {
        "subtask_id": "subtask-1",
        "role": "developer",
        "objective": "Implement the bounded feature",
        "allowed_paths": ["src/feature.py", "tests/test_feature.py"],
        "approved_plan_steps": [1, 2],
    }
    assert "permissions" not in envelope.payload
    assert "tools" not in envelope.payload


def test_report_round_trip_preserves_evidence_and_identity():
    handoff = make_handoff()
    outcome = SpecialistOutcome.validate(
        handoff,
        subtask_id="subtask-1",
        status="completed",
        summary="Feature implemented and tested.",
        evidence=("pytest://tests/test_feature.py",),
    )

    envelope = KIPSpecialistAdapter.report(handoff, outcome)
    decoded = KIPEnvelope.from_dict(envelope.as_dict())
    restored = KIPSpecialistAdapter.read_report(handoff, decoded)

    assert restored == outcome


def test_completed_report_without_evidence_is_rejected():
    handoff = make_handoff()
    with pytest.raises(ValueError, match="requires evidence"):
        KIPEnvelope(
            message_type=KIPMessageType.REPORT,
            correlation_id=handoff.handoff_id,
            payload={
                "subtask_id": handoff.subtask_id,
                "status": "completed",
                "summary": "Claimed completion",
                "evidence": [],
            },
        )


def test_report_from_another_handoff_is_rejected():
    handoff = make_handoff()
    envelope = KIPEnvelope(
        message_type=KIPMessageType.REPORT,
        correlation_id="different-handoff",
        payload={
            "subtask_id": handoff.subtask_id,
            "status": "failed",
            "summary": "Could not complete.",
            "evidence": [],
        },
    )

    with pytest.raises(KIPAdapterError, match="correlation"):
        KIPSpecialistAdapter.read_report(handoff, envelope)


def test_report_cannot_claim_a_different_subtask():
    handoff = make_handoff()
    envelope = KIPEnvelope(
        message_type=KIPMessageType.REPORT,
        correlation_id=handoff.handoff_id,
        payload={
            "subtask_id": "other-subtask",
            "status": "failed",
            "summary": "Failed.",
            "evidence": [],
        },
    )

    with pytest.raises(KIPAdapterError, match="subtask_id"):
        KIPSpecialistAdapter.read_report(handoff, envelope)


def test_non_terminal_outcome_cannot_be_reported_as_final():
    handoff = make_handoff()
    outcome = SpecialistOutcome.validate(
        handoff,
        subtask_id=handoff.subtask_id,
        status="running",
        summary="Still working.",
        evidence=(),
    )

    with pytest.raises(KIPAdapterError, match="terminal"):
        KIPSpecialistAdapter.report(handoff, outcome)


def test_report_rejects_unrecognized_privilege_fields():
    handoff = make_handoff()
    envelope = KIPEnvelope(
        message_type=KIPMessageType.REPORT,
        correlation_id=handoff.handoff_id,
        payload={
            "subtask_id": handoff.subtask_id,
            "status": "failed",
            "summary": "Failed.",
            "evidence": [],
            "permissions_granted": ["terminal"],
        },
    )

    with pytest.raises(KIPAdapterError, match="unsupported or missing"):
        KIPSpecialistAdapter.read_report(handoff, envelope)


def test_resource_and_approval_requests_are_requests_not_grants():
    handoff = make_handoff()

    resource = KIPSpecialistAdapter.request_resource(
        handoff,
        resource="context_tokens",
        amount=2048,
        unit="tokens",
        reason="The current bounded context is insufficient.",
    )
    approval = KIPSpecialistAdapter.request_approval(
        handoff,
        action="write src/feature.py",
        reason="The requested file mutation requires user approval.",
    )

    assert resource.message_type is KIPMessageType.REQUEST_RESOURCE
    assert approval.message_type is KIPMessageType.REQUEST_APPROVAL
    assert resource.correlation_id == handoff.handoff_id
    assert approval.correlation_id == handoff.handoff_id
    assert "granted" not in resource.payload
    assert "approved" not in approval.payload
