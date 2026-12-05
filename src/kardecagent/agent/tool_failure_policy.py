from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ToolFailureAssessment:
    category: str
    retryable: bool
    strategy: str
    guidance: str
    requires_user_approval: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


_RULES = (
    (
        "permission",
        ("permission denied", "access denied", "forbidden", "unauthorized",
         "scope violation", "outside the approved", "not authorized"),
        False,
        "request_approval_or_stop",
        "Do not retry or broaden scope. Explain the denied operation and request explicit approval for any scope or permission change.",
        True,
    ),
    (
        "context_limit",
        ("context length", "context window", "maximum context", "too many tokens",
         "token limit", "prompt is too long"),
        True,
        "reduce_context",
        "Keep the approved objective and active step, then reduce or summarize optional context before retrying once.",
        False,
    ),
    (
        "transient",
        ("timed out", "timeout", "temporarily unavailable", "connection reset",
         "connection refused", "rate limit", "too many requests", "http 429",
         "http 502", "http 503", "server busy"),
        True,
        "bounded_retry",
        "A transient failure may be retried within the existing retry budget; do not repeat indefinitely.",
        False,
    ),
    (
        "missing_resource",
        ("no such file", "file not found", "does not exist", "not found",
         "missing file", "directory not found"),
        False,
        "reinvestigate_target",
        "Verify the path with a bounded directory listing or code search; do not recreate or mutate a guessed target.",
        False,
    ),
    (
        "protocol",
        ("invalid tool", "unknown tool", "invalid arguments", "missing required",
         "schema validation", "malformed", "invalid json", "tool call"),
        False,
        "repair_tool_call",
        "Correct the tool name and arguments to match the declared schema; do not resend the unchanged malformed call.",
        False,
    ),
)


def assess_tool_failure(error: object, *, tool: str | None = None) -> ToolFailureAssessment:
    """Classify a tool failure and recommend a bounded, policy-aware next step.

    The classifier is advisory: it never retries, changes permissions, expands
    scope, or switches models on its own.
    """
    message = str(error or "").strip().lower()
    for category, markers, retryable, strategy, guidance, approval in _RULES:
        if any(marker in message for marker in markers):
            return ToolFailureAssessment(
                category=category,
                retryable=retryable,
                strategy=strategy,
                guidance=guidance,
                requires_user_approval=approval,
            )
    return ToolFailureAssessment(
        category="unknown",
        retryable=False,
        strategy="diagnose_without_repeating",
        guidance=(
            "Inspect the complete diagnostic and relevant workspace state, then choose "
            "a materially different safe action. Do not repeat the same call unchanged."
        ),
    )
