from kardecagent.llm.client import LocalLLMClient
from kardecagent.llm.ollama import OllamaClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def test_ollama_uses_constrained_json_only_for_tool_execution(monkeypatch):
    calls = []

    def fake_post(url, *, json, headers=None, timeout=None):
        if url.endswith("/api/show"):
            return FakeResponse({
                "details": {"parameter_size": "3B"},
                "model_info": {"qwen.context_length": 8192},
            })
        calls.append(json)
        return FakeResponse({"message": {"content": '{"tool":"read_file","arguments":{"path":"a.py"}}'}})

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    client = OllamaClient()
    client.chat([{"role": "system", "content": "KARDECAGENT_TOOL_JSON: return JSON"}])
    client.chat([{"role": "system", "content": "Normal conversation"}])

    assert calls[0]["format"] == "json"
    assert "format" not in calls[1]


def test_openai_compatible_client_uses_json_object_only_for_tool_execution(monkeypatch):
    calls = []

    def fake_post(url, *, json, headers=None, timeout=None):
        calls.append(json)
        return FakeResponse({"choices": [{"message": {"content": '{"tool":"read_file","arguments":{"path":"a.py"}}'}}]})

    monkeypatch.setattr("kardecagent.llm.client.httpx.post", fake_post)
    client = LocalLLMClient("http://127.0.0.1:1234", "fixture-model")
    client.chat([{"role": "system", "content": "KARDECAGENT_TOOL_JSON: return JSON"}])
    client.chat([{"role": "system", "content": "Normal conversation"}])

    assert calls[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in calls[1]
