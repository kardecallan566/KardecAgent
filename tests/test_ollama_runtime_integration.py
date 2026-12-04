"""Opt-in behavioral checks against a real local Ollama server.

Run with:
  KARDECAGENT_OLLAMA_INTEGRATION=1 KARDECAGENT_OLLAMA_SMALL_MODEL=qwen3.5:4b \
    KARDECAGENT_OLLAMA_LARGE_MODEL=qwen3-coder:30b \
    pytest -q tests/test_ollama_runtime_integration.py -s

The larger model is optional. Model switches remain rejected unless
KARDECAGENT_OLLAMA_APPROVE_SWITCH=1 is explicitly set for this test process.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kardecagent.agent.loop import AgentLoop
from kardecagent.config import Settings
from kardecagent.llm.ollama import OllamaClient
from kardecagent.llm.router import EscalatingLLMClient
from kardecagent.agent.tools_schema import parse_tool_call


pytestmark = pytest.mark.skipif(
    os.getenv("KARDECAGENT_OLLAMA_INTEGRATION") != "1",
    reason="set KARDECAGENT_OLLAMA_INTEGRATION=1 to run against a real Ollama server",
)


def _router() -> tuple[EscalatingLLMClient, Settings]:
    base_url = os.getenv("KARDECAGENT_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    small_model = os.getenv("KARDECAGENT_OLLAMA_SMALL_MODEL", "").strip()
    if not small_model:
        pytest.skip("KARDECAGENT_OLLAMA_SMALL_MODEL is required")
    large_model = os.getenv("KARDECAGENT_OLLAMA_LARGE_MODEL", "").strip()
    timeout = float(os.getenv("KARDECAGENT_OLLAMA_TIMEOUT", "180"))
    primary = OllamaClient(base_url=base_url, model=small_model, timeout=timeout)
    alternatives = (
        [OllamaClient(base_url=base_url, model=large_model, timeout=timeout)]
        if large_model and large_model != small_model else []
    )
    router = EscalatingLLMClient(primary, alternatives)
    approve_switch = os.getenv("KARDECAGENT_OLLAMA_APPROVE_SWITCH") == "1"
    router.set_approval_callback(lambda _request: approve_switch)
    settings = Settings(
        llm_provider="ollama",
        llm_model=small_model,
        ollama_base_url=base_url,
        llm_timeout_seconds=timeout,
        max_iterations=8,
    )
    return router, settings


def test_live_ollama_capability_route_and_native_tool_protocol():
    router, _settings = _router()
    tools = [{
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read one UTF-8 file from the current project workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    }]
    messages = [
        {
            "role": "system",
            "content": (
                "KARDECAGENT_TOOL_JSON. You are executing an approved plan. "
                "Call exactly one available tool. Do not claim that it was executed. "
                "Use plan_step 1."
            ),
            "kardecagent_task_type": "coding",
        },
        {
            "role": "user",
            "content": "Call read_file with path loucura.py and plan_step 1.",
        },
    ]

    route = router.plan_task_route(messages, tools=tools, output_reserve=256)
    assert route.candidates, "Ollama model inventory returned no assessable candidates"
    assert any(candidate.model == router.model for candidate in route.candidates)

    profile = router.clients[0].get_context_profile(refresh=True)
    assert profile["ollama_template_status"] in {"available", "missing", "unknown"}

    response = router.chat_with_tools(messages, tools, temperature=0.0)
    action = parse_tool_call(response.content, expected_plan_step=1)
    assert action.tool == "read_file"
    assert action.arguments.get("path") == "loucura.py"


def test_live_agent_deletes_the_requested_numeric_line_range(tmp_path: Path):
    router, settings = _router()
    target = tmp_path / "loucura.py"
    target.write_text(
        'a = 5+5\nprint(a)\nprint("kardec")\nprint("kaka")\n',
        encoding="utf-8",
    )
    events = []
    state = AgentLoop(router, settings).run(
        tmp_path,
        "apague as linhas 3 e 4 do arquivo loucura.py",
        approval_callback=lambda _plan: True,
        model_switch_approval_callback=lambda _request: (
            os.getenv("KARDECAGENT_OLLAMA_APPROVE_SWITCH") == "1"
        ),
        event_callback=events.append,
    )

    assert state.status.value == "completed", [
        (event.event_type, event.message, event.data)
        for event in state.events if event.event_type in {
            "deterministic_microtask_failed", "model_request_failed", "tool_error"
        }
    ]
    assert target.read_text(encoding="utf-8") == "a = 5+5\nprint(a)\n"
    completed = [
        event for event in state.events
        if event.event_type == "deterministic_microtask_completed"
    ]
    assert completed and completed[-1].data.get("readback_verified") is True
    assert completed[-1].data.get("model_inference_used") is False
