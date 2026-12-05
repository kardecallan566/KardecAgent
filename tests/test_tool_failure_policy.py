import pytest

from kardecagent.agent.tool_failure_policy import assess_tool_failure


@pytest.mark.parametrize(
    ("error", "category", "strategy", "retryable", "approval"),
    [
        ("Permission denied while writing file", "permission", "request_approval_or_stop", False, True),
        ("subtask scope violation: src/private.py", "permission", "request_approval_or_stop", False, True),
        ("maximum context length exceeded", "context_limit", "reduce_context", True, False),
        ("request timed out", "transient", "bounded_retry", True, False),
        ("HTTP 503 service unavailable", "transient", "bounded_retry", True, False),
        ("File not found: src/missing.py", "missing_resource", "reinvestigate_target", False, False),
        ("invalid arguments: missing required field path", "protocol", "repair_tool_call", False, False),
        ("unexpected backend response", "unknown", "diagnose_without_repeating", False, False),
    ],
)
def test_assesses_tool_failure_and_recovery_strategy(
    error, category, strategy, retryable, approval
):
    assessment = assess_tool_failure(error, tool="write_file")

    assert assessment.category == category
    assert assessment.strategy == strategy
    assert assessment.retryable is retryable
    assert assessment.requires_user_approval is approval
    assert assessment.guidance


def test_permission_failure_never_recommends_retry_or_scope_expansion():
    assessment = assess_tool_failure("outside the approved scope")

    assert assessment.category == "permission"
    assert assessment.retryable is False
    assert assessment.requires_user_approval is True
    assert "Do not retry or broaden scope" in assessment.guidance


def test_unknown_error_is_conservative_and_does_not_retry():
    assessment = assess_tool_failure(RuntimeError("unclassified failure"))

    assert assessment.category == "unknown"
    assert assessment.retryable is False
    assert assessment.strategy == "diagnose_without_repeating"


def test_assessment_is_json_serializable_and_contains_no_exception_object():
    import json

    assessment = assess_tool_failure("connection reset")
    encoded = json.dumps(assessment.as_dict())

    assert '"category": "transient"' in encoded
    assert '"strategy": "bounded_retry"' in encoded
