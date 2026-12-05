from __future__ import annotations

from collections.abc import Iterable


_MUTATION_TOOLS = frozenset({
    "write_file",
    "create_directory",
    "append_file",
    "replace_in_file",
    "apply_patch",
    "run_command",
    "git_fetch",
    "git_pull",
    "git_push",
    "git_create_branch",
    "git_checkout",
    "git_commit",
    "git_merge",
    "git_create_pr",
    "git_merge_pr",
})


def count_unrecovered_tool_failures(
    events: Iterable,
    *,
    action_signature: str,
) -> int:
    """Count failures for one exact action since its last success or mutation.

    A successful execution of the same action resets its retry history. A
    successful workspace/Git mutation also resets it because the failed action
    may now be valid against the changed project state. Unrelated reads do not.
    """
    failures = 0
    for event in events:
        if event.event_type == "tool_result":
            tool = event.data.get("tool")
            if (
                event.data.get("action_signature") == action_signature
                or tool in _MUTATION_TOOLS
            ):
                failures = 0
        elif event.event_type == "tool_error":
            if event.data.get("action_signature") == action_signature:
                failures += 1
    return failures
