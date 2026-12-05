from __future__ import annotations

import json

import pytest

from kardecagent.agent.cognitive.brain_runtime import (
    BrainAction, BrainContext, BrainRuntimeError, CognitiveBrainRuntime,
)
from kardecagent.llm.model_lifecycle import OllamaModelLifecycleManager


class FakeBrain:
    def __init__(self, value):
        self.value = value
        self.messages = None

    def chat(self, messages, *, temperature=0.0):
        self.messages = messages
        return self.value


def context(**changes):
    values = dict(
        task_id="task-1", goal="Implement feature", current_state="Plan ready",
        authorized_model="small-local", available_specialists=("coding", "testing"),
    )
    values.update(changes)
    return BrainContext(**values)


def decision(**changes):
    values = dict(
        action="delegate", objective="Implement the isolated module",
        specialist_id="coding", reason_code="implementation_needed",
        requires_user_approval=False,
    )
    values.update(changes)
    return json.dumps(values)


def test_brain_runtime_returns_validated_delegate_decision():
    model = FakeBrain(decision())
    result = CognitiveBrainRuntime(model).decide(context())
    assert result.action is BrainAction.DELEGATE
    assert result.specialist_id == "coding"
    assert model.messages[0]["role"] == "system"
    assert "chain of thought" in model.messages[0]["content"]


def test_brain_rejects_specialist_outside_registry():
    with pytest.raises(BrainRuntimeError, match="outside the available registry"):
        CognitiveBrainRuntime(FakeBrain(decision(specialist_id="unknown"))).decide(context())


def test_brain_rejects_unverified_finish_contract():
    with pytest.raises(BrainRuntimeError, match="verified completion evidence"):
        CognitiveBrainRuntime(FakeBrain(decision(action="finish", specialist_id=None))).decide(context())


def test_brain_rejects_extra_fields():
    payload = json.loads(decision())
    payload["permissions_granted"] = ["filesystem"]
    with pytest.raises(BrainRuntimeError, match="unexpected fields"):
        CognitiveBrainRuntime(FakeBrain(json.dumps(payload))).decide(context())


def test_brain_rejects_non_boolean_approval():
    with pytest.raises(BrainRuntimeError, match="must be a boolean"):
        CognitiveBrainRuntime(FakeBrain(decision(requires_user_approval="yes"))).decide(context())


def test_brain_context_rejects_string_as_specialist_collection():
    with pytest.raises(BrainRuntimeError):
        context(available_specialists="coding")


def test_lifecycle_never_unloads_persistent_brain(monkeypatch):
    manager = OllamaModelLifecycleManager(brain_model="qwen3.5:4b")
    result = manager.unload("qwen3.5:4b")
    assert not result.success
    assert result.detail == "persistent_brain_model_cannot_be_unloaded"


def test_lifecycle_keeps_brain_resident_indefinitely(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self): pass
        def json(self): return {"done": True}

    def fake_post(url, *, json, timeout):
        calls.append((url, json, timeout))
        return Response()

    monkeypatch.setattr("kardecagent.llm.model_lifecycle.httpx.post", fake_post)
    manager = OllamaModelLifecycleManager(brain_model="qwen3.5:4b")
    result = manager.load("qwen3.5:4b")
    assert result.success
    assert result.operation == "retain_brain"
    assert calls[0][1]["keep_alive"] == -1


def test_lifecycle_load_and_unload_payloads(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self): pass
        def json(self): return {"done": True}

    def fake_post(url, *, json, timeout):
        calls.append((url, json, timeout))
        return Response()

    monkeypatch.setattr("kardecagent.llm.model_lifecycle.httpx.post", fake_post)
    manager = OllamaModelLifecycleManager(brain_model="brain")
    assert manager.load("coder:latest").success
    assert manager.unload("coder:latest").success
    assert calls[0][1]["keep_alive"] == "10m"
    assert calls[1][1]["keep_alive"] == 0


def test_brain_allows_finish_only_with_verified_completion():
    model = FakeBrain(decision(action="finish", specialist_id=None))
    result = CognitiveBrainRuntime(model).decide(context(verified_completion=True))
    assert result.action is BrainAction.FINISH
