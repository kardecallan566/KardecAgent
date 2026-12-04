from kardecagent.llm.model_capabilities import ModelCapabilityProfile
from kardecagent.llm.model_registry import ModelCapabilityRegistry
from kardecagent.llm.model_selection import ModelSelectionPlanner


class FakeProvider:
    provider_name = "ollama"

    def __init__(self, model, context_window, capabilities=()):
        self.model = model
        self.context_window = context_window
        self.capabilities = capabilities
        self.profile_calls = 0

    def get_model_capability_profile(self, *, refresh=False):
        self.profile_calls += 1
        return ModelCapabilityProfile.from_ollama_show(self.model, {
            "capabilities": list(self.capabilities),
            "model_info": {"fixture.context_length": self.context_window},
        })


def test_planner_prefers_larger_eligible_context_without_switching_any_client():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)
    small = FakeProvider("small", 4096, ["tools"])
    large = FakeProvider("large", 32768, ["tools"])
    messages = [{"role": "user", "content": "Leia os arquivos e implemente a correção."}]
    tools = [{"type": "function", "function": {"name": "read_file"}}]

    plan = planner.plan(messages, [small, large], tools=tools)

    assert plan.has_eligible_candidate is True
    assert plan.recommended_model == "large"
    assert [item.eligible for item in plan.candidates] == [True, True]
    assert small.model == "small"
    assert large.model == "large"
    assert plan.analysis.requirements.tool_calling is True


def test_planner_fails_closed_when_capability_or_context_is_unknown():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)

    class UnknownProvider:
        provider_name = "unknown"

        def __init__(self, model):
            self.model = model

        def get_model_capability_profile(self, *, refresh=False):
            return ModelCapabilityProfile.unknown(self.model)

    plan = planner.plan(
        [{"role": "user", "content": "inspect the image"}],
        [UnknownProvider("unknown-model")],
    )

    assert plan.has_eligible_candidate is False
    assert plan.recommended_model is None
    assert "context_window: unknown" in plan.candidates[0].reasons


def test_planner_reports_context_overflow_instead_of_claiming_candidate_is_eligible():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)
    small = FakeProvider("tiny", 512, [])
    messages = [{"role": "user", "content": "x " * 5000}]

    plan = planner.plan(messages, [small], output_reserve=256)

    assert plan.has_eligible_candidate is False
    assert plan.candidates[0].overflow_tokens > 0
    assert any("context_overflow" in reason for reason in plan.candidates[0].reasons)


def test_planner_preserves_provider_and_model_identity_separately():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)

    class ProviderA(FakeProvider):
        provider_name = "provider-a"

    class ProviderB(FakeProvider):
        provider_name = "provider-b"

    a = ProviderA("same-model", 32768)
    b = ProviderB("same-model", 32768)
    plan = planner.plan([{"role": "user", "content": "hello"}], [a, b])

    assert [item.provider for item in plan.candidates] == ["provider-a", "provider-b"]
    assert plan.recommended_provider in {"provider-a", "provider-b"}
    assert plan.recommended_model == "same-model"
