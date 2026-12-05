from __future__ import annotations

import pytest
import httpx

from kardecagent.agent.cognitive.admission_lease import SpecialistAdmissionLeaseCoordinator
from kardecagent.agent.cognitive.contracts import (
    ModelProfile, ResourceBudget, ResourceRequirements, SpecialistProfile,
)
from kardecagent.agent.cognitive.specialist_dispatcher import SpecialistDispatcher
from kardecagent.agent.specialist_handoff import SpecialistHandoff, SpecialistOutcome
from kardecagent.llm.hardware import GPUDevice, HardwareSnapshot
from kardecagent.llm.model_lifecycle import OllamaModelLifecycleManager


def make_handoff():
    return SpecialistHandoff(
        handoff_id="handoff-1",
        parent_task="Implement the requested feature",
        subtask_id="subtask-1",
        role="developer",
        objective="Implement the isolated module",
        approved_plan_steps=(1,),
        allowed_paths=("src/example.py",),
    )


def make_hardware(ram=12_000_000_000):
    return HardwareSnapshot(
        cpu_model="test-cpu",
        logical_cores=8,
        physical_memory_total_bytes=16_000_000_000,
        physical_memory_available_bytes=ram,
        disk_free_bytes=None,
        gpus=(GPUDevice("gpu-1", "NVIDIA", 8_000_000_000, 8_000_000_000, "test"),),
    )


def make_profiles(*, requires_approval=False, ram_bytes=1_000_000_000, model_id="coder:7b"):
    specialist = SpecialistProfile(
        specialist_id="coding",
        display_name="Coding Specialist",
        version="1.0",
        role="developer",
        capabilities=("python", "implementation"),
        input_schema_versions=(1,),
        output_schema_versions=(1,),
        resource_requirements=ResourceRequirements(ram_bytes=ram_bytes),
        model_profile_id="coder-profile",
        max_concurrency=1,
        requires_approval=requires_approval,
    )
    model = ModelProfile(
        profile_id="coder-profile",
        provider="ollama",
        model_id=model_id,
        display_name="Coder",
        metadata_source="ollama_show",
        context_length=8192,
        capabilities=("tools", "structured_output"),
    )
    return (specialist,), (model,)


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"done": True}


def lifecycle(monkeypatch, *, fail_load=False):
    calls = []

    def fake_post(url, *, json, timeout):
        calls.append((url, json, timeout))
        if fail_load and json.get("keep_alive") != 0:
            raise httpx.ConnectError("Ollama is unavailable")
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.model_lifecycle.httpx.post", fake_post)
    return OllamaModelLifecycleManager(brain_model="brain:4b"), calls


def test_dispatch_runs_existing_executor_between_load_and_unload(monkeypatch):
    manager, calls = lifecycle(monkeypatch)
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles()
    handoff = make_handoff()
    invoked = []

    def execute_existing(received_handoff, kip_dispatch):
        invoked.append((received_handoff, kip_dispatch))
        return SpecialistOutcome.validate(
            received_handoff,
            subtask_id=received_handoff.subtask_id,
            status="completed",
            summary="Implementation completed",
            evidence=("tests/test_example.py passed",),
        )

    result = dispatcher.dispatch(
        handoff,
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=execute_existing,
        approval_granted=True,
        requested_specialist_id="coding",
        required_capabilities=("implementation",),
        required_model_capabilities=("tools",),
    )

    assert result.status == "reported"
    assert result.outcome.status == "completed"
    assert result.report_message.message_type.value == "report"
    assert result.lease_released is True
    assert leases.active_lease is None
    assert len(invoked) == 1
    assert [call[1]["keep_alive"] for call in calls] == ["10m", 0]


def test_dispatch_without_approval_falls_back_without_loading(monkeypatch):
    manager, calls = lifecycle(monkeypatch)
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles(requires_approval=True)
    invoked = []

    result = dispatcher.dispatch(
        make_handoff(),
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda *args: invoked.append(args),
        approval_granted=False,
    )

    assert result.status == "fallback"
    assert result.reason == "explicit_approval_required"
    assert result.should_decompose is True
    assert calls == []
    assert invoked == []
    assert leases.active_lease is None


def test_dispatch_load_failure_releases_lease_and_never_executes(monkeypatch):
    manager, calls = lifecycle(monkeypatch, fail_load=True)
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles()
    invoked = []

    result = dispatcher.dispatch(
        make_handoff(),
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda *args: invoked.append(args),
        approval_granted=True,
    )

    assert result.status == "fallback"
    assert result.reason == "specialist_model_load_failed"
    assert invoked == []
    assert result.lease_released is True
    assert leases.active_lease is None


def test_dispatch_uses_decomposition_when_resources_are_insufficient(monkeypatch):
    manager, calls = lifecycle(monkeypatch)
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles(ram_bytes=15_000_000_000)

    result = dispatcher.dispatch(
        make_handoff(),
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda *args: pytest.fail("executor must not run"),
        approval_granted=True,
    )

    assert result.status == "fallback"
    assert result.should_decompose is True
    assert result.selection.selected_specialist_id is None
    assert calls == []


def test_dispatch_releases_model_and_lease_when_existing_executor_raises(monkeypatch):
    manager, calls = lifecycle(monkeypatch)
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles()

    def fail(*args):
        raise RuntimeError("existing AgentLoop failed")

    with pytest.raises(RuntimeError, match="existing AgentLoop failed"):
        dispatcher.dispatch(
            make_handoff(),
            specialists=specialists,
            model_profiles=models,
            hardware_provider=make_hardware,
            budget=ResourceBudget(),
            execute_existing=fail,
            approval_granted=True,
        )

    assert [call[1]["keep_alive"] for call in calls] == ["10m", 0]
    assert leases.active_lease is None


def test_dispatch_rejects_specialist_aliasing_the_persistent_brain(monkeypatch):
    manager, calls = lifecycle(monkeypatch)
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles(model_id="brain:4b")

    result = dispatcher.dispatch(
        make_handoff(),
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda *args: pytest.fail("executor must not run"),
        approval_granted=True,
    )

    assert result.status == "fallback"
    assert result.reason == "specialist_model_cannot_alias_the_persistent_brain"
    assert result.lease_released is True
    assert calls == []
    assert leases.active_lease is None



def test_small_brain_decision_selects_and_dispatches_exact_specialist(monkeypatch):
    import json
    from kardecagent.agent.cognitive.brain_runtime import BrainContext, CognitiveBrainRuntime
    from kardecagent.agent.cognitive.coordinator import CognitiveCoordinator

    class BrainModel:
        def chat(self, messages, *, temperature=0.0):
            return json.dumps({
                "action": "delegate",
                "objective": "Implement the isolated API module",
                "specialist_id": "coding",
                "reason_code": "implementation_required",
                "requires_user_approval": False,
            })

    manager, calls = lifecycle(monkeypatch)
    dispatcher = SpecialistDispatcher(
        lease_coordinator=SpecialistAdmissionLeaseCoordinator(),
        lifecycle=manager,
    )
    coordinator = CognitiveCoordinator(
        brain=CognitiveBrainRuntime(BrainModel()),
        lifecycle=manager,
        dispatcher=dispatcher,
    )
    specialists, models = make_profiles()
    handoff = make_handoff()

    result = coordinator.coordinate(
        BrainContext(
            task_id="task-1",
            goal="Implement API module",
            current_state="Approved plan is ready",
            authorized_model="small-local",
            available_specialists=("coding",),
        ),
        handoff=handoff,
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda current_handoff, kip: SpecialistOutcome.validate(
            current_handoff,
            subtask_id=current_handoff.subtask_id,
            status="completed",
            summary="API implemented",
            evidence=("focused tests passed",),
        ),
        approval_granted=True,
    )

    assert result.status == "dispatched"
    assert result.decision.specialist_id == "coding"
    assert result.dispatch.outcome.status == "completed"
    assert [call[1]["keep_alive"] for call in calls] == [-1, "10m", 0]


def test_small_brain_non_delegate_decision_does_not_dispatch(monkeypatch):
    import json
    from kardecagent.agent.cognitive.brain_runtime import BrainContext, CognitiveBrainRuntime
    from kardecagent.agent.cognitive.coordinator import CognitiveCoordinator

    class BrainModel:
        def chat(self, messages, *, temperature=0.0):
            return json.dumps({
                "action": "decompose",
                "objective": "Split the work into smaller approved steps",
                "specialist_id": None,
                "reason_code": "no_escalation_needed",
                "requires_user_approval": False,
            })

    manager, calls = lifecycle(monkeypatch)
    dispatcher = SpecialistDispatcher(
        lease_coordinator=SpecialistAdmissionLeaseCoordinator(),
        lifecycle=manager,
    )
    coordinator = CognitiveCoordinator(
        brain=CognitiveBrainRuntime(BrainModel()),
        lifecycle=manager,
        dispatcher=dispatcher,
    )
    result = coordinator.coordinate(
        BrainContext(
            task_id="task-2",
            goal="Complete a large task",
            current_state="Current model can continue",
            authorized_model="small-local",
        ),
    )

    assert result.status == "decision_ready"
    assert result.decision.action.value == "decompose"
    assert result.dispatch is None
    assert [call[1]["keep_alive"] for call in calls] == [-1]



def test_unload_failure_is_reported_without_retrying_completed_subtask(monkeypatch):
    calls = []

    def fake_post(url, *, json, timeout):
        calls.append(json)
        if json.get("keep_alive") == 0:
            raise httpx.ConnectError("unload failed")
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.model_lifecycle.httpx.post", fake_post)
    manager = OllamaModelLifecycleManager(brain_model="brain:4b")
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=manager)
    specialists, models = make_profiles()

    result = dispatcher.dispatch(
        make_handoff(),
        specialists=specialists,
        model_profiles=models,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda current_handoff, kip: SpecialistOutcome.validate(
            current_handoff,
            subtask_id=current_handoff.subtask_id,
            status="completed",
            summary="Subtask completed",
            evidence=("tests passed",),
        ),
        approval_granted=True,
    )

    assert result.status == "reported_cleanup_warning"
    assert result.outcome.status == "completed"
    assert result.should_decompose is False
    assert result.reason == "specialist_model_unload_failed"
    assert result.lease_released is True
    assert calls == [{"model": "coder:7b", "prompt": "", "stream": False, "keep_alive": "10m"},
                     {"model": "coder:7b", "prompt": "", "stream": False, "keep_alive": 0}]


def test_non_ollama_provider_falls_back_before_model_load(monkeypatch):
    manager, calls = lifecycle(monkeypatch)
    dispatcher = SpecialistDispatcher(
        lease_coordinator=SpecialistAdmissionLeaseCoordinator(),
        lifecycle=manager,
    )
    specialists, models = make_profiles()
    unsupported = (ModelProfile(
        profile_id=models[0].profile_id,
        provider="openai",
        model_id=models[0].model_id,
        display_name="Remote coder",
        metadata_source="registry",
        context_length=8192,
        capabilities=("tools",),
    ),)

    result = dispatcher.dispatch(
        make_handoff(),
        specialists=specialists,
        model_profiles=unsupported,
        hardware_provider=make_hardware,
        budget=ResourceBudget(),
        execute_existing=lambda *args: pytest.fail("executor must not run"),
        approval_granted=True,
    )

    assert result.status == "fallback"
    assert result.reason == "specialist_provider_is_not_supported_by_ollama_lifecycle"
    assert result.lease_released is True
    assert calls == []
