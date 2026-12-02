from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable


def _event_action_signature(event) -> str | None:
    signature = event.data.get("action_signature")
    if isinstance(signature, str):
        return signature
    # Older persisted tasks stored the canonical action payload as a JSON key.
    legacy_key = event.data.get("key")
    if not isinstance(legacy_key, str):
        return None
    try:
        payload = json.loads(legacy_key)
    except (TypeError, ValueError):
        return None
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_reusable_investigation_result(
    events: Iterable,
    *,
    action_signature: str,
    mutation_tools: set[str] | frozenset[str],
) -> tuple[bool, str | None]:
    """Return the latest matching investigation result unless a real mutation followed it.

    Looking only at the latest matching investigation prevents an old mutation
    from permanently disabling replay protection for later identical reads.
    Results are matched by action signature, not merely by tool name, so a
    different query to the same tool cannot supply stale evidence.
    """
    event_list = list(events)
    previous_index = next(
        (
            index
            for index in range(len(event_list) - 1, -1, -1)
            if event_list[index].event_type == "investigation_action"
            and _event_action_signature(event_list[index]) == action_signature
        ),
        None,
    )
    if previous_index is None:
        return False, None

    following = event_list[previous_index + 1:]
    mutation_since_previous = any(
        event.event_type == "tool_result"
        and event.data.get("tool") in mutation_tools
        and not event.data.get("no_op", False)
        for event in following
    )
    if mutation_since_previous:
        return False, None

    matching_result = next(
        (
            event.data.get("result")
            for event in following
            if event.event_type == "tool_result"
            and event.data.get("action_signature") == action_signature
        ),
        None,
    )
    if matching_result is None:
        # A journal may end between recording the investigation and its result.
        # Without durable evidence there is nothing safe to replay or cache.
        return False, None
    return True, matching_result
