import pytest

from kardecagent.llm.provider_contract import (
    ProviderContractError,
    inspect_chat_response,
    validate_chat_response,
)


class Response:
    def __init__(self, content, raw=None):
        self.content = content
        self.raw = raw


@pytest.mark.parametrize("response", [
    Response("hello"),
    Response('{"tool":"read_file","arguments":{"path":"README.md"}}', {}),
])
def test_provider_contract_accepts_normalized_chat_responses(response):
    report = inspect_chat_response(response, provider="fake", model="contract-test")

    assert report.passed is True
    assert "content_is_non_empty" in report.checks
    assert validate_chat_response(
        response, provider="fake", model="contract-test"
    ) is response


@pytest.mark.parametrize(("response", "failure"), [
    (Response("  "), "content_is_empty"),
    (Response(None), "content_is_not_text"),
    (Response("ok", []), "raw_metadata_is_not_mapping"),
    (object(), "content_is_not_text"),
])
def test_provider_contract_rejects_invalid_response_shapes(response, failure):
    report = inspect_chat_response(response, provider="fake", model="bad-provider")

    assert report.passed is False
    assert failure in report.failures
    with pytest.raises(ProviderContractError, match=failure):
        validate_chat_response(response, provider="fake", model="bad-provider")



def test_escalating_client_rejects_malformed_provider_response():
    from kardecagent.llm.router import EscalatingLLMClient

    class BrokenProvider:
        model = "broken"
        provider_name = "fake"

        def chat(self, messages, *, temperature=0.2):
            return Response("")

    client = EscalatingLLMClient(BrokenProvider())
    with pytest.raises(ProviderContractError, match="content_is_empty"):
        client.chat([{"role": "user", "content": "hello"}])


def test_capability_escalation_skips_unknown_models_and_requires_approval():
    from kardecagent.llm.model_capabilities import ModelCapabilityProfile
    from kardecagent.llm.model_registry import ModelRequirements
    from kardecagent.llm.router import EscalatingLLMClient

    class Provider:
        provider_name = "fake"

        def __init__(self, model, profile):
            self.model = model
            self.profile = profile

        def get_model_capability_profile(self, *, refresh=False):
            return self.profile

        def chat(self, messages, *, temperature=0.2):
            return Response("ok", {})

    primary = Provider("primary", ModelCapabilityProfile.unknown("primary"))
    unknown = Provider("unknown", ModelCapabilityProfile.unknown("unknown"))
    capable = Provider(
        "capable",
        ModelCapabilityProfile.from_ollama_show("capable", {"capabilities": ["tools"]}),
    )
    client = EscalatingLLMClient(primary, [unknown, capable])
    approvals = []
    client.set_approval_callback(lambda request: approvals.append(request) or True)

    eligible = client.eligible_clients(ModelRequirements(tool_calling=True))
    assert [item.model for item in eligible] == ["capable"]

    switched, request = client.request_capability_escalation(
        ModelRequirements(tool_calling=True),
        "The task requires provider-declared tool calling.",
    )

    assert switched is True
    assert request is not None
    assert request.target_model == "capable"
    assert client.model == "capable"
    assert len(approvals) == 1


def test_capability_escalation_does_not_switch_without_approval():
    from kardecagent.llm.model_capabilities import ModelCapabilityProfile
    from kardecagent.llm.model_registry import ModelRequirements
    from kardecagent.llm.router import EscalatingLLMClient

    class Provider:
        provider_name = "fake"

        def __init__(self, model, profile):
            self.model = model
            self.profile = profile

        def get_model_capability_profile(self, *, refresh=False):
            return self.profile

        def chat(self, messages, *, temperature=0.2):
            return Response("ok", {})

    primary = Provider("primary", ModelCapabilityProfile.unknown("primary"))
    capable = Provider(
        "capable",
        ModelCapabilityProfile.from_ollama_show("capable", {"capabilities": ["tools"]}),
    )
    client = EscalatingLLMClient(primary, [capable])
    client.set_approval_callback(lambda _request: False)

    switched, request = client.request_capability_escalation(
        ModelRequirements(tool_calling=True), "tool calling required"
    )

    assert switched is False
    assert request is not None
    assert client.model == "primary"



def test_ollama_adapter_satisfies_normalized_chat_contract(monkeypatch):
    from kardecagent.llm.ollama import OllamaClient

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"role": "assistant", "content": "ollama-ok"}}

    client = OllamaClient(model="fixture-model")
    monkeypatch.setattr(client, "prepare_context", lambda messages: (messages, {
        "effective_output_reserve": 128,
        "output_reserve": 128,
        "context_window": None,
        "prompt_tokens": 12,
        "working_limit": 512,
        "safety_margin": 10,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", lambda *args, **kwargs: FakeResponse())

    response = client.chat([{"role": "user", "content": "hello"}])

    assert response.content == "ollama-ok"
    assert validate_chat_response(response, provider="ollama", model=client.model) is response


def test_openai_compatible_adapter_satisfies_normalized_chat_contract(monkeypatch):
    from kardecagent.llm.client import LocalLLMClient

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "compatible-ok"}}]}

    client = LocalLLMClient("http://localhost:1234/v1", "fixture-model")
    monkeypatch.setattr("kardecagent.llm.client.httpx.post", lambda *args, **kwargs: FakeResponse())

    response = client.chat([{"role": "user", "content": "hello"}])

    assert response.content == "compatible-ok"
    assert validate_chat_response(
        response, provider="openai-compatible", model=client.model
    ) is response


def test_openai_compatible_native_tool_call_is_normalized_to_contract_json(monkeypatch):
    import json

    from kardecagent.llm.client import LocalLLMClient

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{
                "message": {
                    "tool_calls": [{
                        "function": {
                            "name": "read_file",
                            "arguments": '{"path":"README.md","plan_step":2}',
                        }
                    }]
                }
            }]}

    client = LocalLLMClient("http://localhost:1234/v1", "fixture-model")
    monkeypatch.setattr("kardecagent.llm.client.httpx.post", lambda *args, **kwargs: FakeResponse())

    response = client.chat_with_tools(
        [{"role": "user", "content": "read README"}],
        [{"type": "function", "function": {"name": "read_file"}}],
    )
    payload = json.loads(response.content)

    assert payload == {
        "tool": "read_file",
        "arguments": {"path": "README.md"},
        "plan_step": 2,
    }
    assert validate_chat_response(
        response, provider="openai-compatible", model=client.model
    ) is response
