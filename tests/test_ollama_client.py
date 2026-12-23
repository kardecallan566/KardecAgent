from kardecagent.cli import _build_llm
from kardecagent.config import Settings
from kardecagent.llm import OllamaClient


def test_settings_default_to_ollama():
    settings = Settings()
    assert settings.llm_provider == "ollama"
    assert settings.ollama_base_url == "http://127.0.0.1:11434"
    assert settings.llm_model == "qwen3.5:4b"


def test_build_llm_uses_ollama(monkeypatch):
    from kardecagent.llm.router import EscalatingLLMClient

    monkeypatch.setattr(
        "kardecagent.llm.ollama.OllamaClient.list_models",
        lambda self: [{"name": "qwen3.5:4b", "size": 2_000_000_000}],
    )
    client = _build_llm(Settings())
    assert isinstance(client, EscalatingLLMClient)
    assert client.clients[0].base_url == "http://127.0.0.1:11434"
    assert client.model == "qwen3.5:4b"


def test_ollama_client_chat_uses_native_api(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "message": {
                    "role": "assistant",
                    "content": "KARDECAGENT_OK",
                }
            }

    def fake_post(url, **kwargs):
        calls["url"] = url
        calls["kwargs"] = kwargs
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    client = OllamaClient()
    response = client.chat(
        [{"role": "user", "content": "Health check."}],
        temperature=0.0,
    )

    assert response.content == "KARDECAGENT_OK"
    assert calls["url"] == "http://127.0.0.1:11434/api/chat"
    assert calls["kwargs"]["json"]["model"] == "qwen3.5:4b"
    assert calls["kwargs"]["json"]["stream"] is False
    assert calls["kwargs"]["json"]["options"]["temperature"] == 0.0


def test_ollama_client_list_models(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"models": [{"name": "qwen3-coder:30b"}]}

    monkeypatch.setattr(
        "kardecagent.llm.ollama.httpx.get",
        lambda *args, **kwargs: FakeResponse(),
    )

    assert OllamaClient().list_models() == [{"name": "qwen3-coder:30b"}]


def test_ollama_client_show_model(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"details": {"family": "qwen", "parameter_size": "4B", "quantization_level": "Q4_K_M"}, "capabilities": ["tools"]}

    def fake_post(url, **kwargs):
        calls["url"] = url
        calls["json"] = kwargs["json"]
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    metadata = OllamaClient().show_model("qwen3.5:4b")
    assert calls["url"].endswith("/api/show")
    assert calls["json"]["model"] == "qwen3.5:4b"
    assert metadata["details"]["quantization_level"] == "Q4_K_M"
    assert "tools" in metadata["capabilities"]


def test_ollama_client_server_version(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"version": "0.12.0"}

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.get", lambda *args, **kwargs: FakeResponse())
    assert OllamaClient().server_version() == "0.12.0"



def test_build_llm_discovers_installed_models_and_creates_escalation_pool(monkeypatch):
    from kardecagent.llm.router import EscalatingLLMClient

    monkeypatch.setattr(
        "kardecagent.llm.ollama.OllamaClient.list_models",
        lambda self: [
            {"name": "qwen-coder:3b", "size": 3_000_000_000},
            {"name": "qwen-coder:14b", "size": 9_000_000_000},
            {"name": "llama:8b", "size": 5_000_000_000},
        ],
    )
    settings = Settings(llm_model="qwen-coder:3b")

    client = _build_llm(settings)

    assert isinstance(client, EscalatingLLMClient)
    assert client.model == "qwen-coder:3b"
    assert [item.model for item in client.clients[1:]] == ["llama:8b", "qwen-coder:14b"]


def test_build_llm_never_silently_replaces_missing_configured_primary(monkeypatch):
    from kardecagent.llm.router import EscalatingLLMClient

    monkeypatch.setattr(
        "kardecagent.llm.ollama.OllamaClient.list_models",
        lambda self: [
            {"name": "general:2b", "size": 2_000_000_000},
            {"name": "qwen-coder:4b", "size": 3_000_000_000},
            {"name": "qwen-coder:14b", "size": 9_000_000_000},
        ],
    )

    client = _build_llm(Settings(llm_model="not-installed:latest"))

    assert isinstance(client, EscalatingLLMClient)
    assert client.model == "not-installed:latest"
    assert [item.model for item in client.clients[1:]] == [
        "general:2b", "qwen-coder:4b", "qwen-coder:14b"
    ]


def test_build_llm_uses_smallest_installed_model_as_fast_route_when_enabled(monkeypatch):
    from kardecagent.llm.router import AdaptiveLLMClient, EscalatingLLMClient

    monkeypatch.setattr(
        "kardecagent.llm.ollama.OllamaClient.list_models",
        lambda self: [
            {"name": "qwen-coder:3b", "size": 2_000_000_000},
            {"name": "qwen-coder:14b", "size": 9_000_000_000},
        ],
    )

    client = _build_llm(Settings(
        llm_model="qwen-coder:14b",
        llm_routing_enabled=True,
        llm_fast_model="",
    ))

    assert isinstance(client, EscalatingLLMClient)
    assert isinstance(client.clients[0], AdaptiveLLMClient)
    assert client.clients[0].primary.model == "qwen-coder:14b"
    assert client.clients[0].fast.model == "qwen-coder:3b"


def test_build_llm_keeps_configured_model_when_ollama_has_no_installed_models(monkeypatch):
    from kardecagent.llm.router import EscalatingLLMClient

    monkeypatch.setattr(
        "kardecagent.llm.ollama.OllamaClient.list_models",
        lambda self: [],
    )

    client = _build_llm(Settings())

    assert isinstance(client, EscalatingLLMClient)
    assert client.model == "qwen3.5:4b"
    assert len(client.clients) == 1


def test_build_llm_starts_when_ollama_inventory_is_unreachable(monkeypatch, caplog):
    from kardecagent.llm.router import EscalatingLLMClient

    def unavailable(self):
        raise RuntimeError("Ollama connection refused")

    monkeypatch.setattr("kardecagent.llm.ollama.OllamaClient.list_models", unavailable)

    client = _build_llm(Settings())

    assert isinstance(client, EscalatingLLMClient)
    assert client.model == "qwen3.5:4b"
    assert "starting with configured model" in caplog.text



def test_unenabled_fast_model_remains_available_for_escalation(monkeypatch):
    from kardecagent.llm.router import EscalatingLLMClient

    monkeypatch.setattr(
        "kardecagent.llm.ollama.OllamaClient.list_models",
        lambda self: [
            {"name": "qwen-coder:3b", "size": 2_000_000_000},
            {"name": "qwen-coder:14b", "size": 9_000_000_000},
        ],
    )

    client = _build_llm(Settings(
        llm_model="qwen-coder:3b",
        llm_fast_model="qwen-coder:14b",
        llm_routing_enabled=False,
    ))

    assert isinstance(client, EscalatingLLMClient)
    assert [item.model for item in client.clients[1:]] == ["qwen-coder:14b"]


def test_context_profile_uses_explicit_ollama_metadata(monkeypatch):
    client = OllamaClient()
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "3.09B"},
            "model_info": {"qwen.context_length": 32768},
            "template": "{{ .Prompt }}",
        },
    )

    profile = client.get_context_profile()

    assert profile == {
        "context_window": 32768,
        "context_window_source": "ollama_model_info",
        "parameter_billions": 3.09,
        "metadata_available": True,
        "ollama_template_status": "available",
    }


def test_context_profile_does_not_guess_from_model_name(monkeypatch):
    client = OllamaClient(model="some-model:3b")
    monkeypatch.setattr(client, "show_model", lambda model=None: {"details": {}, "model_info": {}})

    profile = client.get_context_profile()

    assert profile["parameter_billions"] is None
    assert profile["context_window"] is None
    assert profile["context_window_source"] == "unknown"
    assert profile["ollama_template_status"] == "missing"


def test_context_profile_metadata_failure_uses_unknown_model_budget(monkeypatch):
    client = OllamaClient()
    monkeypatch.setattr(client, "show_model", lambda model=None: (_ for _ in ()).throw(RuntimeError("offline")))

    profile = client.get_context_profile()

    assert profile["metadata_available"] is False
    assert profile["parameter_billions"] is None
    assert profile["context_window"] is None
    assert profile["ollama_template_status"] == "unknown"


def test_prepare_context_measures_and_trims_only_marked_ephemeral_messages(monkeypatch):
    from kardecagent.llm.context_budget import ContextBudgetManager
    client = OllamaClient(context_budget_manager=ContextBudgetManager(small_model_working_limit=4096))
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "3B"},
            "model_info": {"qwen.context_length": 8192},
        },
    )
    messages = [
        {"role": "system", "content": "Preserve this policy."},
        {"role": "user", "content": "Current request."},
        {"role": "assistant", "content": "old optional history " * 100, "kardecagent_ephemeral": True},
        {"role": "tool", "content": "tool evidence " * 400, "kardecagent_ephemeral": True},
    ]

    prepared, info = client.prepare_context(messages)

    assert prepared[0] == messages[0]
    assert prepared[1] == messages[1]
    assert all("kardecagent_ephemeral" not in item for item in prepared)
    assert info["count_kind"] == "estimated"
    assert info["removed_ephemeral_message_indexes"] == [2]
    assert info["initial_overflow_tokens"] > 0
    assert info["overflow_tokens"] == info["remaining_overflow_tokens"] == 0


def test_chat_attaches_context_budget_telemetry_without_sending_internal_flags(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"role": "assistant", "content": "ok"}}

    from kardecagent.llm.context_budget import ContextBudgetManager
    client = OllamaClient(context_budget_manager=ContextBudgetManager(small_model_working_limit=4096))
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "3B"},
            "model_info": {"qwen.context_length": 8192},
        },
    )

    def fake_post(url, **kwargs):
        calls["payload"] = kwargs["json"]
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    response = client.chat(
        [
            {"role": "user", "content": "hello", "kardecagent_ephemeral": True},
        ]
    )

    assert response.content == "ok"
    assert "kardecagent_ephemeral" not in calls["payload"]["messages"][0]
    assert response.raw["_kardecagent_context_budget"]["count_kind"] == "estimated"
    assert calls["payload"]["options"]["num_predict"] == 1024
    assert calls["payload"]["options"]["num_ctx"] == 4096


def test_chat_does_not_override_runtime_context_without_authoritative_metadata(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"role": "assistant", "content": "ok"}}

    client = OllamaClient()
    monkeypatch.setattr(client, "show_model", lambda model=None: {"details": {}, "model_info": {}})

    def fake_post(url, **kwargs):
        calls["payload"] = kwargs["json"]
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    client.chat([{"role": "user", "content": "hello"}])

    assert "num_ctx" not in calls["payload"]["options"]


def test_ollama_prepare_context_applies_source_budgets_and_reports_trimming(monkeypatch):
    import json

    from kardecagent.llm.context_budget import ContextBudgetManager

    files = ["src/core.py", "src/agent.py", "tests/test_agent.py"]
    history = [
        {"role": "user", "content": "older context " * 20},
        {"role": "assistant", "content": "older answer " * 20},
        {"role": "user", "content": "latest instruction"},
    ]
    manager = ContextBudgetManager(source_budgets={
        "project_files": ContextBudgetManager.estimate_tokens(
            json.dumps(files[:1], separators=(",", ":"))
        ),
        "conversation_history": ContextBudgetManager.estimate_tokens(
            json.dumps(history[-1:], separators=(",", ":"))
        ),
    })
    client = OllamaClient(context_budget_manager=manager)
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "3B"},
            "model_info": {"qwen.context_length": 8192},
        },
    )
    messages = [
        {"role": "system", "content": "Preserve policy."},
        {"role": "user", "content": json.dumps({
            "task": "Improve the project",
            "project_files": files,
            "conversation_history": history,
        })},
    ]

    prepared, info = client.prepare_context(messages)
    payload = json.loads(prepared[1]["content"])
    reports = info["source_budget_reports"][0]["sources"]

    assert payload["project_files"] == files[:1]
    assert payload["conversation_history"] == history[-1:]
    assert reports["project_files"]["removed_items"] == 2
    assert reports["conversation_history"]["removed_items"] == 2
    assert reports["conversation_history"]["policy"] == "oldest_first"
    assert reports["project_files"]["input_limit_share"] == 0.15
    assert reports["conversation_history"]["input_limit_share"] == 0.25


def test_ollama_reports_execution_history_compaction_and_strips_internal_flags(monkeypatch):
    from kardecagent.llm.context_budget import ContextBudgetManager

    manager = ContextBudgetManager()
    client = OllamaClient(context_budget_manager=manager)
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "3B"},
            "model_info": {"qwen.context_length": 512},
        },
    )
    messages = [
        {"role": "system", "content": "Policy."},
        {"role": "user", "content": "Original task."},
        {
            "role": "assistant",
            "content": "Optional older explanation " * 200,
            "kardecagent_ephemeral": True,
            "kardecagent_context_source": "execution_history",
        },
        {
            "role": "assistant",
            "content": "Canonical evidence summary.",
            "kardecagent_ephemeral": True,
            "kardecagent_canonical": True,
            "kardecagent_context_source": "execution_evidence",
        },
        {"role": "user", "content": "Latest user instruction."},
    ]

    prepared, info = client.prepare_context(messages)

    assert info["removed_ephemeral_sources"] == [
        {"message_index": 2, "source": "execution_history"}
    ]
    assert any(item["content"] == "Canonical evidence summary." for item in prepared)
    assert all(
        not {"kardecagent_ephemeral", "kardecagent_context_source", "kardecagent_canonical"}.intersection(item)
        for item in prepared
    )



def test_ollama_client_requests_json_mode_for_structured_plan(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"role": "assistant", "content": '{"summary":"x"}'}}

    def fake_post(url, **kwargs):
        calls["payload"] = kwargs["json"]
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    client = OllamaClient()
    response = client.chat([
        {"role": "system", "content": "KARDECAGENT_TOOL_JSON Return only a JSON object."},
        {"role": "user", "content": "Create a plan."},
    ])

    assert response.content == '{"summary":"x"}'
    assert calls["payload"]["format"] == "json"



def test_ollama_json_mode_retries_once_without_format_after_empty_response(monkeypatch):
    payloads = []

    class FakeResponse:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"role": "assistant", "content": self.content}}

    def fake_post(url, **kwargs):
        payloads.append(kwargs["json"])
        return FakeResponse("" if len(payloads) == 1 else '{"summary":"ok"}')

    client = OllamaClient()
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    response = client.chat([
        {"role": "system", "content": "KARDECAGENT_TOOL_JSON Return JSON."},
        {"role": "user", "content": "Create a plan."},
    ])

    assert response.content == '{"summary":"ok"}'
    assert payloads[0]["format"] == "json"
    assert "format" not in payloads[1]


def test_ollama_chat_with_tools_falls_back_to_json_protocol_on_empty_native_result(monkeypatch):
    payloads = []

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self.data

    def fake_post(url, **kwargs):
        payloads.append(kwargs["json"])
        if "tools" in kwargs["json"]:
            return FakeResponse({"message": {"role": "assistant", "content": ""}})
        return FakeResponse({"message": {
            "role": "assistant",
            "content": '{"tool":"list_files","arguments":{"limit":10},"plan_step":1}',
        }})

    client = OllamaClient()
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    response = client.chat_with_tools(
        [{"role": "system", "content": "KARDECAGENT_TOOL_JSON Return a JSON tool action."}],
        [{"type": "function", "function": {"name": "list_files", "parameters": {"type": "object"}}}],
    )

    assert response.content.startswith('{"tool":"list_files"')
    assert "tools" in payloads[0]
    assert "tools" not in payloads[1]


def test_ollama_chat_reports_empty_model_response_with_model_and_done_reason(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"done_reason": "length", "message": {"role": "assistant", "content": ""}}

    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", lambda *args, **kwargs: FakeResponse())

    import pytest
    with pytest.raises(RuntimeError, match="lfm3:latest.*done_reason=length"):
        client.chat([{"role": "user", "content": "Hello"}])


def test_ollama_chat_retries_empty_length_response_once_with_bounded_headroom(monkeypatch):
    calls = []

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self.data

    responses = [
        FakeResponse({
            "done_reason": "length",
            "message": {"role": "assistant", "content": ""},
        }),
        FakeResponse({
            "done_reason": "stop",
            "message": {"role": "assistant", "content": "Olá!"},
        }),
    ]

    def fake_post(url, **kwargs):
        calls.append(kwargs["json"])
        return responses.pop(0)

    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512,
        "context_window": None,
        "working_limit": 4096,
        "prompt_tokens": 1000,
        "safety_margin": 409,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    messages = [{"role": "user", "content": "oi"}]
    response = client.chat(messages)

    assert response.content == "Olá!"
    assert len(calls) == 2
    assert calls[0]["model"] == calls[1]["model"] == "lfm3:latest"
    assert calls[0]["messages"] == calls[1]["messages"] == messages
    assert calls[0]["options"]["num_predict"] == 512
    assert calls[1]["options"]["num_predict"] == 1638
    assert response.raw["_kardecagent_length_retry"]["attempts"] == 1
    assert response.raw["_kardecagent_length_retry"]["same_prepared_context"] is True


def test_ollama_chat_does_not_retry_empty_non_length_response(monkeypatch):
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "done_reason": "stop",
                "message": {"role": "assistant", "content": ""},
            }

    def fake_post(url, **kwargs):
        calls.append(kwargs["json"])
        return FakeResponse()

    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512,
        "context_window": None,
        "working_limit": 4096,
        "prompt_tokens": 1000,
        "safety_margin": 409,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)

    import pytest
    with pytest.raises(RuntimeError, match="done_reason=stop"):
        client.chat([{"role": "user", "content": "oi"}])
    assert len(calls) == 1


def test_ollama_chat_with_tools_rejects_malformed_native_arguments(monkeypatch):
    import pytest

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"tool_calls": [{
                "function": {"name": "read_file", "arguments": "{not-json"},
            }]}}

    client = OllamaClient()
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", lambda *args, **kwargs: FakeResponse())

    with pytest.raises(RuntimeError, match="arguments are not valid JSON"):
        client.chat_with_tools([{"role": "user", "content": "inspect"}], [])


def test_ollama_chat_with_tools_rejects_multiple_native_actions(monkeypatch):
    import pytest

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"tool_calls": [
                {"function": {"name": "read_file", "arguments": {"path": "a.py"}}},
                {"function": {"name": "write_file", "arguments": {"path": "b.py", "content": "x"}}},
            ]}}

    client = OllamaClient()
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "context_window": None, "working_limit": 512,
    }))
    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", lambda *args, **kwargs: FakeResponse())

    with pytest.raises(RuntimeError, match="exactly one action"):
        client.chat_with_tools([{"role": "user", "content": "inspect"}], [])


def test_chat_adapts_output_reserve_to_measured_prompt_headroom(monkeypatch):
    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"role": "assistant", "content": "oi"}}

    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 1024,
        "effective_output_reserve": 384,
        "prompt_tokens": 3000,
        "working_limit": 4096,
        "context_window": None,
    }))

    def fake_post(url, **kwargs):
        calls["payload"] = kwargs["json"]
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    response = client.chat([{"role": "user", "content": "oi"}])

    assert response.content == "oi"
    assert calls["payload"]["options"]["num_predict"] == 384


def test_chat_fails_before_request_when_safe_output_headroom_is_too_small(monkeypatch):
    client = OllamaClient(model="lfm3:latest")
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 1024,
        "effective_output_reserve": 12,
        "prompt_tokens": 4000,
        "input_limit": 2663,
        "remaining_overflow_tokens": 1337,
        "optional_context_compaction": {"passes": 4},
        "working_limit": 4096,
    }))
    monkeypatch.setattr(
        "kardecagent.llm.ollama.httpx.post",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not call Ollama")),
    )

    import pytest
    with pytest.raises(RuntimeError, match="insufficient safe output-token headroom") as error:
        client.chat([{"role": "user", "content": "oi"}])
    assert "input_limit=2663" in str(error.value)
    assert "remaining_overflow=1337" in str(error.value)
    assert "compaction_passes=4" in str(error.value)


def test_ollama_client_exposes_evidence_backed_model_capability_profile(monkeypatch):
    client = OllamaClient(model="local-tag-without-name-inference")
    calls = []
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: calls.append(model) or {
            "details": {
                "family": "deepseek",
                "parameter_size": "7B",
                "quantization_level": "Q4_K_M",
            },
            "model_info": {"deepseek.context_length": 65536},
            "capabilities": ["tools", "completion"],
        },
    )

    profile = client.get_model_capability_profile()
    compatible = client.get_model_capabilities()

    assert profile.model == "local-tag-without-name-inference"
    assert profile.family == "deepseek"
    assert profile.parameter_billions == 7
    assert profile.context_window == 65536
    assert profile.tool_calling is True
    assert profile.vision is False
    assert compatible["tool_calling"] is True
    assert compatible["family"] == "deepseek"
    assert calls == [None]


def test_ollama_capability_profile_failure_is_unknown_and_cached(monkeypatch):
    client = OllamaClient(model="some-model:latest")
    calls = []
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: calls.append(model) or (_ for _ in ()).throw(RuntimeError("offline")),
    )

    profile = client.get_model_capability_profile()
    again = client.get_model_capability_profile()

    assert profile == again
    assert profile.metadata_available is False
    assert profile.tool_calling is None
    assert calls == [None]


def test_ollama_capability_profile_can_be_refreshed(monkeypatch):
    client = OllamaClient()
    calls = []
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: calls.append(model) or {
            "capabilities": ["tools"] if len(calls) == 1 else ["vision"],
        },
    )

    first = client.get_model_capability_profile()
    second = client.get_model_capability_profile(refresh=True)

    assert first.tool_calling is True
    assert second.tool_calling is False
    assert second.vision is True
    assert len(calls) == 2


def test_context_and_capability_views_share_one_authoritative_metadata_profile(monkeypatch):
    client = OllamaClient(model="qwen3.5:4b")
    calls = []
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: calls.append(model) or {
            "details": {
                "family": "qwen",
                "parameter_size": "4B",
                "quantization_level": "Q4_K_M",
            },
            "model_info": {"qwen.context_length": 32768},
            "capabilities": ["tools", "completion"],
        },
    )

    context = client.get_context_profile()
    capabilities = client.get_model_capability_profile()

    assert context["context_window"] == capabilities.context_window == 32768
    assert context["parameter_billions"] == capabilities.parameter_billions == 4
    assert context["context_window_source"] == "ollama_model_info"
    assert calls == [None]


def test_context_profile_refresh_invalidates_the_shared_capability_profile(monkeypatch):
    client = OllamaClient()
    calls = []
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: calls.append(model) or {
            "details": {"parameter_size": "3B" if len(calls) == 1 else "14B"},
            "model_info": {"model.context_length": 8192 if len(calls) == 1 else 65536},
        },
    )

    first = client.get_context_profile()
    second = client.get_context_profile(refresh=True)

    assert first["parameter_billions"] == 3
    assert second["parameter_billions"] == 14
    assert second["context_window"] == 65536
    assert calls == [None, None]


def test_ollama_context_compiler_uses_explicit_task_metadata_and_strips_it(monkeypatch):
    client = OllamaClient()
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "14B"},
            "model_info": {"qwen.context_length": 32768},
        },
    )
    messages = [
        {
            "role": "system",
            "content": "Use the approved coding workflow.",
            "kardecagent_task_type": "coding",
        },
        {"role": "user", "content": "Implement the requested change."},
    ]

    prepared, info = client.prepare_context(messages)

    assert info["task_type"] == "coding"
    assert info["task_type_source"] == "message_metadata"
    assert info["context_compiler"]["task_type"] == "coding"
    assert info["context_compiler"]["source_shares"]["project_files"] == 0.32
    assert all("kardecagent_task_type" not in item for item in prepared)


def test_ollama_context_compiler_defaults_without_guessing_from_prompt(monkeypatch):
    client = OllamaClient()
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "14B"},
            "model_info": {"qwen.context_length": 32768},
        },
    )
    messages = [
        {"role": "system", "content": "You are a planner. Plan this code."},
        {"role": "user", "content": "Please debug and implement the application."},
    ]

    _prepared, info = client.prepare_context(messages)

    assert info["task_type"] == "conversation"
    assert info["task_type_source"] == "conservative_default"


def test_ollama_client_get_model_digest_matches_exact_selected_model(monkeypatch):
    client = OllamaClient(model="qwen3.5:4b")
    monkeypatch.setattr(
        client,
        "list_models",
        lambda: [
            {"name": "qwen3.5:8b", "digest": "sha256:wrong"},
            {"name": "qwen3.5:4b", "digest": "sha256:expected"},
        ],
    )

    assert client.get_model_digest() == "sha256:expected"


def test_ollama_client_get_model_digest_returns_unknown_when_missing(monkeypatch):
    client = OllamaClient(model="qwen3.5:4b")
    monkeypatch.setattr(
        client,
        "list_models",
        lambda: [{"name": "qwen3.5:8b", "digest": "sha256:other"}],
    )

    assert client.get_model_digest() is None


def test_prepare_context_compacts_nested_execution_payload_and_reports_token_savings(monkeypatch):
    import json

    client = OllamaClient()
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "3B"},
            "model_info": {"qwen.context_length": 8192},
        },
    )
    payload = {
        "task": "Append one line to loucura.py",
        "approved_plan": {"steps": ["Inspect", "Append"], "completion_criteria": ["Read back"]},
        "scope": ["loucura.py"],
        "active_step": {"number": 2, "description": "Append requested line"},
        "parent_context": {
            "conversation_history": [{"content": "old " * 100} for _ in range(12)] + [{"content": "latest intent"}],
            "available_skills": [{"id": f"skill-{index}", "description": "optional " * 50} for index in range(10)],
            "project_files": [f"src/module_{index}.py" for index in range(30)],
            "project_symbols": {f"symbol_{index}": {"signature": "def x(): pass"} for index in range(30)},
            "active_editor": {"path": "loucura.py", "selection": "x" * 5000},
            "project_memory": {"requirements": ["Preserve public API"]},
        },
    }
    messages = [
        {"role": "system", "content": "Preserve the system policy."},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

    prepared, info = client.prepare_context(messages)

    compacted = json.loads(prepared[1]["content"])
    report = info["optional_context_compaction"]
    assert report["compacted"] is True
    assert report["after_tokens"] < report["before_tokens"]
    assert compacted["task"] == payload["task"]
    assert compacted["approved_plan"] == payload["approved_plan"]
    assert compacted["scope"] == payload["scope"]
    assert compacted["active_step"] == payload["active_step"]
    assert compacted["parent_context"]["conversation_history"] == [{"content": "latest intent"}]
    assert len(compacted["parent_context"]["project_files"]) == 1
    assert len(compacted["parent_context"]["project_symbols"]) == 12
    assert len(compacted["parent_context"]["active_editor"]["selection"]) < 1300



def test_prepare_context_reports_ollama_template_metadata_status(monkeypatch):
    client = OllamaClient()
    monkeypatch.setattr(
        client,
        "show_model",
        lambda model=None: {
            "details": {"parameter_size": "4B"},
            "model_info": {"qwen.context_length": 8192},
        },
    )

    _prepared, budget = client.prepare_context([
        {"role": "user", "content": "Return one valid JSON object."}
    ])

    assert budget["ollama_template_status"] == "missing"



def test_ollama_request_timeout_is_a_shared_wall_clock_deadline():
    import pytest
    import time

    client = OllamaClient(model="lfm3:latest", timeout=180)
    deadline = time.monotonic() + 12

    remaining = client._request_timeout(deadline)
    assert 0 < remaining <= 12

    with pytest.raises(TimeoutError, match="total request deadline"):
        client._request_timeout(time.monotonic() - 1)


def test_ollama_tool_protocol_fallback_shares_one_deadline(monkeypatch):
    import json

    calls = []
    clock = {"now": 100.0}

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self.data

    client = OllamaClient(model="lfm3:latest", timeout=45)
    monkeypatch.setattr(
        "kardecagent.llm.ollama.time.monotonic",
        lambda: clock["now"],
    )
    monkeypatch.setattr(client, "prepare_context", lambda messages, **_: (messages, {
        "output_reserve": 512, "effective_output_reserve": 512,
        "context_window": None, "working_limit": 4096,
        "prompt_tokens": 1000, "safety_margin": 100,
    }))

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        if "tools" in kwargs["json"]:
            clock["now"] = 130.0
            return FakeResponse({"message": {
                "role": "assistant", "content": "I will inspect the file first."
            }})
        return FakeResponse({"message": {
            "role": "assistant",
            "content": json.dumps({
                "tool": "read_file", "arguments": {"path": "loucura.py"},
                "plan_step": 1,
            }),
        }})

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.post", fake_post)
    response = client.chat_with_tools(
        [{"role": "user", "content": "Inspect loucura.py"}],
        [{"type": "function", "function": {"name": "read_file"}}],
    )

    assert json.loads(response.content)["tool"] == "read_file"
    assert [call["timeout"] for call in calls] == [45.0, 15.0]
    assert response.raw["_kardecagent_request_deadline"]["configured_seconds"] == 45
