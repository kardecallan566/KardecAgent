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
