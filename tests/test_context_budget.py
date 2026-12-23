import pytest

from kardecagent.llm.context_budget import ContextBudgetManager


def test_fallback_token_count_is_marked_estimated():
    manager = ContextBudgetManager()
    count, kind = manager.count_text("a" * 30)
    assert count == 12
    assert kind == "estimated"


def test_compatible_tokenizer_is_marked_exact():
    manager = ContextBudgetManager(tokenizer=lambda text: len(text.split()))
    count, kind = manager.count_text("one two three")
    assert count == 3
    assert kind == "exact"


def test_invalid_tokenizer_result_falls_back_to_estimate():
    manager = ContextBudgetManager(tokenizer=lambda _text: True)
    _count, kind = manager.count_text("some content")
    assert kind == "estimated"


def test_small_model_profile_uses_explicit_parameter_metadata():
    manager = ContextBudgetManager()
    small = manager.budget(context_window=32768, parameter_billions=3.09)
    unknown = manager.budget(context_window=32768)
    assert small.working_limit == 16384
    assert small.input_limit < small.working_limit
    assert unknown.working_limit == 16384


def test_context_window_is_a_hard_upper_bound_for_working_limit():
    manager = ContextBudgetManager(default_working_limit=8192, output_reserve=256)
    budget = manager.budget(context_window=2048, parameter_billions=14)
    assert budget.working_limit == 1331
    assert budget.output_reserve == 256
    assert budget.safety_margin > 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"context_window": 0},
        {"context_window": True},
        {"parameter_billions": 0},
        {"parameter_billions": True},
        {"parameter_billions": float("nan")},
        {"output_reserve": -1},
        {"output_reserve": True},
    ],
)
def test_budget_rejects_invalid_metadata(kwargs):
    with pytest.raises(ValueError):
        ContextBudgetManager().budget(**kwargs)


def test_measure_reports_overflow_and_count_kind():
    manager = ContextBudgetManager(output_reserve=128)
    messages = [{"role": "user", "content": "x" * 6000}]
    result = manager.measure(messages, context_window=2048, parameter_billions=3)
    assert result.count_kind == "estimated"
    assert result.prompt_tokens > result.budget.input_limit
    assert result.overflow_tokens > 0


def test_trim_removes_only_explicitly_ephemeral_messages():
    manager = ContextBudgetManager()
    messages = [
        {"role": "system", "content": "Never truncate policy."},
        {"role": "user", "content": "Canonical approved plan and evidence."},
        {"role": "assistant", "content": "old optional turn " * 40, "kardecagent_ephemeral": True},
        {"role": "tool", "content": "Important tool evidence " * 40, "kardecagent_ephemeral": True},
        {"role": "user", "content": "Current user instruction."},
    ]
    trimmed, removed = manager.trim_ephemeral(messages, input_limit=50)
    assert removed == (2,)
    assert trimmed[0] == messages[0]
    assert trimmed[1] == messages[1]
    assert trimmed[2] == messages[3]
    assert trimmed[-1] == messages[-1]


def test_trim_does_not_discard_canonical_context_when_no_ephemeral_messages_exist():
    manager = ContextBudgetManager()
    messages = [
        {"role": "system", "content": "Policy " * 100},
        {"role": "user", "content": "Approved plan " * 100},
    ]
    trimmed, removed = manager.trim_ephemeral(messages, input_limit=10)
    assert trimmed == messages
    assert removed == ()


def test_trim_limit_must_be_non_negative_integer():
    manager = ContextBudgetManager()
    with pytest.raises(ValueError):
        manager.trim_ephemeral([], input_limit=-1)


def test_output_reserve_is_capped_for_tiny_context_windows():
    budget = ContextBudgetManager().budget(
        context_window=512,
        parameter_billions=3,
    )
    assert budget.output_reserve + budget.safety_margin < budget.working_limit
    assert budget.input_limit >= 1


def test_working_limit_never_exceeds_very_small_declared_context():
    budget = ContextBudgetManager().budget(context_window=256, parameter_billions=3)
    assert budget.working_limit <= 256


def test_structured_context_uses_source_budgets_and_preserves_canonical_memory():
    import json

    project_files = ["src/core.py", "src/agent.py", "tests/test_agent.py", "README.md"]
    history = [
        {"role": "user", "content": "old request " * 20},
        {"role": "assistant", "content": "old response " * 20},
        {"role": "user", "content": "latest request"},
    ]
    skills = [
        {"id": "python", "description": "Python implementation guidance"},
        {"id": "testing", "description": "Testing guidance"},
        {"id": "architecture", "description": "Architecture guidance"},
    ]
    memory = {"requirements": [{"text": "Preserve approved behavior " * 5}]}
    brief = {"delivery_requirements": ["Keep existing stack"]}
    project_map = {"total_files": 1200, "truncated": True}
    editor = {"path": "src/main.py", "selection": "def main(): pass"}
    payload = {
        "task": "Improve the local agent",
        "project_files": project_files,
        "conversation_history": history,
        "available_skills": skills,
        "project_memory": memory,
        "project_brief": brief,
        "project_map": project_map,
        "active_editor": editor,
    }

    def tokens(value):
        return ContextBudgetManager.estimate_tokens(
            json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        )

    manager = ContextBudgetManager(source_budgets={
        "project_files": tokens(project_files[:2]),
        "conversation_history": tokens(history[-1:]),
        "available_skills": tokens(skills[:1]),
        "project_memory": 1,
        "project_brief": 1,
        "project_map": 1,
        "active_editor": 1,
    })
    messages, reports = manager.trim_structured_context([
        {"role": "system", "content": "Preserve policy."},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ])

    trimmed = json.loads(messages[1]["content"])
    source_report = reports[0]["sources"]
    assert trimmed["project_files"] == project_files[:2]
    assert trimmed["conversation_history"] == history[-1:]
    assert trimmed["available_skills"] == skills[:1]
    assert trimmed["project_memory"] == memory
    assert trimmed["project_brief"] == brief
    assert trimmed["project_map"] == project_map
    assert trimmed["active_editor"] == editor
    assert trimmed["task"] == payload["task"]
    assert source_report["project_files"]["removed_items"] == 2
    assert source_report["conversation_history"]["policy"] == "oldest_first"
    assert source_report["available_skills"]["removed_items"] == 2
    assert source_report["available_skills"]["policy"] == "catalog_order_prefix"
    assert source_report["project_memory"]["overflow_tokens"] > 0
    assert source_report["project_brief"]["overflow_tokens"] > 0


def test_structured_context_leaves_non_project_json_and_non_json_messages_untouched():
    manager = ContextBudgetManager(source_budgets={"project_files": 1})
    messages = [
        {"role": "user", "content": '{"tool":"read_file","arguments":{"path":"src/main.py"}}'},
        {"role": "assistant", "content": "plain text response"},
    ]
    prepared, reports = manager.trim_structured_context(messages)
    assert prepared == messages
    assert reports == []


def test_structured_context_rejects_invalid_source_budget():
    manager = ContextBudgetManager(source_budgets={"project_files": True})
    with pytest.raises(ValueError, match="source budget"):
        manager.trim_structured_context([
            {"role": "user", "content": '{"project_files":["src/main.py"]}'}
        ])


def test_optional_source_budgets_scale_with_the_active_input_limit():
    import json

    manager = ContextBudgetManager(source_budgets={
        "project_files": 1200,
        "conversation_history": 900,
        "available_skills": 400,
    })
    payload = {
        "project_files": ["src/" + ("a" * 80) + ".py", "src/second.py"],
        "conversation_history": [{"role": "user", "content": "history " * 20}],
        "available_skills": [{"id": "python", "description": "skill " * 20}],
    }
    _messages, reports = manager.trim_structured_context(
        [{"role": "user", "content": json.dumps(payload)}],
        input_limit=100,
    )
    sources = reports[0]["sources"]
    assert sources["project_files"]["budget_tokens"] == 15
    assert sources["project_files"]["input_limit_share"] == 0.15
    assert sources["conversation_history"]["budget_tokens"] == 25
    assert sources["available_skills"]["budget_tokens"] == 10


def test_structured_context_rejects_invalid_global_input_limit():
    manager = ContextBudgetManager()
    with pytest.raises(ValueError, match="input_limit"):
        manager.trim_structured_context([], input_limit=True)


def test_trim_preserves_explicitly_canonical_messages_even_if_marked_ephemeral():
    manager = ContextBudgetManager()
    messages = [
        {"role": "system", "content": "Policy."},
        {"role": "user", "content": "Original task."},
        {
            "role": "assistant",
            "content": "Evidence summary " * 40,
            "kardecagent_ephemeral": True,
            "kardecagent_canonical": True,
        },
        {"role": "assistant", "content": "Optional old explanation " * 40, "kardecagent_ephemeral": True},
        {"role": "user", "content": "Latest request."},
    ]
    trimmed, removed = manager.trim_ephemeral(messages, input_limit=100)
    assert removed == (3,)
    assert trimmed[2] == messages[2]
    assert trimmed[-1] == messages[-1]


def test_budget_manager_uses_normalized_model_capability_profile():
    from types import SimpleNamespace

    manager = ContextBudgetManager()
    profile = SimpleNamespace(context_window=32768, parameter_billions=3.5)
    budget = manager.budget_for_profile(profile)

    assert budget.context_window == 32768
    assert budget.model_parameter_billions == 3.5
    assert budget.working_limit == 16384


def test_profile_measurement_uses_conservative_unknown_metadata():
    from types import SimpleNamespace

    manager = ContextBudgetManager()
    profile = SimpleNamespace(context_window=None, parameter_billions=None)
    measured = manager.measure_for_profile(
        [{"role": "user", "content": "hello"}],
        profile,
    )

    assert measured.budget.working_limit == manager.small_model_working_limit
    assert measured.count_kind == "estimated"
    assert measured.overflow_tokens == 0


def test_budget_for_profile_rejects_invalid_provider_metadata():
    from types import SimpleNamespace

    with pytest.raises(ValueError, match="context_window"):
        ContextBudgetManager().budget_for_profile(
            SimpleNamespace(context_window=True, parameter_billions=None)
        )


def test_fallback_estimator_does_not_treat_every_utf8_byte_as_a_token():
    manager = ContextBudgetManager()
    count, kind = manager.count_text("Você · recebeu uma mensagem sobre o arquivo loucura.py")

    assert kind == "estimated"
    assert count < len("Você · recebeu uma mensagem sobre o arquivo loucura.py".encode("utf-8"))
    assert count > 0


def test_compact_optional_context_reaches_nested_parent_context_and_preserves_approved_contract():
    import json

    manager = ContextBudgetManager()
    payload = {
        "task": "Append printo('kaka') to loucura.py",
        "approved_plan": {"steps": ["Inspect", "Append", "Read back"], "scope": ["loucura.py"]},
        "scope": ["loucura.py"],
        "active_step": {"number": 2, "description": "Append the requested line"},
        "parent_context": {
            "conversation_history": [{"content": "old " * 80}, {"content": "latest user intent"}],
            "available_skills": [{"id": "python"}, {"id": "testing"}, {"id": "git"}],
            "project_files": ["src/a.py", "src/b.py", "tests/test_a.py"],
            "project_symbols": [{"name": "a"}, {"name": "b"}],
            "active_editor": {"path": "loucura.py", "selection": "x" * 4000},
            "project_memory": {"requirements": ["Keep API stable"]},
        },
    }
    messages = [
        {"role": "system", "content": "Never remove safety policy."},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

    compacted, report = manager.compact_optional_context(messages, input_limit=100)

    result = json.loads(compacted[1]["content"])
    assert result["task"] == payload["task"]
    assert result["approved_plan"] == payload["approved_plan"]
    assert result["scope"] == payload["scope"]
    assert result["active_step"] == payload["active_step"]
    assert result["parent_context"]["conversation_history"] == [{"content": "latest user intent"}]
    assert result["parent_context"]["available_skills"] == [{"id": "python"}]
    assert result["parent_context"]["project_files"] == ["src/a.py"]
    assert result["parent_context"]["project_symbols"] == [{"name": "a"}]
    assert len(result["parent_context"]["active_editor"]["selection"]) < 1300
    assert result["parent_context"]["project_memory"] == payload["parent_context"]["project_memory"]
    assert report["compacted"] is True
    assert report["removed"]["conversation_history"] == 1
    assert report["removed"]["available_skills"] == 2


def test_compact_optional_context_does_not_mutate_original_messages():
    import json

    manager = ContextBudgetManager()
    original = [{"role": "user", "content": json.dumps({
        "task": "keep",
        "parent_context": {"project_files": ["a.py", "b.py"]},
    })}]
    snapshot = [dict(item) for item in original]

    manager.compact_optional_context(original, input_limit=1)

    assert original == snapshot


def test_image_base64_payload_is_not_counted_as_text_tokens():
    manager = ContextBudgetManager()
    small = [{"role": "user", "content": [{"type": "text", "text": "Describe this image."}, {"type": "image", "data": "A" * 200_000}]}]
    large = [{"role": "user", "content": [{"type": "text", "text": "Describe this image."}, {"type": "image", "data": "A" * 2_000_000}]}]

    small_count, small_kind = manager.count_messages(small)
    large_count, large_kind = manager.count_messages(large)

    assert small_kind == large_kind == "estimated"
    assert small_count == large_count



def test_compact_optional_context_progressively_truncates_single_large_optional_entries():
    import json

    manager = ContextBudgetManager()
    payload = {
        "task": "Remove lines 3 and 4 from loucura.py",
        "approved_plan": {
            "summary": "Remove exactly the two approved lines",
            "steps": ["Inspect file", "Remove lines 3 and 4", "Read back and verify"],
        },
        "scope": ["loucura.py"],
        "active_step": {"number": 2, "description": "Remove lines 3 and 4"},
        "parent_context": {
            "conversation_history": [{"content": "latest history " * 500}],
            "project_map": {"summary": "project map " * 500},
            "available_skills": [{"id": "python", "description": "skill details " * 500}],
        },
    }
    messages = [
        {"role": "system", "content": "Keep all safety rules."},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

    compacted, report = manager.compact_optional_context(messages, input_limit=500)
    result = json.loads(compacted[1]["content"])

    assert result["task"] == payload["task"]
    assert result["approved_plan"] == payload["approved_plan"]
    assert result["scope"] == payload["scope"]
    assert result["active_step"] == payload["active_step"]
    assert len(result["parent_context"]["conversation_history"][0]["content"]) < 400
    assert len(result["parent_context"]["project_map"]["summary"]) < 400
    assert len(result["parent_context"]["available_skills"][0]["description"]) < 400
    assert report["passes"] >= 2
    assert report["removed"]["content_chars"] > 0
    assert report["removed"]["summary_chars"] > 0
    assert report["fit"] is True


def test_compact_optional_context_does_not_truncate_non_optional_execution_evidence():
    import json

    manager = ContextBudgetManager()
    evidence = "Observed file contents " * 200
    payload = {
        "task": "Inspect file",
        "approved_plan": {"steps": ["Inspect"]},
        "scope": ["loucura.py"],
        "tool_evidence": {"read_file_result": evidence},
        "parent_context": {"project_map": {"summary": "optional " * 300}},
    }
    messages = [{"role": "user", "content": json.dumps(payload)}]

    compacted, _report = manager.compact_optional_context(messages, input_limit=200)
    result = json.loads(compacted[0]["content"])

    assert result["tool_evidence"]["read_file_result"] == evidence
    assert result["approved_plan"] == payload["approved_plan"]



def test_trim_keeps_latest_execution_feedback_and_canonical_task_while_evicting_superseded_feedback():
    manager = ContextBudgetManager()
    messages = [
        {"role": "system", "content": "Safety policy."},
        {"role": "user", "content": "Approved task and plan.", "kardecagent_canonical": True},
        {"role": "assistant", "content": "old tool call " * 20, "kardecagent_ephemeral": True},
        {"role": "user", "content": "old tool result " * 80, "kardecagent_ephemeral": True,
         "kardecagent_context_source": "execution_tool_feedback"},
        {"role": "assistant", "content": "latest tool call " * 20, "kardecagent_ephemeral": True},
        {"role": "user", "content": "latest tool result.", "kardecagent_context_source": "execution_tool_feedback"},
    ]

    trimmed, removed = manager.trim_ephemeral(messages, input_limit=50)

    assert trimmed[0] == messages[0]
    assert trimmed[1] == messages[1]
    assert trimmed[-1] == messages[-1]
    assert messages[3] not in trimmed
    assert removed == (2, 3, 4)
