from types import SimpleNamespace

from kardecagent.agent.investigation_guard import find_reusable_investigation_result


def event(event_type, **data):
    return SimpleNamespace(event_type=event_type, data=data)


def test_reuses_result_for_exact_latest_investigation_signature():
    events = [
        event("investigation_action", action_signature="search-a"),
        event("tool_result", tool="search_code", action_signature="search-a", result='{"match":"A"}'),
        event("investigation_action", action_signature="search-b"),
        event("tool_result", tool="search_code", action_signature="search-b", result='{"match":"B"}'),
    ]

    repeated, result = find_reusable_investigation_result(
        events,
        action_signature="search-a",
        mutation_tools={"write_file", "run_command"},
    )

    assert repeated is True
    assert result == '{"match":"A"}'


def test_latest_matching_investigation_resets_guard_after_intervening_mutation():
    events = [
        event("investigation_action", action_signature="search-a"),
        event("tool_result", tool="search_code", action_signature="search-a", result="old"),
        event("tool_result", tool="write_file", action_signature="write-1", result="changed"),
        event("investigation_action", action_signature="search-a"),
        event("tool_result", tool="search_code", action_signature="search-a", result="fresh"),
    ]

    repeated, result = find_reusable_investigation_result(
        events,
        action_signature="search-a",
        mutation_tools={"write_file", "run_command"},
    )

    assert repeated is True
    assert result == "fresh"


def test_successful_mutation_after_latest_investigation_allows_fresh_read():
    events = [
        event("investigation_action", action_signature="search-a"),
        event("tool_result", tool="search_code", action_signature="search-a", result="old"),
        event("tool_result", tool="write_file", action_signature="write-1", result="changed"),
    ]

    repeated, result = find_reusable_investigation_result(
        events,
        action_signature="search-a",
        mutation_tools={"write_file", "run_command"},
    )

    assert repeated is False
    assert result is None


def test_noop_command_does_not_invalidate_cached_investigation():
    events = [
        event("investigation_action", action_signature="search-a"),
        event("tool_result", tool="search_code", action_signature="search-a", result="cached"),
        event("tool_result", tool="run_command", action_signature="command-1", result="no changes", no_op=True),
    ]

    repeated, result = find_reusable_investigation_result(
        events,
        action_signature="search-a",
        mutation_tools={"write_file", "run_command"},
    )

    assert repeated is True
    assert result == "cached"


def test_missing_matching_investigation_is_not_blocked():
    repeated, result = find_reusable_investigation_result(
        [],
        action_signature="search-a",
        mutation_tools={"write_file"},
    )

    assert repeated is False
    assert result is None


def test_code_search_cannot_execute_outside_the_active_approved_step(tmp_path, monkeypatch):
    monkeypatch.setenv("KARDECAGENT_STRICT_STEPS", "1")
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.agent.plan import ExecutionPlan
    from kardecagent.agent.state import TaskState
    from kardecagent.config import Settings
    from kardecagent.llm.client import LLMResponse

    class ScriptedLLM:
        def chat(self, messages):
            return LLMResponse(
                '{"tool":"search_code","arguments":{"query":"target"},"plan_step":2}',
                {},
            )

    loop = AgentLoop(ScriptedLLM(), Settings(max_iterations=1))
    plan = ExecutionPlan("Search", ["Search for target code"], [], [], ["Relevant code identified"])
    state = TaskState("search", str(tmp_path))

    result = loop.execute_approved_plan(tmp_path, "search for target", plan, state)

    assert any(event.event_type == "plan_scope_violation" for event in result.events)
    assert not any(
        event.event_type == "tool_result" and event.data.get("tool") == "search_code"
        for event in result.events
    )


def test_incomplete_journal_entry_without_result_is_not_replayed():
    events = [
        event("investigation_action", action_signature="search-a"),
    ]

    repeated, result = find_reusable_investigation_result(
        events,
        action_signature="search-a",
        mutation_tools={"write_file"},
    )

    assert repeated is False
    assert result is None


def test_legacy_persisted_investigation_key_remains_replay_protected():
    import hashlib
    import json

    payload = {"tool": "search_code", "arguments": {"query": "target"}}
    legacy_key = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    signature = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    events = [
        event("investigation_action", key=legacy_key),
        event("tool_result", tool="search_code", action_signature=signature, result="legacy cached result"),
    ]

    repeated, result = find_reusable_investigation_result(
        events,
        action_signature=signature,
        mutation_tools={"write_file"},
    )

    assert repeated is True
    assert result == "legacy cached result"
