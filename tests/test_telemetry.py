from pathlib import Path

from kardecagent.agent.telemetry import extract_model_usage, process_metrics


def test_extract_openai_compatible_token_usage():
    assert extract_model_usage({
        "model": "fixture-model",
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 35,
            "total_tokens": 155,
        },
    }) == {
        "input_tokens": 120,
        "output_tokens": 35,
        "total_tokens": 155,
        "provider_duration_seconds": None,
    }


def test_extract_ollama_token_usage_and_provider_duration():
    assert extract_model_usage({
        "prompt_eval_count": 90,
        "eval_count": 25,
        "total_duration": 2_500_000_000,
    }) == {
        "input_tokens": 90,
        "output_tokens": 25,
        "total_tokens": 115,
        "provider_duration_seconds": 2.5,
    }


def test_unknown_token_usage_is_not_estimated():
    assert extract_model_usage({"model": "provider-without-usage"}) == {
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "provider_duration_seconds": None,
    }


def test_process_metrics_labels_memory_and_reports_cpu(monkeypatch):
    import kardecagent.agent.telemetry as telemetry

    monkeypatch.setattr(telemetry.time, "process_time", lambda: 12.5)
    monkeypatch.setattr(telemetry, "process_memory_snapshot", lambda: (4096, "peak_rss"))

    assert process_metrics(10.0) == {
        "process_cpu_seconds": 2.5,
        "process_memory_bytes": 4096,
        "process_memory_kind": "peak_rss",
    }


def test_executor_records_model_usage_and_tool_duration(tmp_path: Path):
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.agent.plan import ExecutionPlan
    from kardecagent.agent.state import TaskState, TaskStatus
    from kardecagent.config import Settings
    from kardecagent.llm.client import LLMResponse

    (tmp_path / "sample.txt").write_text("telemetry read-back", encoding="utf-8")

    class UsageLLM:
        model = "usage-fixture"

        def __init__(self):
            self.responses = iter([
                '{"tool":"read_file","arguments":{"path":"sample.txt"},"plan_step":1}',
                '{"tool":"complete_step","arguments":{"step":1,"evidence":"sample.txt was read"},"plan_step":1}',
                '{"tool":"finish","arguments":{"reason":"Done","criteria_evidence":["done"]}}',
            ])

        def chat(self, messages):
            return LLMResponse(
                next(self.responses),
                {
                    "model": self.model,
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 20,
                        "total_tokens": 120,
                    },
                },
            )

    loop = AgentLoop(UsageLLM(), Settings(max_iterations=3))
    plan = ExecutionPlan("Telemetry", ["Inspect sample"], [], [], ["done"])
    state = TaskState("telemetry", str(tmp_path))

    result = loop.execute_approved_plan(
        tmp_path,
        "inspect sample",
        plan,
        state,
        context={"subtask": {"id": "telemetry-fixture"}},
    )

    assert result.status is TaskStatus.COMPLETED
    model_events = [event for event in result.events if event.event_type == "model_response_received"]
    assert len(model_events) == 3
    assert all(event.data["input_tokens"] == 100 for event in model_events)
    assert all(event.data["output_tokens"] == 20 for event in model_events)
    assert all(event.data["total_tokens"] == 120 for event in model_events)
    assert all(event.data["model"] == "usage-fixture" for event in model_events)
    assert all("process_cpu_seconds" in event.data for event in model_events)

    tool_event = next(
        event for event in result.events
        if event.event_type == "tool_result" and event.data.get("tool") == "read_file"
    )
    assert tool_event.data["duration_seconds"] >= 0
    assert tool_event.data["output_bytes"] == len("telemetry read-back".encode("utf-8"))
    assert tool_event.data["process_cpu_seconds"] >= 0
