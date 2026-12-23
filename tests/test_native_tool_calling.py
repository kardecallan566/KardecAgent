from kardecagent.agent.tools_schema import TOOL_SCHEMAS, STEP_REQUIRED_TOOLS, tool_definitions, parse_tool_call
from kardecagent.llm.ollama import OllamaClient
from kardecagent.llm.client import LocalLLMClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
    def raise_for_status(self):
        return None
    def json(self):
        return self.payload


def test_native_tool_definitions_cover_all_registered_actions_and_plan_steps():
    definitions = tool_definitions()
    names = {item["function"]["name"] for item in definitions}
    assert names == set(TOOL_SCHEMAS)
    by_name = {item["function"]["name"]: item["function"]["parameters"] for item in definitions}
    for name in STEP_REQUIRED_TOOLS:
        assert "plan_step" in by_name[name]["required"]
    assert "plan_step" in by_name["read_file"]["required"]


def test_native_tool_call_normalization_passes_existing_schema_validation():
    payload = '{"tool":"write_file","arguments":{"path":"loucura.py","content":"print(10)"},"plan_step":1}'
    action = parse_tool_call(payload)
    assert action.tool == "write_file"
    assert action.arguments["path"] == "loucura.py"
    assert action.plan_step == 1


def test_ollama_native_tool_call_is_normalized(monkeypatch):
    calls = []
    def fake_post(url, *, json, timeout=None):
        if url.endswith("/api/show"):
            return FakeResponse({
                "details": {"parameter_size": "3B"},
                "model_info": {"qwen.context_length": 8192},
            })
        calls.append(json)
        return FakeResponse({"message": {"tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "loucura.py", "content": "print(10)", "plan_step": 1}}}]}})
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    response = OllamaClient().chat_with_tools([], tool_definitions())
    assert calls[0]["tools"] == tool_definitions()
    assert parse_tool_call(response.content).tool == "write_file"
    assert parse_tool_call(response.content).plan_step == 1


def test_openai_compatible_native_tool_call_is_normalized(monkeypatch):
    calls = []
    def fake_post(url, *, json, headers=None, timeout=None):
        calls.append(json)
        arguments = __import__("json").dumps({"path": "loucura.py", "plan_step": 1})
        return FakeResponse({"choices": [{"message": {"tool_calls": [{"function": {"name": "read_file", "arguments": arguments}}]}}]})
    monkeypatch.setattr("kardecagent.llm.client.httpx.post", fake_post)
    response = LocalLLMClient("http://localhost:1234", "test-model").chat_with_tools([], tool_definitions())
    assert calls[0]["tool_choice"] == "auto"
    assert parse_tool_call(response.content).tool == "read_file"

def test_escalating_router_delegates_native_tool_calls_to_active_client():
    from kardecagent.llm.client import LLMResponse
    from kardecagent.llm.router import EscalatingLLMClient
    class NativeClient:
        model = "native-model"
        def __init__(self):
            self.received_tools = None
        def chat_with_tools(self, messages, tools, *, temperature=0.2):
            self.received_tools = tools
            return LLMResponse('{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":1}', {})
        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("native method should be selected")
    client = NativeClient()
    router = EscalatingLLMClient(client)
    response = router.chat_with_tools([], tool_definitions())
    assert client.received_tools == tool_definitions()
    assert parse_tool_call(response.content).tool == "read_file"


def test_ollama_native_prose_response_retries_with_json_action_protocol(monkeypatch):
    calls = []

    def fake_post(url, *, json, timeout=None):
        calls.append(json)
        if "tools" in json:
            return FakeResponse({"message": {
                "role": "assistant",
                "content": "I will inspect the requested file now.",
            }})
        return FakeResponse({"message": {
            "role": "assistant",
            "content": '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":1}',
        }})

    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    response = client.chat_with_tools(
        [{"role": "system", "content": "KARDECAGENT_TOOL_JSON " + "Use the approved tools."}],
        tool_definitions(),
    )

    action = parse_tool_call(response.content)
    assert action.tool == "read_file"
    assert action.arguments["path"] == "loucura.py"
    assert action.plan_step == 1
    assert len(calls) == 2
    assert "tools" in calls[0]
    assert "tools" not in calls[1]
    assert response.raw["_kardecagent_tool_fallback"]["attempts"] == 1


def test_ollama_native_prose_and_invalid_fallback_fail_with_clear_diagnostic(monkeypatch):
    calls = []

    def fake_post(url, *, json, timeout=None):
        calls.append(json)
        return FakeResponse({"message": {
            "role": "assistant",
            "content": "I cannot call tools." if "tools" in json else "Still unable to do that.",
        }})

    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    import pytest
    with pytest.raises(RuntimeError, match="lfm3:latest.*valid JSON tool action"):
        client.chat_with_tools(
            [{"role": "system", "content": "KARDECAGENT_TOOL_JSON Use the approved tools."}],
            tool_definitions(),
        )
    assert len(calls) == 2
