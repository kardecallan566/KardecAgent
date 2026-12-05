from __future__ import annotations

from dataclasses import replace

import pytest

from kardecagent.agent.cognitive import (
    CONTRACT_VERSION,
    ContractError,
    DecisionAction,
    DecisionRecord,
    EvidenceRef,
    GoalRequest,
    KIPEnvelope,
    KIPMessageType,
    ResourceBudget,
    TaskAggregate,
)


def _goal():
    return GoalRequest(
        goal="Implement a safe feature",
        project_root="/workspace/project",
        request_id="goal-1",
        constraints=("approved scope only",),
        requested_at="2026-12-05T00:00:00+00:00",
    )


def test_goal_request_round_trip_and_version():
    goal = _goal()
    assert GoalRequest.from_dict(goal.as_dict()) == goal
    assert goal.as_dict()["schema_version"] == CONTRACT_VERSION


def test_goal_request_rejects_unknown_fields():
    payload = _goal().as_dict()
    payload["secret_extension"] = True
    with pytest.raises(ContractError, match="unknown fields"):
        GoalRequest.from_dict(payload)


def test_goal_request_rejects_unsupported_version():
    payload = _goal().as_dict()
    payload["schema_version"] = 2
    with pytest.raises(ContractError, match="unsupported contract version"):
        GoalRequest.from_dict(payload)


@pytest.mark.parametrize("goal,root", [("", "/repo"), ("task", ""), (" ", "/repo")])
def test_goal_request_rejects_empty_required_fields(goal, root):
    with pytest.raises(ContractError):
        GoalRequest(goal=goal, project_root=root)


@pytest.mark.parametrize("field,value", [
    ("max_iterations", 0), ("max_subtasks", -1),
    ("max_depth", True), ("max_parallel_subtasks", 0),
    ("max_runtime_seconds", 0), ("max_context_tokens", -3),
])
def test_resource_budget_rejects_invalid_limits(field, value):
    with pytest.raises(ContractError):
        ResourceBudget(**{field: value})


def test_resource_budget_round_trip():
    budget = ResourceBudget(max_iterations=12, max_subtasks=4, max_depth=3,
                            max_parallel_subtasks=2, max_runtime_seconds=300,
                            max_context_tokens=8192, max_memory_bytes=4_000_000_000)
    assert ResourceBudget.from_dict(budget.as_dict()) == budget


def test_evidence_ref_requires_valid_digest_when_supplied():
    with pytest.raises(ContractError, match="64 hexadecimal"):
        EvidenceRef(kind="file", uri="src/main.py", description="Changed file",
                    source="filesystem", sha256="not-a-digest")


def test_evidence_ref_round_trip():
    ref = EvidenceRef(kind="test", uri="pytest://tests/test_core.py",
                      description="Unit tests passed", source="pytest",
                      sha256="a" * 64)
    assert EvidenceRef.from_dict(ref.as_dict()) == ref


def test_decision_record_round_trip():
    evidence = EvidenceRef(kind="test", uri="pytest://suite",
                           description="Suite passed", source="pytest")
    record = DecisionRecord(action=DecisionAction.FINISH, rationale="All criteria verified",
                             task_id="task-1", evidence=(evidence,),
                             created_at="2026-12-05T00:00:00+00:00")
    assert DecisionRecord.from_dict(record.as_dict()) == record


def test_decision_record_rejects_unknown_action():
    with pytest.raises(ContractError, match="unsupported decision action"):
        DecisionRecord(action="invent", rationale="x", task_id="t")


def test_task_aggregate_round_trip():
    aggregate = TaskAggregate(task_id="task-1", goal=_goal(),
                              project_root="/workspace/project", status="running",
                              resource_budget=ResourceBudget(),
                              subtask_ids=("sub-1",), active_subtask_id="sub-1",
                              active_plan_step=2, revision=3)
    assert TaskAggregate.from_dict(aggregate.as_dict()) == aggregate


def test_task_aggregate_rejects_foreign_active_subtask():
    with pytest.raises(ContractError, match="belong to subtask_ids"):
        TaskAggregate(task_id="task-1", goal=_goal(), project_root="/workspace/project",
                      status="running", subtask_ids=("sub-1",), active_subtask_id="other")


@pytest.mark.parametrize("message_type,payload", [
    (KIPMessageType.DISPATCH, {"subtask_id": "s1", "role": "developer",
        "objective": "Implement", "allowed_paths": ["src/a.py"], "approved_plan_steps": [1]}),
    (KIPMessageType.REPORT, {"subtask_id": "s1", "status": "completed",
        "summary": "Done", "evidence": ["pytest passed"]}),
    (KIPMessageType.REQUEST_RESOURCE, {"subtask_id": "s1", "resource": "vram",
        "amount": 1024, "unit": "bytes", "reason": "Load specialist"}),
    (KIPMessageType.REQUEST_APPROVAL, {"subtask_id": "s1", "action": "install dependency",
        "reason": "Dependency is required"}),
])
def test_kip_envelope_round_trip_for_all_message_types(message_type, payload):
    envelope = KIPEnvelope(message_type=message_type, correlation_id="task-1", payload=payload)
    assert KIPEnvelope.from_dict(envelope.as_dict()) == envelope


def test_kip_dispatch_requires_scope_and_approved_steps():
    with pytest.raises(ContractError, match="missing fields"):
        KIPEnvelope(message_type="dispatch", correlation_id="task-1",
                    payload={"subtask_id": "s1", "role": "developer", "objective": "Do work"})


def test_kip_completed_report_requires_evidence():
    with pytest.raises(ContractError, match="requires evidence"):
        KIPEnvelope(message_type="report", correlation_id="task-1",
                    payload={"subtask_id": "s1", "status": "completed",
                             "summary": "Done", "evidence": []})


def test_kip_rejects_unsupported_protocol_and_version():
    payload = KIPEnvelope(message_type="report", correlation_id="task-1",
        payload={"subtask_id": "s1", "status": "failed", "summary": "No",
                 "evidence": []}).as_dict()
    payload["schema_version"] = 99
    with pytest.raises(ContractError, match="unsupported contract version"):
        KIPEnvelope.from_dict(payload)
    payload["schema_version"] = 1
    payload["protocol"] = "KIP-2"
    with pytest.raises(ContractError, match="unsupported KIP protocol"):
        KIPEnvelope.from_dict(payload)


from kardecagent.agent.cognitive import (
    ModelProfile,
    ModelRegistrySnapshot,
    ResourceRequirements,
    SpecialistProfile,
    SpecialistRegistrySnapshot,
)


def test_model_profile_preserves_unknown_fields_and_round_trips():
    profile = ModelProfile(
        profile_id="ollama:qwen3.5:4b",
        provider="ollama",
        model_id="qwen3.5:4b",
        display_name="Qwen 3.5 4B",
        metadata_source="ollama_api_show",
        digest="sha256:abc",
        quantization=None,
        context_length=None,
        capabilities=("chat", "tool_calling"),
        observed_at="2026-12-05T00:00:00+00:00",
    )
    assert ModelProfile.from_dict(profile.as_dict()) == profile
    assert profile.quantization is None
    assert profile.context_length is None


def test_model_registry_rejects_duplicate_profile_ids():
    profile = ModelProfile(
        profile_id="model-1", provider="ollama", model_id="tag",
        display_name="Model", metadata_source="api_show",
    )
    with pytest.raises(ContractError, match="must be unique"):
        ModelRegistrySnapshot(profiles=(profile, profile))


def test_model_profile_rejects_unknown_fields():
    with pytest.raises(ContractError, match="unknown fields"):
        ModelProfile.from_dict({
            "profile_id": "m1", "provider": "ollama", "model_id": "tag",
            "display_name": "Model", "metadata_source": "api_show",
            "estimated_tokens_per_second": 99,
        })


def test_resource_requirements_keep_unmeasured_resources_unknown():
    requirements = ResourceRequirements(ram_bytes=4_000_000_000)
    assert requirements.vram_bytes is None
    assert requirements.cpu_threads is None
    assert ResourceRequirements.from_dict(requirements.as_dict()) == requirements


def test_specialist_profile_and_registry_round_trip():
    specialist = SpecialistProfile(
        specialist_id="python-reviewer",
        display_name="Python Reviewer",
        version="1.0.0",
        role="reviewer",
        capabilities=("python", "security_review"),
        input_schema_versions=(1,),
        output_schema_versions=(1,),
        resource_requirements=ResourceRequirements(ram_bytes=2_000_000_000),
        model_profile_id=None,
        max_concurrency=1,
        requires_approval=True,
    )
    registry = SpecialistRegistrySnapshot(
        specialists=(specialist,),
        observed_at="2026-12-05T00:00:00+00:00",
    )
    assert SpecialistRegistrySnapshot.from_dict(registry.as_dict()) == registry


def test_specialist_registry_rejects_duplicate_ids():
    specialist = SpecialistProfile(
        specialist_id="reviewer", display_name="Reviewer", version="1.0.0",
        role="reviewer", capabilities=("review",),
        input_schema_versions=(1,), output_schema_versions=(1,),
    )
    with pytest.raises(ContractError, match="must be unique"):
        SpecialistRegistrySnapshot(specialists=(specialist, specialist))


def test_specialist_profile_rejects_unsupported_protocol_versions():
    with pytest.raises(ContractError, match="supported positive schema versions"):
        SpecialistProfile(
            specialist_id="reviewer", display_name="Reviewer", version="1.0.0",
            role="reviewer", capabilities=("review",),
            input_schema_versions=(2,), output_schema_versions=(1,),
        )
