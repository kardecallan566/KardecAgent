from pathlib import Path

import pytest

from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.role_context import (
    build_role_handoff,
    build_shared_task_context,
)
from kardecagent.agent.state import TaskState


def _fixture(tmp_path: Path):
    state = TaskState("replace one file", str(tmp_path))
    state.record("plan_step_completed", "Read the target file.", step=1)
    state.record("tool_result", "Read completed.", tool="read_file")
    plan = ExecutionPlan(
        "Replace file contents",
        ["Inspect target", "Write replacement", "Verify syntax"],
        ["Read back exact content", "Run syntax check"],
        [],
        ["Target contains requested implementation"],
    )
    return state, plan


def test_shared_context_is_immutable_bounded_and_provenance_preserving(tmp_path):
    state, plan = _fixture(tmp_path)
    context = build_shared_task_context(
        state.task, tmp_path, plan, state,
        recipient_role="reviewer", approved_scope=("src", "tests"), max_evidence=1,
    )

    payload = context.as_dict()
    assert payload["recipient_role"] == "reviewer"
    assert payload["approved_plan"]["steps"] == plan.steps
    assert payload["approved_scope"] == ["src", "tests"]
    assert len(payload["evidence"]) == 1
    assert payload["evidence"][0]["event_type"] == "tool_result"
    assert len(context.context_id) == 64


def test_context_identity_changes_when_approved_scope_changes(tmp_path):
    state, plan = _fixture(tmp_path)
    first = build_shared_task_context(
        state.task, tmp_path, plan, state,
        recipient_role="reviewer", approved_scope=("src",),
    )
    second = build_shared_task_context(
        state.task, tmp_path, plan, state,
        recipient_role="reviewer", approved_scope=("src", "tests"),
    )
    assert first.context_id != second.context_id


def test_role_handoff_binds_output_to_context_and_source_evidence(tmp_path):
    state, plan = _fixture(tmp_path)
    context = build_shared_task_context(
        state.task, tmp_path, plan, state,
        recipient_role="reviewer", approved_scope=None,
    )
    handoff = build_role_handoff(
        context, from_role="reviewer", outcome="pass",
        output={"status": "pass", "findings": []},
    ).as_dict()

    assert handoff["context_id"] == context.context_id
    assert handoff["from_role"] == "reviewer"
    assert handoff["to_role"] == "reviewer"
    assert handoff["evidence_sequences"] == [1, 2]
    assert len(handoff["output_sha256"]) == 64


def test_shared_context_rejects_unknown_role(tmp_path):
    state, plan = _fixture(tmp_path)
    with pytest.raises(ValueError, match="unknown specialist role"):
        build_shared_task_context(
            state.task, tmp_path, plan, state,
            recipient_role="external_agent", approved_scope=None,
        )


def test_role_handoff_rejects_unknown_outcome(tmp_path):
    state, plan = _fixture(tmp_path)
    context = build_shared_task_context(
        state.task, tmp_path, plan, state,
        recipient_role="reviewer", approved_scope=None,
    )
    with pytest.raises(ValueError, match="invalid specialist handoff outcome"):
        build_role_handoff(
            context, from_role="reviewer", outcome="maybe",
            output={"status": "maybe"},
        )
