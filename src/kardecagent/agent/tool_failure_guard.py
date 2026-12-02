from __future__ import annotations

from collections.abc import Iterable


def count_unrecovered_tool_failures(
    events: Iterable,
    *,
    action_signature: str,
) -> int:
    """Count consecutive failures for one exact action since its last success.

    A successful execution of the same action resets its retry history. Results
    from unrelated tools do not erase evidence that this exact action is failing.
    """
    failures = 0
    for event in events:
        if event.event_type == "tool_result":
            if event.data.get("action_signature") == action_signature:
                failures = 0
        elif event.event_type == "tool_error":
            if event.data.get("action_signature") == action_signature:
                failures += 1
    return failures
