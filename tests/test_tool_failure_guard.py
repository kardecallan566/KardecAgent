from types import SimpleNamespace

from kardecagent.agent.tool_failure_guard import count_unrecovered_tool_failures


def event(event_type, **data):
    return SimpleNamespace(event_type=event_type, data=data)


def test_counts_repeated_failures_for_the_exact_action():
    events = [
        event("tool_error", action_signature="read-a", error="timeout"),
        event("tool_error", action_signature="read-b", error="permission"),
        event("tool_error", action_signature="read-a", error="timeout"),
    ]

    assert count_unrecovered_tool_failures(
        events, action_signature="read-a"
    ) == 2


def test_successful_retry_resets_failure_count_for_same_action():
    events = [
        event("tool_error", action_signature="read-a"),
        event("tool_error", action_signature="read-a"),
        event("tool_result", action_signature="read-a", result="ok"),
        event("tool_error", action_signature="read-a"),
    ]

    assert count_unrecovered_tool_failures(
        events, action_signature="read-a"
    ) == 1


def test_unrelated_success_does_not_hide_repeated_failure():
    events = [
        event("tool_error", action_signature="read-a"),
        event("tool_result", action_signature="search-b", result="ok"),
        event("tool_error", action_signature="read-a"),
    ]

    assert count_unrecovered_tool_failures(
        events, action_signature="read-a"
    ) == 2


def test_actions_with_different_arguments_have_independent_retry_budgets():
    events = [
        event("tool_error", action_signature="read-file-a"),
        event("tool_error", action_signature="read-file-a"),
    ]

    assert count_unrecovered_tool_failures(
        events, action_signature="read-file-b"
    ) == 0


def test_successful_workspace_mutation_resets_failure_budget():
    events = [
        event("tool_error", action_signature="read-a"),
        event("tool_error", action_signature="read-a"),
        event("tool_result", tool="write_file", action_signature="write-b", result="created"),
    ]

    assert count_unrecovered_tool_failures(
        events, action_signature="read-a"
    ) == 0


def test_unrelated_read_does_not_reset_failure_budget():
    events = [
        event("tool_error", action_signature="read-a"),
        event("tool_error", action_signature="read-a"),
        event("tool_result", tool="search_code", action_signature="search-b", result="matches"),
    ]

    assert count_unrecovered_tool_failures(
        events, action_signature="read-a"
    ) == 2
