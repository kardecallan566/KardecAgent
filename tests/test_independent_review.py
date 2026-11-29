import pytest

from pathlib import Path

from kardecagent.agent.independent_review import (
    IndependentReviewError,
    independent_review_instructions,
    parse_independent_review,
)
from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.state import TaskState
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse


def test_independent_review_accepts_clean_pass():
    review = parse_independent_review(
        '{"status":"pass","summary":"All approved criteria are supported.","findings":[]}'
    )
    assert review.passed
    assert review.as_dict()["findings"] == []


def test_independent_review_preserves_structured_finding_provenance():
    review = parse_independent_review(
        '{"status":"findings","summary":"One issue remains.","findings":['
        '{"severity":"high","category":"correctness","message":"Missing error handling",'
        '"evidence":"src/app.py:42 calls parse() without handling ValueError",'
        '"rationale":"The approved requirement includes malformed input handling.",'
        '"recommendation":"Handle ValueError and add a regression test.",'
        '"path":"src/app.py","line":42}]}'
    )
    assert not review.passed
    finding = review.as_dict()["findings"][0]
    assert finding["severity"] == "high"
    assert finding["path"] == "src/app.py"
    assert finding["line"] == 42
    assert finding["evidence"].startswith("src/app.py:42")


@pytest.mark.parametrize(
    "payload",
    [
        '{"status":"pass","summary":"bad","findings":[{"severity":"low"}]}',
        '{"status":"findings","summary":"bad","findings":[]}',
        '{"status":"pass","summary":"bad","findings":null}',
        '{"status":"findings","summary":"bad","findings":[{"severity":"urgent","category":"x","message":"m","evidence":"e","rationale":"r","recommendation":"f"}]}',
        '{"status":"findings","summary":"bad","findings":[{"severity":"high","category":"x","message":"m","evidence":"e","rationale":"r","recommendation":"f","path":"../outside.py"}]}',
        '{"status":"findings","summary":"bad","findings":[{"severity":"high","category":"x","message":"m","evidence":"e","rationale":"r","recommendation":"f","line":true}]}',
    ],
)
def test_independent_review_rejects_invalid_or_unsafe_payloads(payload):
    with pytest.raises(IndependentReviewError):
        parse_independent_review(payload)


def test_review_instructions_require_evidence_and_no_scope_expansion():
    prompt = independent_review_instructions()
    assert "supplied source evidence" in prompt
    assert "expand scope" in prompt
    assert "Never claim a check passed" in prompt


class _ReviewLLM:
    def __init__(self, response: str) -> None:
        self.response = response
        self.model = "qwen3.5:4b"
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        return LLMResponse(self.response, {})


def test_executor_independent_review_uses_approved_plan_and_workspace_evidence(tmp_path: Path):
    llm = _ReviewLLM('{"status":"pass","summary":"Evidence matches the approved plan.","findings":[]}')
    executor = AgentLoop(llm, Settings()).executor
    state = TaskState("implement feature", str(tmp_path))
    state.record(
        "file_change",
        "Changed source file.",
        changes=[{"path": "src/app.py", "change_kind": "modified", "diff": "@@ -1 +1 @@\\n-old\\n+new"}],
    )
    plan = ExecutionPlan("Implement feature", ["Update app"], ["tests"], [], ["behavior works"])

    result = executor._independent_review(
        tmp_path, "Implement feature", plan, state,
        {"checks": [{"kind": "test", "available": True, "passed": True}], "summary": {"passed": 1}},
        ("src", "tests"),
    )

    assert result["status"] == "pass"
    assert result["findings"] == []
    payload = __import__("json").loads(llm.calls[0][1]["content"])
    shared = payload["shared_task_context"]
    assert shared["recipient_role"] == "reviewer"
    assert shared["approved_plan"]["summary"] == plan.summary
    assert result["role_handoff"]["context_id"] == shared["context_id"]
    assert result["role_handoff"]["outcome"] == "pass"
    assert len(result["role_handoff"]["output_sha256"]) == 64


def test_executor_review_marks_out_of_scope_finding_without_expanding_scope(tmp_path: Path):
    response = (
        '{"status":"findings","summary":"A related issue was found.","findings":['
        '{"severity":"medium","category":"correctness","message":"Related file needs a change",'
        '"evidence":"The supplied diff calls this path","rationale":"The behavior depends on it",'
        '"recommendation":"Edit the related file","path":"config/private.py","line":12}]}'
    )
    executor = AgentLoop(_ReviewLLM(response), Settings()).executor
    state = TaskState("scoped change", str(tmp_path))
    state.record("file_change", "Changed source.", changes=[{"path": "src/app.py"}])
    plan = ExecutionPlan("Scoped", ["Edit src/app.py"], ["tests"], [], ["done"])

    result = executor._independent_review(
        tmp_path, "Scoped", plan, state, {"checks": [], "summary": {}}, ("src",)
    )

    finding = result["findings"][0]
    assert finding["category"] == "scope_boundary"
    assert "Do not modify this path" in finding["recommendation"]


def test_executor_review_integrity_failure_blocks_with_structured_finding(tmp_path: Path):
    executor = AgentLoop(_ReviewLLM("not json"), Settings()).executor
    state = TaskState("change", str(tmp_path))
    state.record("file_change", "Changed source.", changes=[{"path": "src/app.py"}])
    plan = ExecutionPlan("Change", ["Edit"], ["tests"], [], ["done"])

    result = executor._independent_review(
        tmp_path, "Change", plan, state, {"checks": [], "summary": {}}, None
    )

    assert result["status"] == "findings"
    assert result["findings"][0]["category"] == "review_integrity"
