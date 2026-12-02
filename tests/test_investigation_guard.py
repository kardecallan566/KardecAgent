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
