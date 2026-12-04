from kardecagent.llm.model_capabilities import ModelCapabilityProfile
from kardecagent.llm.router import EscalatingLLMClient


class FakeProvider:
    provider_name = "ollama"

    def __init__(self, model, context_window, capabilities=()):
        self.model = model
        self.context_window = context_window
        self.capabilities = capabilities

    def get_model_capability_profile(self, *, refresh=False):
        return ModelCapabilityProfile.from_ollama_show(self.model, {
            "capabilities": list(self.capabilities),
            "model_info": {"fixture.context_length": self.context_window},
        })

    def chat(self, messages, *, temperature=0.2):
        return type("Response", (), {"content": "ok", "raw": {}})()


def test_router_task_route_is_explanatory_and_does_not_switch():
    primary = FakeProvider("primary", 4096, ["tools"])
    alternative = FakeProvider("alternative", 32768, ["tools"])
    router = EscalatingLLMClient(primary, [alternative])

    plan = router.plan_task_route(
        [{"role": "user", "content": "Read this project and fix the bug."}],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )

    assert plan.recommended_model == "alternative"
    assert router.model == "primary"


def test_router_task_escalation_requires_approval_and_switches_only_after_it():
    primary = FakeProvider("primary", 4096, ["tools"])
    alternative = FakeProvider("alternative", 32768, ["tools"])
    router = EscalatingLLMClient(primary, [alternative])
    requests = []
    router.set_approval_callback(lambda request: requests.append(request) or True)

    switched, request = router.request_task_capability_escalation(
        [{"role": "user", "content": "Read this project and fix the bug."}],
        "The current model does not have enough context headroom.",
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )

    assert switched is True
    assert request is not None
    assert request.target_model == "alternative"
    assert router.model == "alternative"
    assert len(requests) == 1


def test_router_task_escalation_never_switches_without_approval():
    primary = FakeProvider("primary", 4096, ["tools"])
    alternative = FakeProvider("alternative", 32768, ["tools"])
    router = EscalatingLLMClient(primary, [alternative])
    router.set_approval_callback(lambda _request: False)

    switched, request = router.request_task_capability_escalation(
        [{"role": "user", "content": "Read this project and fix the bug."}],
        "The current model does not have enough context headroom.",
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )

    assert switched is False
    assert request is not None
    assert router.model == "primary"
