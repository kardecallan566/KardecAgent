from __future__ import annotations

from typing import Any

import pytest

from kardecagent.llm.client import LLMResponse
from kardecagent.llm.router import AdaptiveLLMClient, EscalatingLLMClient, ModelRouter


class FakeClient:
    def __init__(self, model: str, content: str = "ok", error: Exception | None = None):
        self.model = model
        self.content = content
        self.error = error
        self.calls: list[list[dict[str, Any]]] = []

    def chat(self, messages, *, temperature=0.2):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return LLMResponse(self.content, {"model": self.model, "temperature": temperature})


def test_short_conversational_question_uses_fast_model():
    router = ModelRouter("qwen-coder:9b", "qwen-fast:1b")
    decision = router.decide([{"role": "user", "content": "quanto é 5+3?"}])

    assert decision.tier == "fast"
    assert decision.model == "qwen-fast:1b"


@pytest.mark.parametrize(
    "task",
    [
        "Implemente autenticação com testes.",
        "Corrija o bug no parser.",
        "Create a new project and add a React editor.",
        "Refactor this module and update the tests.",
        "Planeje a arquitetura do projeto.",
    ],
)
def test_software_engineering_requests_use_primary_model(task):
    router = ModelRouter("qwen-coder:9b", "qwen-fast:1b")
    decision = router.decide([{"role": "user", "content": task}])

    assert decision.tier == "primary"
    assert decision.model == "qwen-coder:9b"


def test_json_task_context_routes_using_the_actual_task_not_context_size():
    router = ModelRouter("qwen-coder:9b", "qwen-fast:1b")
    decision = router.decide([
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": '{"task":"quanto é 5+3?","project_files":["a.py","b.py"]}'},
    ])

    assert decision.tier == "fast"


def test_planning_phase_and_tool_protocol_always_use_primary():
    router = ModelRouter("qwen-coder:9b", "qwen-fast:1b")
    planning = router.decide([
        {"role": "system", "content": "You are in the planning phase."},
        {"role": "user", "content": "What is 5+3?"},
    ])
    tool = router.decide([
        {"role": "user", "content": "What is 5+3?"},
        {"role": "assistant", "content": '{"tool":"write_file"}'},
    ])

    assert planning.tier == "primary"
    assert tool.tier == "primary"


def test_code_and_long_requests_use_primary():
    router = ModelRouter("qwen-coder:9b", "qwen-fast:1b")
    code = router.decide([{"role": "user", "content": "Review this: def add(a, b): return a + b"}])
    long = router.decide([{"role": "user", "content": "hello " * 150}])

    assert code.tier == "primary"
    assert long.tier == "primary"


def test_router_records_selected_tier_and_model_in_response_metadata():
    primary = FakeClient("qwen-coder:9b")
    fast = FakeClient("qwen-fast:1b")
    client = AdaptiveLLMClient(primary, fast)

    response = client.chat([{"role": "user", "content": "quanto é 5+3?"}], temperature=0.0)

    assert len(fast.calls) == 1
    assert not primary.calls
    assert response.raw["_kardecagent_routing"] == {
        "tier": "fast",
        "model": "qwen-fast:1b",
        "reason": "short conversational request",
        "fallback": False,
    }


def test_fast_model_failure_falls_back_to_primary_without_losing_request():
    primary = FakeClient("qwen-coder:9b", content="primary response")
    fast = FakeClient("qwen-fast:1b", error=RuntimeError("model not loaded"))
    client = AdaptiveLLMClient(primary, fast)
    client.set_approval_callback(lambda request: True)
    messages = [{"role": "user", "content": "quanto é 5+3?"}]

    response = client.chat(messages)

    assert response.content == "primary response"
    assert fast.calls == [messages]
    assert primary.calls == [messages]
    route = response.raw["_kardecagent_routing"]
    assert route["tier"] == "primary"
    assert route["model"] == "qwen-coder:9b"
    assert route["fallback"] is True


def test_router_uses_primary_when_fast_model_is_not_configured():
    router = ModelRouter("qwen-coder:9b", "")
    decision = router.decide([{"role": "user", "content": "hello"}])

    assert decision.tier == "primary"
    assert "not configured" in decision.reason


def test_primary_model_failure_is_not_hidden_by_another_fallback():
    primary = FakeClient("qwen-coder:9b", error=RuntimeError("primary failed"))
    fast = FakeClient("qwen-fast:1b")
    client = AdaptiveLLMClient(primary, fast)

    with pytest.raises(RuntimeError, match="primary failed"):
        client.chat([{"role": "user", "content": "implement a feature"}])


def test_fast_model_is_not_retried_for_every_request_after_failure():
    primary = FakeClient("qwen-coder:9b", content="primary response")
    fast = FakeClient("qwen-fast:1b", error=RuntimeError("model not loaded"))
    client = AdaptiveLLMClient(primary, fast)
    client.set_approval_callback(lambda request: True)
    messages = [{"role": "user", "content": "quanto é 5+3?"}]

    first = client.chat(messages)
    second = client.chat(messages)

    assert len(fast.calls) == 1
    assert len(primary.calls) == 2
    assert first.raw["_kardecagent_routing"]["fallback"] is True
    assert second.raw["_kardecagent_routing"]["fallback"] is True
    assert "disabled after an earlier failure" in second.raw["_kardecagent_routing"]["reason"]



def test_fast_model_failure_does_not_switch_without_user_approval():
    primary = FakeClient("qwen-coder:9b", content="primary response")
    fast = FakeClient("qwen-fast:1b", error=RuntimeError("model not loaded"))
    client = AdaptiveLLMClient(primary, fast)

    with pytest.raises(RuntimeError, match="not approved"):
        client.chat([{"role": "user", "content": "quanto é 5+3?"}])

    assert len(primary.calls) == 0
    assert len(fast.calls) == 1


def test_escalating_client_asks_approval_and_retries_on_stronger_model():
    primary = FakeClient("qwen-coder:3b", error=RuntimeError("provider unavailable"))
    stronger = FakeClient("qwen-coder:14b", content="completed")
    requests = []
    client = EscalatingLLMClient(primary, [stronger])
    client.set_approval_callback(lambda request: requests.append(request) or True)

    response = client.chat([{"role": "user", "content": "implement feature"}])

    assert response.content == "completed"
    assert len(requests) == 1
    assert requests[0].current_model == "qwen-coder:3b"
    assert requests[0].target_model == "qwen-coder:14b"
    assert response.raw["_kardecagent_escalation"]["from_model"] == "qwen-coder:3b"
    assert response.raw["_kardecagent_escalation"]["to_model"] == "qwen-coder:14b"


def test_escalating_client_keeps_current_model_when_user_rejects():
    primary = FakeClient("qwen-coder:3b")
    stronger = FakeClient("qwen-coder:14b")
    client = EscalatingLLMClient(primary, [stronger])
    client.set_approval_callback(lambda request: False)

    approved, request = client.request_escalation("repeated invalid tool calls")

    assert not approved
    assert request is not None
    assert client.model == "qwen-coder:3b"
    assert not stronger.calls


def test_escalating_client_does_not_switch_without_an_approval_callback():
    primary = FakeClient("qwen-coder:3b")
    stronger = FakeClient("qwen-coder:14b")
    client = EscalatingLLMClient(primary, [stronger])

    approved, request = client.request_escalation("stalled")

    assert not approved
    assert request is not None
    assert client.model == "qwen-coder:3b"



def test_escalation_approval_is_scoped_to_one_task():
    primary = FakeClient("qwen-coder:3b")
    stronger = FakeClient("qwen-coder:14b")
    client = EscalatingLLMClient(primary, [stronger])
    client.set_approval_callback(lambda request: True)

    approved, _request = client.request_escalation("repeated verification failures")
    assert approved
    assert client.model == "qwen-coder:14b"

    client.set_approval_callback(lambda request: True)

    assert client.model == "qwen-coder:3b"



def test_escalation_refreshes_ollama_inventory_before_requesting_approval():
    primary = FakeClient("qwen-coder:3b")
    discovered = FakeClient("qwen-coder:14b")
    refresh_calls = []
    requests = []
    client = EscalatingLLMClient(
        primary,
        alternatives_provider=lambda: refresh_calls.append(True) or [discovered],
    )
    client.set_approval_callback(lambda request: requests.append(request) or True)

    approved, request = client.request_escalation("model needs stronger coding capability")

    assert approved
    assert request is not None
    assert refresh_calls == [True]
    assert request.target_model == "qwen-coder:14b"
    assert requests == [request]
    assert client.model == "qwen-coder:14b"



def test_escalation_refresh_drops_models_removed_from_ollama():
    primary = FakeClient("qwen-coder:3b")
    stale = FakeClient("qwen-coder:14b")
    current = FakeClient("qwen-coder:32b")
    requests = []
    client = EscalatingLLMClient(
        primary,
        [stale],
        alternatives_provider=lambda: [current],
    )
    client.set_approval_callback(lambda request: requests.append(request) or True)

    approved, request = client.request_escalation("primary model failed")

    assert approved
    assert request is not None
    assert request.target_model == "qwen-coder:32b"
    assert client.model == "qwen-coder:32b"
    assert [item.model for item in client.clients] == ["qwen-coder:3b", "qwen-coder:32b"]


def test_file_inspection_protocol_uses_primary_model():
    router = ModelRouter("qwen-coder:9b", "qwen-fast:1b")
    decision = router.decide([
        {"role": "system", "content": "KardecAgent implementation phase. Use read_file for inspection."},
        {"role": "user", "content": '{"task":"read loucura.py"}'},
    ])
    assert decision.tier == "primary"


def test_escalating_client_allows_only_one_model_switch_per_task():
    primary = FakeClient("qwen-coder:3b")
    stronger = FakeClient("qwen-coder:14b")
    strongest = FakeClient("qwen-coder:32b")
    requests = []
    client = EscalatingLLMClient(primary, [stronger, strongest])
    client.set_approval_callback(lambda request: requests.append(request) or True)
    approved, request = client.request_escalation("first bounded escalation")
    assert approved and request is not None
    approved_again, request_again = client.request_escalation("second failure in same task")
    assert not approved_again and request_again is None
    assert client.model == "qwen-coder:14b"
    assert len(requests) == 1
    client.set_approval_callback(lambda request: requests.append(request) or True)
    approved_new_task, _ = client.request_escalation("new task may escalate once")
    assert approved_new_task



def test_planning_marker_always_selects_primary_model():
    router = ModelRouter("qwen3.5:4b", "qwen3.5:2b")
    decision = router.decide([
        {"role": "system", "content": "KARDECAGENT_PLANNING Return a structured execution plan."},
        {"role": "user", "content": "Create a plan to update one file."},
    ])

    assert decision.tier == "primary"
    assert decision.model == "qwen3.5:4b"
