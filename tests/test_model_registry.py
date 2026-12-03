from kardecagent.llm.model_capabilities import ModelCapabilityProfile
from kardecagent.llm.model_registry import ModelCapabilityRegistry, ModelRequirements


def test_registry_isolates_profiles_by_provider_and_model():
    registry = ModelCapabilityRegistry()
    ollama = ModelCapabilityProfile.from_ollama_show(
        "same-name", {"capabilities": ["tools"]}
    )
    openai_compatible = ModelCapabilityProfile.unknown("same-name")

    registry.register("Ollama", ollama)
    registry.register("openai-compatible", openai_compatible)

    assert registry.get("ollama", "same-name") == ollama
    assert registry.get("openai-compatible", "same-name") == openai_compatible


def test_registry_never_guesses_capabilities_from_model_names():
    registry = ModelCapabilityRegistry()
    registry.register("ollama", ModelCapabilityProfile.unknown("qwen-coder:32b"))

    assert registry.eligible(
        "ollama", ["qwen-coder:32b"], ModelRequirements(tool_calling=True)
    ) == ()


def test_registry_filters_by_declared_capabilities_and_context():
    registry = ModelCapabilityRegistry()
    registry.register(
        "ollama",
        ModelCapabilityProfile.from_ollama_show("small", {
            "capabilities": ["tools"],
            "model_info": {"x.context_length": 4096},
        }),
    )
    registry.register(
        "ollama",
        ModelCapabilityProfile.from_ollama_show("large", {
            "capabilities": ["tools", "vision"],
            "model_info": {"x.context_length": 32768},
        }),
    )

    selected = registry.eligible(
        "ollama",
        ["small", "large"],
        ModelRequirements(tool_calling=True, vision=True, min_context_window=8192),
    )

    assert [profile.model for profile in selected] == ["large"]


def test_registry_unknown_context_is_not_eligible_when_minimum_is_required():
    registry = ModelCapabilityRegistry()
    registry.register("provider", ModelCapabilityProfile.unknown("model"))

    assessment = registry.assess(
        registry.get("provider", "model"),
        ModelRequirements(min_context_window=2048),
    )

    assert assessment.eligible is False
    assert assessment.reasons == ("context_window: unknown",)


def test_registry_discovery_caches_provider_profile_and_can_refresh():
    registry = ModelCapabilityRegistry()

    class Client:
        model = "dynamic-model"

        def __init__(self):
            self.calls = 0

        def get_model_capability_profile(self, *, refresh=False):
            self.calls += 1
            return ModelCapabilityProfile.from_ollama_show(
                self.model, {"capabilities": ["tools"] if self.calls > 1 else []}
            )

    client = Client()
    first = registry.discover("ollama", client)
    cached = registry.discover("ollama", client)
    refreshed = registry.discover("ollama", client, refresh=True)

    assert first.tool_calling is False
    assert cached == first
    assert refreshed.tool_calling is True
    assert client.calls == 2


def test_registry_invalidates_one_model_or_entire_provider():
    registry = ModelCapabilityRegistry()
    for model in ("one", "two"):
        registry.register("provider", ModelCapabilityProfile.unknown(model))
    registry.register("other", ModelCapabilityProfile.unknown("one"))

    registry.invalidate("provider", "one")
    assert registry.get("provider", "one") is None
    assert registry.get("provider", "two") is not None
    registry.invalidate("provider")
    assert registry.get("provider", "two") is None
    assert registry.get("other", "one") is not None



def test_requirements_reject_integer_values_instead_of_coercing_booleans():
    import pytest

    with pytest.raises(ValueError, match="tool_calling"):
        ModelRequirements(tool_calling=1)


def test_discovery_rejects_a_profile_for_a_different_model():
    registry = ModelCapabilityRegistry()

    class MismatchedClient:
        model = "requested-model"

        def get_model_capability_profile(self, *, refresh=False):
            return ModelCapabilityProfile.from_ollama_show(
                "different-model", {"capabilities": ["tools"]}
            )

    profile = registry.discover("ollama", MismatchedClient())

    assert profile.model == "requested-model"
    assert profile.tool_calling is None
