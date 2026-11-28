from kardecagent.agent.model_intelligence import (
    ModelCapability, ModelCapabilityCatalog,
)


class FakeModel:
    def __init__(self, model, capabilities=None, available=True):
        self.model = model
        self.model_capabilities = capabilities
        self.available = available


def test_inventory_uses_only_explicit_capability_metadata():
    catalog = ModelCapabilityCatalog.from_clients([
        FakeModel("local-coder", {"strengths": ["coding"], "context_window": 32000}),
        FakeModel("unknown-model"),
    ])
    inventory = catalog.inventory()
    assert inventory[0]["strengths"] == ["coding"]
    assert inventory[0]["context_window"] == 32000
    assert inventory[1]["strengths"] == []
    assert inventory[1]["context_window"] is None
    assert inventory[1]["metadata_source"] == "unknown"


def test_recommendation_prefers_declared_strength_for_subtask():
    catalog = ModelCapabilityCatalog([
        ModelCapability("primary", strengths=("reasoning",)),
        ModelCapability("coder", strengths=("coding",)),
    ])
    result = catalog.recommend(objective="Implement the Python module", role="developer")
    assert result.model == "coder"
    assert result.matched_strengths == ("coding",)
    assert result.requires_approval is True


def test_unknown_capabilities_keep_first_available_model():
    catalog = ModelCapabilityCatalog.from_clients([
        FakeModel("primary"),
        FakeModel("secondary"),
    ])
    result = catalog.recommend(objective="Implement and test the application")
    assert result.model == "primary"
    assert result.capability_confidence == "low"
    assert "retain" in result.reason


def test_unavailable_models_are_excluded():
    catalog = ModelCapabilityCatalog.from_clients([
        FakeModel("offline", {"strengths": ["coding"]}, available=False),
        FakeModel("primary"),
    ])
    assert catalog.recommend(objective="implement code").model == "primary"


def test_invalid_provider_metadata_is_safely_ignored():
    catalog = ModelCapabilityCatalog.from_clients([
        FakeModel("bad", {
            "strengths": "coding",
            "context_window": True,
            "tool_calling": "yes",
            "reasoning_level": "superhuman",
        })
    ])
    item = catalog.inventory()[0]
    assert item["strengths"] == []
    assert item["context_window"] is None
    assert item["tool_calling"] is None
    assert item["reasoning_level"] == "unknown"


def test_ollama_capability_reader_uses_show_metadata(monkeypatch):
    from kardecagent.llm.ollama import OllamaClient

    client = OllamaClient(model="vision-model")
    monkeypatch.setattr(client, "show_model", lambda model=None: {
        "capabilities": ["completion", "tools", "vision"],
        "model_info": {
            "llama.context_length": 32768,
            "general.parameter_count": 8000000000,
        },
    })
    catalog = ModelCapabilityCatalog.from_clients([client])
    item = catalog.inventory()[0]
    assert item["strengths"] == ["vision"]
    assert item["context_window"] == 32768
    assert item["tool_calling"] is True
    assert item["metadata_source"] == "provider"


def test_ollama_missing_metadata_stays_unknown(monkeypatch):
    from kardecagent.llm.ollama import OllamaClient

    client = OllamaClient(model="unknown-model")
    monkeypatch.setattr(client, "show_model", lambda model=None: {"details": {}})
    item = ModelCapabilityCatalog.from_clients([client]).inventory()[0]
    assert item["context_window"] is None
    assert item["tool_calling"] is None
    assert item["strengths"] == []


def test_provider_inventory_refresh_exposes_new_models_to_catalog():
    from kardecagent.llm.router import EscalatingLLMClient

    primary = FakeModel("primary", {"strengths": ["reasoning"]})
    coder = FakeModel("coder", {"strengths": ["coding"]})
    llm = EscalatingLLMClient(primary, alternatives_provider=lambda: [coder])
    llm.refresh_inventory()
    catalog = ModelCapabilityCatalog.from_clients(llm.clients)
    assert [item["model"] for item in catalog.capabilities] == ["primary", "coder"]
    assert catalog.recommend(objective="Implement a module").model == "coder"


def test_specialist_role_contributes_to_capability_matching():
    catalog = ModelCapabilityCatalog([
        ModelCapability("primary", strengths=("reasoning",)),
        ModelCapability("coder", strengths=("coding",)),
    ])
    assert catalog.recommend(objective="Build the requested feature", role="developer").model == "coder"
