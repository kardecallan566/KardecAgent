from __future__ import annotations

from types import SimpleNamespace

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.state import TaskState, TaskStatus
from kardecagent.config import Settings
from kardecagent.agent.cognitive.brain_runtime import BrainAction, BrainDecision


class FakeLLM:
    model = "authorized-small-model"


class FakeBrain:
    def __init__(self, decision=None, error=None):
        self.decision = decision or BrainDecision(
            BrainAction.DECOMPOSE, "Split the approved work into bounded subtasks",
            reason_code="multi_step_work",
        )
        self.error = error
        self.context = None

    def decide(self, context):
        self.context = context
        if self.error:
            raise self.error
        return self.decision


class FakeLifecycle:
    def __init__(self, success=True):
        self.success = success
        self.calls = 0

    def retain_brain(self):
        self.calls += 1
        return SimpleNamespace(
            success=self.success,
            detail="unavailable" if not self.success else "retained",
        )


def make_loop(brain, lifecycle):
    return AgentLoop(
        FakeLLM(),
        Settings(cognitive_brain_enabled=False),
        cognitive_brain=brain,
        cognitive_lifecycle=lifecycle,
    )


def make_task(tmp_path):
    state = TaskState("Implement the approved feature", str(tmp_path))
    state.transition(TaskStatus.RUNNING, reason="Approved task started")
    return state


def test_agentloop_requests_brain_strategy_with_compact_approved_context(tmp_path):
    brain = FakeBrain()
    lifecycle = FakeLifecycle()
    loop = make_loop(brain, lifecycle)
    state = make_task(tmp_path)
    plan = SimpleNamespace(summary="Implement feature", steps=["inspect", "implement"])
    inventory = {"total_files": 18}

    result = loop._decide_cognitive_strategy(
        tmp_path, state.task, plan, state, inventory
    )

    assert result.action is BrainAction.DECOMPOSE
    assert lifecycle.calls == 1
    assert brain.context.goal == state.task
    assert brain.context.authorized_model == "authorized-small-model"
    assert brain.context.available_specialists == ()
    assert brain.context.verified_completion is False
    assert "approved_step_count" in brain.context.current_state
    assert "conversation" not in brain.context.current_state
    assert state.events[-1].event_type == "cognitive_strategy_selected"
    assert state.events[-1].data["executor"] == "existing_agentloop"
    event_types = [event.event_type for event in state.events]
    assert "cognitive_brain_context_prepared" in event_types
    assert "cognitive_brain_inference_started" in event_types
    context_event = next(
        event for event in state.events
        if event.event_type == "cognitive_brain_context_prepared"
    )
    assert context_event.data["brain_model"] == "qwen3.5:4b"
    assert context_event.data["authorized_model"] == "authorized-small-model"
    assert context_event.data["approved_plan_step_count"] == 2
    assert context_event.data["executor"] == "existing_agentloop"


def test_brain_residency_failure_falls_back_without_calling_brain(tmp_path):
    brain = FakeBrain()
    lifecycle = FakeLifecycle(success=False)
    loop = make_loop(brain, lifecycle)
    state = make_task(tmp_path)
    plan = SimpleNamespace(summary="Implement feature", steps=["inspect"])

    result = loop._decide_cognitive_strategy(
        tmp_path, state.task, plan, state, {"total_files": 1}
    )

    assert result is None
    assert brain.context is None
    assert state.events[-1].event_type == "cognitive_brain_unavailable"


def test_brain_inference_failure_keeps_existing_orchestration_available(tmp_path):
    brain = FakeBrain(error=RuntimeError("offline"))
    lifecycle = FakeLifecycle()
    loop = make_loop(brain, lifecycle)
    state = make_task(tmp_path)
    plan = SimpleNamespace(summary="Implement feature", steps=["inspect"])

    result = loop._decide_cognitive_strategy(
        tmp_path, state.task, plan, state, {"total_files": 1}
    )

    assert result is None
    assert state.events[-1].event_type == "cognitive_brain_decision_unavailable"
    assert state.events[-1].data["error_type"] == "RuntimeError"


def test_agentloop_does_not_construct_brain_when_feature_is_disabled():
    loop = AgentLoop(FakeLLM(), Settings(cognitive_brain_enabled=False))
    assert loop._cognitive_brain is None
    assert loop._cognitive_lifecycle is None


def _write_project_registry(tmp_path, *, requires_approval=True, ram_bytes=1_000_000_000):
    from kardecagent.agent.cognitive.contracts import (
        ModelProfile,
        ModelRegistrySnapshot,
        ResourceRequirements,
        SpecialistProfile,
        SpecialistRegistrySnapshot,
    )
    from kardecagent.agent.cognitive.registry_store import (
        CognitiveRegistrySnapshot,
        CognitiveRegistryStore,
    )

    store = CognitiveRegistryStore(tmp_path)
    snapshot = CognitiveRegistrySnapshot(
        models=ModelRegistrySnapshot(profiles=(
            ModelProfile(
                profile_id="coder-profile",
                provider="ollama",
                model_id="coder:7b",
                display_name="Coder 7B",
                metadata_source="ollama_show",
                context_length=8192,
                capabilities=("tools", "structured_output"),
            ),
        )),
        specialists=SpecialistRegistrySnapshot(specialists=(
            SpecialistProfile(
                specialist_id="coding-specialist",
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
            ),
        )),
    )
    store.save(snapshot)
    return snapshot


def test_decide_cognitive_strategy_loads_project_registry_specialists(tmp_path):
    _write_project_registry(tmp_path)
    brain = FakeBrain()
    lifecycle = FakeLifecycle()
    loop = make_loop(brain, lifecycle)
    state = make_task(tmp_path)
    plan = SimpleNamespace(summary="Update src/app.py", steps=["Edit src/app.py"])

    loop._decide_cognitive_strategy(tmp_path, state.task, plan, state, {"total_files": 2})

    assert brain.context.available_specialists == ("coding-specialist",)
    context_event = next(
        event for event in state.events
        if event.event_type == "cognitive_brain_context_prepared"
    )
    assert context_event.data["specialist_count"] == 1
    assert context_event.data["registered_specialists"] == ["coding-specialist"]


def test_decide_cognitive_strategy_fails_closed_on_malformed_registry(tmp_path):
    kardec_dir = tmp_path / ".kardecagent"
    kardec_dir.mkdir(parents=True, exist_ok=True)
    (kardec_dir / "cognitive-registry.json").write_text("{not-valid-json", encoding="utf-8")

    brain = FakeBrain()
    lifecycle = FakeLifecycle()
    loop = make_loop(brain, lifecycle)
    state = make_task(tmp_path)
    plan = SimpleNamespace(summary="Update src/app.py", steps=["Edit src/app.py"])

    loop._decide_cognitive_strategy(tmp_path, state.task, plan, state, {"total_files": 2})

    assert brain.context.available_specialists == ()
    assert any(event.event_type == "cognitive_registry_unavailable" for event in state.events)


def _setup_run_environment(monkeypatch, tmp_path, *, ram_available=12_000_000_000, fail_unload=False):
    import httpx
    from kardecagent.agent.plan import ExecutionPlan
    from kardecagent.llm.hardware import GPUDevice, HardwareSnapshot
    from kardecagent.llm.model_lifecycle import OllamaModelLifecycleManager

    target = tmp_path / "src" / "app.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("VALUE = 1\n", encoding="utf-8")

    plan = ExecutionPlan(
        summary="Update src/app.py",
        steps=["Inspect and update src/app.py"],
        validation=["Read back src/app.py"],
        completion_criteria=["src/app.py updated"],
    )

    lifecycle_calls = []

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"done": True}

    def fake_post(url, *, json, timeout):
        lifecycle_calls.append(json)
        if fail_unload and json.get("keep_alive") == 0:
            raise httpx.ConnectError("unload failed")
        return FakeResp()

    monkeypatch.setattr("kardecagent.llm.model_lifecycle.httpx.post", fake_post)
    lifecycle = OllamaModelLifecycleManager(brain_model="brain:4b")

    def fake_hardware():
        return HardwareSnapshot(
            cpu_model="test-cpu",
            logical_cores=8,
            physical_memory_total_bytes=16_000_000_000,
            physical_memory_available_bytes=ram_available,
            disk_free_bytes=None,
            gpus=(GPUDevice("gpu-1", "NVIDIA", 8_000_000_000, 8_000_000_000, "test"),),
        )

    return plan, lifecycle, lifecycle_calls, fake_hardware


def test_agentloop_run_dispatches_admitted_kip_specialist_with_explicit_approval(monkeypatch, tmp_path):
    from kardecagent.agent.cognitive.admission_lease import SpecialistAdmissionLeaseCoordinator
    from kardecagent.agent.cognitive.specialist_dispatcher import SpecialistDispatcher

    _write_project_registry(tmp_path, requires_approval=True)
    plan, lifecycle, lifecycle_calls, fake_hardware = _setup_run_environment(monkeypatch, tmp_path)
    brain = FakeBrain(decision=BrainDecision(
        BrainAction.DELEGATE,
        "Update src/app.py using the coding specialist",
        specialist_id="coding-specialist",
        reason_code="specialist_selected",
        requires_user_approval=True,
    ))
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=lifecycle)
    specialist_models_used = []

    class SpecialistLLM:
        def __init__(self, model):
            self.model = model

    loop = AgentLoop(
        FakeLLM(),
        Settings(cognitive_brain_enabled=False, max_iterations=6),
        cognitive_brain=brain,
        cognitive_lifecycle=lifecycle,
        specialist_dispatcher=dispatcher,
        hardware_provider=fake_hardware,
        specialist_llm_factory=lambda model_id: specialist_models_used.append(model_id) or SpecialistLLM(model_id),
    )

    monkeypatch.setattr(loop, "_create_plan", lambda *args, **kwargs: plan)
    monkeypatch.setattr(loop.executor, "verify", lambda root, security_required=False: {
        "verified": True, "checks": [{"name": "pytest", "passed": True}],
    })
    monkeypatch.setattr(loop.executor, "_independent_review", lambda *args, **kwargs: {
        "status": "pass", "findings": [],
    })

    def fake_execute_handoff(root, parent_plan, parent_state, handoff, *, specialist_llm=None, **kwargs):
        assert specialist_llm.model == "coder:7b"
        assert handoff.allowed_paths == ("src/app.py",)
        from kardecagent.agent.specialist_handoff import SpecialistOutcome

        parent_state.record(
            "plan_step_completed",
            "Step 1 completed by specialist.",
            step=1,
            evidence="src/app.py updated",
            subtask_id=handoff.subtask_id,
            handoff_id=handoff.handoff_id,
        )
        parent_state.record(
            "specialist_subtask_finished",
            "Specialist execution returned a terminal result from the existing AgentLoop.",
            subtask_id=handoff.subtask_id,
            handoff_id=handoff.handoff_id,
            status="completed",
            evidence=["src/app.py updated"],
            criteria_evidence=[{"criterion": "src/app.py updated", "evidence": "Read back src/app.py"}],
        )
        return SpecialistOutcome.validate(
            handoff,
            subtask_id=handoff.subtask_id,
            status="completed",
            summary="Updated src/app.py",
            evidence=("src/app.py updated",),
        )

    monkeypatch.setattr(loop, "execute_specialist_handoff", fake_execute_handoff)

    approvals = []
    state = loop.run(
        tmp_path,
        "Update src/app.py",
        approval_callback=lambda _plan: True,
        specialist_approval_callback=lambda req: approvals.append(req.format_for_review()) or True,
    )

    assert state.status is TaskStatus.COMPLETED
    assert specialist_models_used == ["coder:7b"]
    assert len(approvals) == 1
    assert "coding-specialist" in approvals[0]
    assert "coder:7b" in approvals[0]
    assert [call.get("keep_alive") for call in lifecycle_calls] == [-1, "10m", 0]
    assert leases.active_lease is None
    event_types = [event.event_type for event in state.events]
    assert "cognitive_specialist_approval" in event_types
    assert "specialist_handoff_created" in event_types
    assert "specialist_handoff_returned" in event_types
    assert "independent_review" in event_types
    report_event = next(event for event in state.events if event.event_type == "execution_report")
    assert report_event.data["report"]["reconciliation"]["completion_consistent"] is True


def test_agentloop_run_falls_back_when_specialist_approval_is_rejected(monkeypatch, tmp_path):
    from kardecagent.agent.cognitive.admission_lease import SpecialistAdmissionLeaseCoordinator
    from kardecagent.agent.cognitive.specialist_dispatcher import SpecialistDispatcher

    _write_project_registry(tmp_path, requires_approval=True)
    plan, lifecycle, lifecycle_calls, fake_hardware = _setup_run_environment(monkeypatch, tmp_path)
    brain = FakeBrain(decision=BrainDecision(
        BrainAction.DELEGATE,
        "Update src/app.py using the coding specialist",
        specialist_id="coding-specialist",
        reason_code="specialist_selected",
        requires_user_approval=True,
    ))
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=lifecycle)
    loop = AgentLoop(
        FakeLLM(),
        Settings(cognitive_brain_enabled=False, max_iterations=4),
        cognitive_brain=brain,
        cognitive_lifecycle=lifecycle,
        specialist_dispatcher=dispatcher,
        hardware_provider=fake_hardware,
    )

    monkeypatch.setattr(loop, "_create_plan", lambda *args, **kwargs: plan)
    monkeypatch.setattr(
        loop,
        "execute_specialist_handoff",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("specialist must not run without approval")),
    )

    fallback_called = []

    def fake_execute_approved_plan(root, task, approved_plan, state, **kwargs):
        fallback_called.append(task)
        state.transition(TaskStatus.VERIFYING, reason="Fallback verification")
        state.transition(TaskStatus.VERIFIED, reason="Fallback verified")
        state.transition(TaskStatus.COMPLETED, reason="Fallback completed")
        state.record("completed", "Completed by authorized model.")
        return state

    monkeypatch.setattr(loop, "execute_approved_plan", fake_execute_approved_plan)
    from kardecagent.agent.orchestrator import OrchestrationError
    monkeypatch.setattr(
        "kardecagent.agent.orchestrator.Orchestrator.decompose",
        lambda *args, **kwargs: (_ for _ in ()).throw(OrchestrationError("fallback to single executor")),
    )

    state = loop.run(
        tmp_path,
        "Update src/app.py",
        approval_callback=lambda _plan: True,
        specialist_approval_callback=lambda _req: False,
    )

    assert state.status is TaskStatus.COMPLETED
    assert fallback_called == ["Update src/app.py"]
    assert [call.get("keep_alive") for call in lifecycle_calls] == [-1]
    assert leases.active_lease is None
    fallback_event = next(event for event in state.events if event.event_type == "cognitive_specialist_fallback")
    assert fallback_event.data["reason"] == "explicit_approval_required"


def test_agentloop_run_falls_back_when_specialist_resources_insufficient(monkeypatch, tmp_path):
    from kardecagent.agent.cognitive.admission_lease import SpecialistAdmissionLeaseCoordinator
    from kardecagent.agent.cognitive.specialist_dispatcher import SpecialistDispatcher

    _write_project_registry(tmp_path, requires_approval=False, ram_bytes=15_000_000_000)
    plan, lifecycle, lifecycle_calls, fake_hardware = _setup_run_environment(
        monkeypatch, tmp_path, ram_available=8_000_000_000,
    )
    brain = FakeBrain(decision=BrainDecision(
        BrainAction.DELEGATE,
        "Update src/app.py using the coding specialist",
        specialist_id="coding-specialist",
        reason_code="specialist_selected",
        requires_user_approval=False,
    ))
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=lifecycle)
    loop = AgentLoop(
        FakeLLM(),
        Settings(cognitive_brain_enabled=False, max_iterations=4),
        cognitive_brain=brain,
        cognitive_lifecycle=lifecycle,
        specialist_dispatcher=dispatcher,
        hardware_provider=fake_hardware,
    )

    monkeypatch.setattr(loop, "_create_plan", lambda *args, **kwargs: plan)

    def fake_execute_approved_plan(root, task, approved_plan, state, **kwargs):
        state.transition(TaskStatus.VERIFYING, reason="Fallback verification")
        state.transition(TaskStatus.VERIFIED, reason="Fallback verified")
        state.transition(TaskStatus.COMPLETED, reason="Fallback completed")
        state.record("completed", "Completed by authorized model.")
        return state

    monkeypatch.setattr(loop, "execute_approved_plan", fake_execute_approved_plan)
    from kardecagent.agent.orchestrator import OrchestrationError
    monkeypatch.setattr(
        "kardecagent.agent.orchestrator.Orchestrator.decompose",
        lambda *args, **kwargs: (_ for _ in ()).throw(OrchestrationError("fallback to single executor")),
    )

    state = loop.run(tmp_path, "Update src/app.py", approval_callback=lambda _plan: True)

    assert state.status is TaskStatus.COMPLETED
    assert [call.get("keep_alive") for call in lifecycle_calls] == [-1]
    assert leases.active_lease is None
    assert any(event.event_type == "cognitive_specialist_fallback" for event in state.events)


def test_agentloop_run_skips_specialist_dispatch_after_sticky_model_switch_refusal(monkeypatch, tmp_path):
    from kardecagent.agent.cognitive.admission_lease import SpecialistAdmissionLeaseCoordinator
    from kardecagent.agent.cognitive.specialist_dispatcher import SpecialistDispatcher

    _write_project_registry(tmp_path, requires_approval=False)
    plan, lifecycle, lifecycle_calls, fake_hardware = _setup_run_environment(monkeypatch, tmp_path)
    brain = FakeBrain(decision=BrainDecision(
        BrainAction.DELEGATE,
        "Update src/app.py using the coding specialist",
        specialist_id="coding-specialist",
        reason_code="specialist_selected",
        requires_user_approval=False,
    ))
    leases = SpecialistAdmissionLeaseCoordinator()
    dispatcher = SpecialistDispatcher(lease_coordinator=leases, lifecycle=lifecycle)
    loop = AgentLoop(
        FakeLLM(),
        Settings(cognitive_brain_enabled=False, max_iterations=4),
        cognitive_brain=brain,
        cognitive_lifecycle=lifecycle,
        specialist_dispatcher=dispatcher,
        hardware_provider=fake_hardware,
    )

    def create_plan_with_declined_switch(root, task, state, *args, **kwargs):
        state.record("model_switch_rejected", "User declined model switch during planning.")
        return plan

    monkeypatch.setattr(loop, "_create_plan", create_plan_with_declined_switch)

    def fake_execute_approved_plan(root, task, approved_plan, state, **kwargs):
        state.transition(TaskStatus.VERIFYING, reason="Fallback verification")
        state.transition(TaskStatus.VERIFIED, reason="Fallback verified")
        state.transition(TaskStatus.COMPLETED, reason="Fallback completed")
        state.record("completed", "Completed by authorized model.")
        return state

    monkeypatch.setattr(loop, "execute_approved_plan", fake_execute_approved_plan)
    from kardecagent.agent.orchestrator import OrchestrationError
    monkeypatch.setattr(
        "kardecagent.agent.orchestrator.Orchestrator.decompose",
        lambda *args, **kwargs: (_ for _ in ()).throw(OrchestrationError("fallback to single executor")),
    )

    state = loop.run(tmp_path, "Update src/app.py", approval_callback=lambda _plan: True)

    assert state.status is TaskStatus.COMPLETED
    assert [call.get("keep_alive") for call in lifecycle_calls] == [-1]
    assert leases.active_lease is None
    fallback_event = next(event for event in state.events if event.event_type == "cognitive_specialist_fallback")
    assert fallback_event.data["reason"] == "model_switch_declined_sticky"
