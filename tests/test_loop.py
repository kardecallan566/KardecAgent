from pathlib import Path

import pytest

from kardecagent.agent.loop import AgentLoop, _deterministic_code_from_history_replacement_operation, _deterministic_literal_append_operation, _deterministic_literal_remove_operation, _deterministic_python_symbol_remove_operation, _deterministic_python_symbol_replace_operation, _deterministic_python_symbol_insert_operation, _deterministic_calculator_file_replacement_operation, _deterministic_simple_file_plan, _validate_specialist_reassignment
from kardecagent.agent.plan import ExecutionPlan, PlanTracker, parse_plan
from kardecagent.agent.recovery import RecoveryResult
from kardecagent.agent.state import TaskState, TaskStatus
from kardecagent.agent.tools_schema import ToolCall
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse
from kardecagent.tasks import Subtask, SubtaskStatus, TaskBoard


class FakeLLM:
    def __init__(self, responses: list[str]) -> None:
        self.responses = iter(responses)

    def chat(self, messages: list[dict]) -> LLMResponse:
        try:
            return LLMResponse(next(self.responses), {})
        except StopIteration:
            return LLMResponse('{"tool":"run_checks","arguments":{"kind":"test"},"plan_step":1}', {})


def _plan(steps=("Finish validation",)) -> str:
    return '{"summary":"Do task","steps":' + str(list(steps)).replace("'", '"') + ',"validation":["Run checks"],"risks":[],"completion_criteria":["result is correct"]}'


def test_finish_requires_verification(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    (tmp_path / "test_example.py").write_text(
        "def test_example():\n    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )
    llm = FakeLLM([
        _plan(),
        '{"tool":"run_checks","arguments":{"kind":"test"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"The project test command completed successfully."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"implemented","criteria_evidence":["pytest passed"]}}',
    ])
    state = AgentLoop(llm, Settings(max_iterations=4)).run(
        tmp_path, "verify task", approval_callback=lambda plan: True
    )
    assert state.status.value == "completed"
    assert any(event.event_type == "verification" for event in state.events)
    assert any(event.event_type == "plan_step_completed" for event in state.events)


def test_failed_verification_returns_to_model(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    (tmp_path / "test_example.py").write_text(
        "def test_example():\n    assert False\n",
        encoding="utf-8",
    )
    class ExhaustingLLM(FakeLLM):
        def chat(self, messages: list[dict]) -> LLMResponse:
            try:
                return LLMResponse(next(self.responses), {})
            except StopIteration as exc:
                raise RuntimeError("test model fixture exhausted") from exc

    llm = ExhaustingLLM([
        _plan(("Analyze the failing assertion and determine its cause",)),
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Reviewed the failing fixture and identified the expected behavior and observed assertion mismatch."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":[{"criterion":"result is correct","evidence":"The analysis and final verification attempt are recorded."}]}}',
        '{"tool":"finish","arguments":{"reason":"done again","criteria_evidence":[{"criterion":"result is correct","evidence":"The second verification attempt is recorded."}]}}',
    ])
    state = AgentLoop(llm, Settings(max_iterations=4)).run(
        tmp_path, "fix task", approval_callback=lambda plan: True
    )
    assert state.status.value == "failed"
    assert sum(event.event_type == "verification_failed" for event in state.events) == 2
    assert any(event.event_type == "model_request_failed" for event in state.events)


def test_static_html_finish_is_verified(tmp_path: Path):
    (tmp_path / "index.html").write_text(
        "<!doctype html><html lang='pt-BR'><head>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Site</title></head><body><main>OK</main></body></html>",
        encoding="utf-8",
    )
    llm = FakeLLM([
        _plan(),
        '{"tool":"run_checks","arguments":{"kind":"validate"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Static HTML validation passed."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"site implemented","criteria_evidence":["HTML validator passed"]}}',
    ])
    state = AgentLoop(llm, Settings(max_iterations=4)).run(
        tmp_path, "create site", approval_callback=lambda plan: True
    )
    assert state.status.value == "completed"


def test_plan_must_be_approved_before_execution(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    llm = FakeLLM([_plan()])
    state = AgentLoop(llm, Settings(max_iterations=1)).run(
        tmp_path, "do task", approval_callback=lambda plan: False
    )
    assert state.status.value == "failed"
    assert any(event.event_type == "plan_created" for event in state.events)
    assert any(
        event.event_type == "plan_approval" and event.data.get("approved") is False
        for event in state.events
    )
    assert not any(event.event_type == "execution_started" for event in state.events)
    assert not any(event.event_type == "checkpoint_created" for event in state.events)


def test_approved_plan_starts_execution_and_checkpoint_after_approval(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    llm = FakeLLM([
        _plan(),
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["verified"]}}',
    ])
    state = AgentLoop(llm, Settings(max_iterations=1)).run(
        tmp_path, "do task", approval_callback=lambda plan: True
    )
    assert any(event.event_type == "execution_started" for event in state.events)
    assert not any(event.event_type == "checkpoint_created" for event in state.events)


def test_plan_scope_violation_is_rejected(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KARDECAGENT_STRICT_STEPS", "1")
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    llm = FakeLLM([
        _plan(),
        '{"tool":"write_file","arguments":{"path":"x.txt","content":"x"},"plan_step":2}',
    ])
    state = AgentLoop(llm, Settings(max_iterations=2)).run(
        tmp_path, "do task", approval_callback=lambda plan: True
    )
    assert any(event.event_type == "plan_scope_violation" for event in state.events)
    assert not (tmp_path / "x.txt").exists()


def test_plan_change_requires_second_approval(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    responses = [
        _plan(("Create file",)),
        '{"tool":"request_plan_change","arguments":{"plan":{"summary":"Expanded","steps":["Create file","Add test"],"validation":["Run tests"],"risks":["Extra scope"],"completion_criteria":["result works"]}}}',
    ]
    approvals = []
    llm = FakeLLM(responses)

    def approve(plan):
        approvals.append(plan.summary)
        return True

    state = AgentLoop(llm, Settings(max_iterations=2)).run(
        tmp_path, "do task", approval_callback=approve
    )
    assert approvals == ["Do task", "Expanded"]
    assert any(event.event_type == "plan_change_proposed" for event in state.events)
    assert any(event.event_type == "plan_change_approval" for event in state.events)
    assert any(event.event_type == "plan_changed" for event in state.events)


def test_rejected_plan_change_keeps_original_plan(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    llm = FakeLLM([
        _plan(("Original step",)),
        '{"tool":"request_plan_change","arguments":{"plan":{"summary":"Expanded","steps":["Original step","New step"],"validation":["Run tests"],"risks":[],"completion_criteria":["result works"]}}}',
    ])
    approvals = []

    def approve(plan):
        approvals.append(plan.summary)
        return len(approvals) == 1

    state = AgentLoop(llm, Settings(max_iterations=2)).run(
        tmp_path, "do task", approval_callback=approve
    )
    assert approvals == ["Do task", "Expanded"]
    assert any(
        event.event_type == "plan_change_approval" and event.data.get("approved") is False
        for event in state.events
    )


def test_finish_requires_evidence_for_every_completion_criterion(tmp_path: Path):
    (tmp_path / "index.html").write_text(
        "<!doctype html><html lang='pt-BR'><head><meta name='viewport' content='width=device-width, initial-scale=1'><title>Site</title></head><body>OK</body></html>",
        encoding="utf-8",
    )
    llm = FakeLLM([
        '{"summary":"Do task","steps":["Finish validation"],"validation":["Run checks"],"risks":[],"completion_criteria":["result is verified","tests pass"]}',
        '{"tool":"run_checks","arguments":{"kind":"validate"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Static HTML validation passed."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["only one"]}}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["validator passed","tests passed"]}}',
    ])
    state = AgentLoop(llm, Settings(max_iterations=5)).run(
        tmp_path, "create site", approval_callback=lambda plan: True
    )
    assert state.status.value == "completed"
    assert any(event.event_type == "completion_criteria_failed" for event in state.events)



def test_approved_plan_retry_is_bounded_and_increases_iteration_budget(tmp_path: Path, monkeypatch):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))
    plan = ExecutionPlan("Approved", ["Implement"], ["tests"], [], ["done"])
    state = TaskState("task", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    limits = []

    def execute(*args, **kwargs):
        current = args[3]
        limits.append(kwargs.get("max_iterations"))
        if len(limits) == 1:
            current.transition(TaskStatus.MAX_ITERATIONS, reason="Limit reached.")
            current.record("max_iterations", "Maximum execution iterations reached.")
        else:
            assert current.status is TaskStatus.RESUMING
            current.transition(TaskStatus.RUNNING, reason="Retry started.")
            current.transition(TaskStatus.VERIFYING, reason="Verification started.")
            current.transition(TaskStatus.VERIFIED, reason="Verification passed.")
            current.transition(TaskStatus.COMPLETED, reason="Completed.")
        return current

    def recover(root, current, **kwargs):
        current.transition(TaskStatus.RESUMING, reason="Recovery completed.")
        return RecoveryResult(True, resume_step=1)

    monkeypatch.setattr(loop.executor, "execute", execute)
    monkeypatch.setattr(loop.recovery, "recover", recover)

    result = loop.execute_approved_plan(tmp_path, "task", plan, state)

    assert result.status is TaskStatus.COMPLETED
    assert limits == [None, 2]
    assert any(
        event.event_type == "retry_decision" and event.data.get("allowed") is True
        for event in result.events
    )


def test_approved_plan_does_not_retry_non_transient_run_command_failure(tmp_path: Path, monkeypatch):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=2))
    plan = ExecutionPlan("Approved", ["Implement"], ["tests"], [], ["done"])
    state = TaskState("task", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    calls = []

    def execute(*args, **kwargs):
        current = args[3]
        calls.append(current.status)
        current.record(
            "tool_error",
            "run_command failed: command exited with status 1",
            tool="run_command",
            error="command exited with status 1",
        )
        current.transition(TaskStatus.FAILED, reason="Command failed.")
        return current

    def recover(root, current, **kwargs):
        current.transition(TaskStatus.RESUMING, reason="Workspace unchanged.")
        return RecoveryResult(True, resume_step=1)

    monkeypatch.setattr(loop.executor, "execute", execute)
    monkeypatch.setattr(loop.recovery, "recover", recover)

    result = loop.execute_approved_plan(tmp_path, "task", plan, state)

    assert calls == [TaskStatus.RUNNING]
    decision = next(event for event in result.events if event.event_type == "retry_decision")
    assert decision.data["allowed"] is False
    assert "external side effects" in decision.data["reason"]



def test_execution_context_compaction_preserves_contract_progress_and_recent_turns(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=40))
    plan = ExecutionPlan("Approved", ["Inspect", "Implement"], ["tests"], [], ["done"])
    tracker = PlanTracker(plan)
    state = TaskState("task", str(tmp_path))
    state.record("tool_result", "Read source file.", tool="read_file", result="important source evidence")
    messages = [
        {"role": "system", "content": "system contract"},
        {"role": "user", "content": "initial approved task context"},
    ] + [
        {"role": "assistant" if index % 2 == 0 else "user", "content": f"turn-{index}"}
        for index in range(40)
    ]

    bounded = loop.executor._bound_messages(messages, state, tracker)

    assert len(bounded) == 21
    assert bounded[0] == messages[0]
    assert bounded[1] == messages[1]
    assert "important source evidence" in bounded[2]["content"]
    assert "approved_plan_progress" in bounded[2]["content"]
    assert bounded[2]["kardecagent_canonical"] is True
    assert all(
        message.get("kardecagent_ephemeral") is True
        for message in bounded[3:-1]
    )
    assert bounded[-1] == messages[-1]


def test_execution_context_is_unchanged_below_compaction_threshold(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=10))
    plan = ExecutionPlan("Approved", ["Implement"], ["tests"], [], ["done"])
    messages = [
        {"role": "system", "content": "system contract"},
        {"role": "user", "content": "initial task"},
        {"role": "assistant", "content": "recent turn"},
    ]

    bounded = loop.executor._bound_messages(
        messages, TaskState("task", str(tmp_path)), PlanTracker(plan)
    )
    assert bounded[:2] == messages[:2]
    assert bounded[2]["content"] == "recent turn"
    assert bounded[2]["kardecagent_ephemeral"] is True
    assert messages[2] == {"role": "assistant", "content": "recent turn"}


def test_identical_append_is_blocked_until_workspace_mutation(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=10))
    state = TaskState("append-guard", str(tmp_path))
    action = ToolCall("append_file", {"path": "notes.txt", "content": "same line"})
    signature = loop.executor._action_signature(action)
    state.record("tool_result", "append succeeded", tool="append_file", action_signature=signature)

    assert loop.executor._is_repeated_side_effect(state, action)

    state.record(
        "tool_result",
        "file rewritten",
        tool="write_file",
        action_signature="different",
    )
    assert not loop.executor._is_repeated_side_effect(state, action)


def test_identical_command_is_blocked_but_changed_command_is_allowed(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=10))
    state = TaskState("command-guard", str(tmp_path))
    action = ToolCall("run_command", {"command": "pytest -q"})
    signature = loop.executor._action_signature(action)
    state.record("tool_result", "tests completed", tool="run_command", action_signature=signature)

    assert loop.executor._is_repeated_side_effect(state, action)
    assert not loop.executor._is_repeated_side_effect(
        state, ToolCall("run_command", {"command": "pytest -q tests/unit"})
    )


def test_read_only_calls_are_not_subject_to_side_effect_guard(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=10))
    state = TaskState("read-guard", str(tmp_path))
    action = ToolCall("read_file", {"path": "README.md"})
    state.record("tool_result", "read completed", tool="read_file")

    assert not loop.executor._is_repeated_side_effect(state, action)


def test_project_index_metrics_are_recorded_in_task_events(tmp_path, monkeypatch):
    loop = AgentLoop(FakeLLM([]), Settings())
    plan = ExecutionPlan("Approved", ["Inspect project"], [], [], ["Inventory captured"])
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('ok')", encoding="utf-8")
    monkeypatch.setattr(loop, "_create_plan", lambda *args, **kwargs: plan)

    state = loop.run(tmp_path, "Inspect the project", approval_callback=lambda _plan: False)

    event = next(item for item in state.events if item.event_type == "project_index_updated")
    assert event.data["total_files"] == 1
    assert event.data["included_files"] == 1
    assert event.data["directory_count"] == 1
    assert event.data["hashed_files"] == 1
    assert event.data["persisted"] is True


def test_integrated_subtask_review_blocks_completion_on_findings(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    loop = AgentLoop(FakeLLM([]), Settings())
    plan = ExecutionPlan("Approved", ["Implement feature"], ["tests"], [], ["feature works"])
    state = TaskState("integrated task", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    board = SimpleNamespace(subtasks={
        "one": SimpleNamespace(scope=("src/feature",)),
        "two": SimpleNamespace(scope=("tests/feature",)),
    })
    monkeypatch.setattr(loop.executor, "_independent_review", lambda *args: {
        "status": "findings",
        "summary": "Integrated result has an unresolved issue.",
        "findings": [{"severity": "high", "message": "Missing integration behavior"}],
    })

    passed = loop._review_subtask_integration(
        tmp_path, "integrated task", plan, state,
        {"verified": True, "checks": []}, board,
    )

    assert passed is False
    assert state.status is TaskStatus.FAILED
    event = next(e for e in state.events if e.event_type == "independent_review")
    assert event.data["review_stage"] == "subtask_integration"
    assert event.data["review"]["status"] == "findings"
    assert any(e.event_type == "independent_review_findings" for e in state.events)


def test_integrated_subtask_review_accepts_pass_and_uses_aggregate_scope(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    loop = AgentLoop(FakeLLM([]), Settings())
    plan = ExecutionPlan("Approved", ["Implement feature"], ["tests"], [], ["feature works"])
    state = TaskState("integrated task", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    board = SimpleNamespace(subtasks={
        "one": SimpleNamespace(scope=("src/feature",)),
        "two": SimpleNamespace(scope=("tests/feature",)),
    })
    captured = {}

    def review(root, task, approved_plan, current_state, verification, allowed_scope):
        captured["scope"] = allowed_scope
        return {"status": "pass", "summary": "Integrated result is correct.", "findings": []}

    monkeypatch.setattr(loop.executor, "_independent_review", review)

    passed = loop._review_subtask_integration(
        tmp_path, "integrated task", plan, state,
        {"verified": True, "checks": []}, board,
    )

    assert passed is True
    assert state.status is TaskStatus.VERIFYING
    assert captured["scope"] == ("src/feature", "tests/feature")
    event = next(e for e in state.events if e.event_type == "independent_review")
    assert event.data["review_stage"] == "subtask_integration"


def test_integrated_review_runs_one_bounded_correction_then_rechecks(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=8))
    plan = ExecutionPlan("Implement feature", ["Implement feature"], ["pytest"], [], ["feature works"])
    state = TaskState("integrated task", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    board = SimpleNamespace(subtasks={
        "one": SimpleNamespace(scope=("src/feature",)),
        "two": SimpleNamespace(scope=("tests/feature",)),
    })
    finding = {
        "severity": "high",
        "category": "correctness",
        "message": "Integration behavior is missing.",
        "evidence": "The integrated diff omits the required call.",
        "rationale": "The approved behavior is incomplete.",
        "recommendation": "Add the missing call in the approved implementation scope.",
        "path": "src/feature/service.py",
        "line": 12,
    }
    reviews = iter([
        {"status": "findings", "summary": "One actionable issue.", "findings": [finding]},
        {"status": "pass", "summary": "Correction is complete.", "findings": []},
    ])
    review_scopes = []

    def review(root, task, approved_plan, current_state, verification, allowed_scope):
        review_scopes.append(allowed_scope)
        return next(reviews)

    correction = {}

    def execute_correction(root, task, correction_plan, correction_state, **kwargs):
        correction["task"] = task
        correction["plan"] = correction_plan
        correction["kwargs"] = kwargs
        correction_state.record(
            "plan_step_completed",
            "Completed the bounded correction step.",
            step=1,
            evidence="Correction was applied and read back.",
        )
        correction_state.record(
            "file_change",
            "Corrected integrated behavior.",
            files=[{"path": "src/feature/service.py", "change_kind": "modified"}],
        )
        correction_state.transition(TaskStatus.VERIFYING)
        correction_state.transition(TaskStatus.VERIFIED)
        correction_state.transition(TaskStatus.COMPLETED)
        return correction_state

    monkeypatch.setattr(loop.executor, "_independent_review", review)
    monkeypatch.setattr(loop, "execute_approved_plan", execute_correction)
    monkeypatch.setattr(loop.executor, "verify", lambda *args, **kwargs: {
        "verified": True, "checks": [{"kind": "test", "passed": True}],
    })

    passed = loop._review_subtask_integration(
        tmp_path, "integrated task", plan, state,
        {"verified": True, "checks": []}, board,
    )

    assert passed is True
    assert state.status is TaskStatus.VERIFYING
    assert len(review_scopes) == 2
    assert review_scopes == [("src/feature", "tests/feature")] * 2
    assert len(correction["plan"].steps) == 1
    assert correction["kwargs"]["allowed_scope"] == ("src/feature", "tests/feature")
    assert correction["kwargs"]["allow_plan_changes"] is False
    assert any(event.event_type == "integrated_review_correction" for event in state.events)
    assert any(
        event.event_type == "review_correction_plan_step_completed"
        and event.data.get("correction_attempt") == 1
        for event in state.events
    )
    assert state.active_plan_step == 1
    assert any(
        event.event_type == "file_change"
        and event.data.get("correction_attempt") == 1
        for event in state.events
    )


def test_integrated_review_does_not_correct_scope_expansion_findings(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    loop = AgentLoop(FakeLLM([]), Settings())
    plan = ExecutionPlan("Implement feature", ["Implement feature"], ["pytest"], [], ["feature works"])
    state = TaskState("integrated task", str(tmp_path))
    state.transition(TaskStatus.RUNNING)
    state.transition(TaskStatus.VERIFYING)
    board = SimpleNamespace(subtasks={
        "one": SimpleNamespace(scope=("src/feature",)),
    })
    review = {
        "status": "findings",
        "summary": "The finding requires an out-of-scope change.",
        "findings": [{
            "severity": "high",
            "category": "scope_boundary",
            "message": "A separate module must be changed.",
            "evidence": "The finding points outside the approved paths.",
            "rationale": "The requested path was not approved.",
            "recommendation": "Request user approval for a scope change.",
            "path": "src/unapproved.py",
            "line": 1,
        }],
    }
    monkeypatch.setattr(loop.executor, "_independent_review", lambda *args: review)
    correction_calls = []
    monkeypatch.setattr(
        loop, "execute_approved_plan",
        lambda *args, **kwargs: correction_calls.append(True),
    )

    passed = loop._review_subtask_integration(
        tmp_path, "integrated task", plan, state,
        {"verified": True, "checks": []}, board,
    )

    assert passed is False
    assert state.status is TaskStatus.FAILED
    assert correction_calls == []
    assert any(event.event_type == "integrated_review_correction_blocked" for event in state.events)



def test_deterministic_plan_fallback_handles_explicit_single_file_create():
    plan = _deterministic_simple_file_plan(
        "crie um arquivo chamado calculadora.py e coloque o código da calculadora dentro dele"
    )
    assert plan is not None
    assert "calculadora.py" in plan.summary
    assert len(plan.steps) == 2
    assert "calculadora.py" in plan.steps[0]
    assert "calculadora.py" in plan.steps[1]
    assert any("aprovação" in risk for risk in plan.risks)


def test_deterministic_plan_fallback_handles_single_file_edit():
    plan = _deterministic_simple_file_plan(
        "substitua o conteúdo do arquivo loucura.py por uma calculadora"
    )
    assert plan is not None
    assert "loucura.py" in plan.summary
    assert plan.steps[0].startswith("Inspecionar")
    assert plan.steps[1].startswith("Aplicar a alteração")


def test_calculator_replacement_prepares_exact_single_file_snapshot_for_typoed_request(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = 'a = 5+5\nprint(a)\nprint("kardec")\n'
    target.write_text(original, encoding="utf-8", newline="\n")
    task = "excelente vamos subistutir todos esses conteudo por uma calculadora simples em python"
    history = [
        {"role": "user", "content": "oque tem dentro do arquivo loucura.py?"},
        {"role": "assistant", "content": "O arquivo contém três linhas."},
    ]

    plan = _deterministic_simple_file_plan(task, history)
    assert plan is not None
    operation = _deterministic_calculator_file_replacement_operation(
        tmp_path, task, "loucura.py"
    )
    assert operation is not None
    assert operation["kind"] == "batch_write_files"
    assert len(operation["files"]) == 1
    assert operation["files"][0]["original_content"] == original
    assert operation["files"][0]["expected_sha256"]
    assert "def calcular(" in operation["files"][0]["content"]
    assert "ZeroDivisionError" in operation["files"][0]["content"]
    assert 'print("kardec")' not in operation["files"][0]["content"]


def test_calculator_replacement_plan_is_deterministic_and_keeps_approval_gate(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "a = 5+5\nprint(a)\n"
    target.write_text(original, encoding="utf-8")
    task = "vamos subistutir todos esses conteudo por uma calculadora simples em python"
    history = [{"role": "user", "content": "oque tem dentro do arquivo loucura.py?"}]

    class NoModelPlanning:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("a bounded calculator replacement must not call the model")

    loop = AgentLoop(NoModelPlanning(), Settings(max_iterations=2))
    state = TaskState(task, str(tmp_path))
    plan = loop._create_plan(tmp_path, task, state, conversation_history=history)

    assert plan is not None
    assert plan.deterministic_operation["kind"] == "batch_write_files"
    assert "Substituir todo o conteúdo de loucura.py" in plan.summary
    assert "print(a)" in plan.format_for_review()
    assert "def calcular(" in plan.format_for_review()
    assert any(
        event.event_type == "plan_fallback_created"
        and event.data.get("requires_user_approval") is True
        for event in state.events
    )


@pytest.mark.parametrize("model_name", ["qwen2.5-coder:3b", "lfm3:latest", "llama3.1:8b", "provider-custom:model"])
def test_followup_put_this_code_in_file_reuses_previous_assistant_python_block_without_model(tmp_path: Path, model_name: str):
    target = tmp_path / "loucura.py"
    original = 'a = 5+5\nprint(a)\n'
    target.write_text(original, encoding="utf-8")
    approved_code = (
        "def soma(a, b):\n"
        "    return a + b\n\n"
        "def subtracao(a, b):\n"
        "    return a - b\n\n"
        "def multiplicacao(a, b):\n"
        "    return a * b\n\n"
        "def divisao(a, b):\n"
        "    if b == 0:\n"
        "        raise ZeroDivisionError('divisao por zero')\n"
        "    return a / b\n\n"
        "if __name__ == '__main__':\n"
        "    print(soma(5, 5))\n"
    )
    history = [
        {"role": "user", "content": "quero saber o que tem dentro do arquivo loucura.py"},
        {"role": "assistant", "content": "O arquivo contém duas linhas."},
        {"role": "assistant", "content": "Aqui está o código solicitado:\n\n```python\n" + approved_code.rstrip() + "\n```"},
    ]
    task = "certo agora coloque esse codigo dentro do arquivo loucura.py"

    class NoModel:
        model = model_name

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("copying an explicit prior code block must not call the model")

    approvals = []
    loop = AgentLoop(NoModel(), Settings(max_iterations=1))
    state = loop.run(
        tmp_path, task, conversation_history=history,
        approval_callback=lambda plan: approvals.append(plan.format_for_review()) or True,
    )

    assert state.status is TaskStatus.COMPLETED, [
        (event.event_type, event.message, event.data) for event in state.events[-12:]
    ]
    assert len(approvals) == 1
    assert "def soma(a, b):" in approvals[0]
    assert "def divisao(a, b):" in approvals[0]
    assert target.read_text(encoding="utf-8") == approved_code
    completed = next(
        event for event in state.events
        if event.event_type == "file_transaction_completed"
    )
    assert completed.data["readback_verified"] is True
    assert completed.data["model_inference_used"] is False


def test_followup_code_recovery_never_falls_back_to_an_older_assistant_turn(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("old = True\n", encoding="utf-8")
    history = [
        {"role": "assistant", "content": "Código antigo:\n\n```python\nold_code = True\n```"},
        {"role": "user", "content": "agora revise o código"},
        {"role": "assistant", "content": "A revisão encontrou um problema, não vou sugerir código ainda."},
    ]

    operation = _deterministic_code_from_history_replacement_operation(
        tmp_path,
        "coloque esse código dentro do arquivo loucura.py",
        "loucura.py",
        history,
    )

    assert operation is None
    assert target.read_text(encoding="utf-8") == "old = True\n"


def test_followup_code_recovery_rejects_multiple_blocks_in_latest_assistant_turn(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("old = True\n", encoding="utf-8")
    history = [
        {"role": "assistant", "content": (
            "Primeiro:\n```python\na = 1\n```\n"
            "Segundo:\n```python\nb = 2\n```"
        )},
    ]

    operation = _deterministic_code_from_history_replacement_operation(
        tmp_path,
        "coloque esse código dentro do arquivo loucura.py",
        "loucura.py",
        history,
    )

    assert operation is None
    assert target.read_text(encoding="utf-8") == "old = True\n"


def test_referenced_code_write_fails_closed_when_latest_reply_has_no_valid_block(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "old = True\n"
    target.write_text(original, encoding="utf-8")
    history = [
        {"role": "assistant", "content": "Código anterior:\n```python\nold_code = True\n```"},
        {"role": "user", "content": "revise o código"},
        {"role": "assistant", "content": "Encontrei um problema, preciso de mais contexto."},
    ]

    class NoModel:
        model = "provider-custom:model"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("ambiguous referenced-code writes must not invoke any model")

    loop = AgentLoop(NoModel(), Settings(max_iterations=1))
    state = loop.run(
        tmp_path,
        "coloque esse código dentro do arquivo loucura.py",
        conversation_history=history,
        approval_callback=lambda plan: True,
    )

    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original
    assert any(event.event_type == "referenced_code_unavailable" for event in state.events)
    assert not any(event.event_type == "plan_created" for event in state.events)


def test_calculator_replacement_executes_only_after_approval_and_verifies_readback(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = 'a = 5+5\nprint(a)\nprint("kardec")\n'
    target.write_text(original, encoding="utf-8")
    task = "vamos subistutir todos esses conteudo por uma calculadora simples em python"
    history = [{"role": "user", "content": "oque tem dentro do arquivo loucura.py?"}]

    class NoModelExecution:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("deterministic one-file execution must not call the model")

    approvals = []
    loop = AgentLoop(NoModelExecution(), Settings(max_iterations=2))
    state = loop.run(
        tmp_path,
        task,
        conversation_history=history,
        approval_callback=lambda plan: approvals.append(plan.format_for_review()) or True,
    )

    assert state.status is TaskStatus.COMPLETED, [
        (event.event_type, event.message, event.data) for event in state.events[-12:]
    ]
    assert len(approvals) == 1
    assert "print(a)" in approvals[0]
    final_content = target.read_text(encoding="utf-8")
    assert "def calcular(" in final_content
    assert 'if operacao == "/":' in final_content
    assert "ZeroDivisionError" in final_content
    assert 'print("kardec")' not in final_content
    transaction = next(
        event for event in state.events
        if event.event_type == "file_transaction_completed"
    )
    assert transaction.data["readback_verified"] is True
    assert transaction.data["model_inference_used"] is False


def test_calculator_replacement_rejected_by_user_does_not_modify_file(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "a = 5+5\nprint(a)\n"
    target.write_text(original, encoding="utf-8")
    task = "vamos subistutir todos esses conteudo por uma calculadora simples em python"
    history = [{"role": "user", "content": "oque tem dentro do arquivo loucura.py?"}]

    class NoModelPlanning:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("planning must be deterministic")

    state = AgentLoop(NoModelPlanning(), Settings(max_iterations=2)).run(
        tmp_path, task, conversation_history=history,
        approval_callback=lambda _plan: False,
    )
    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original
    assert not any(event.event_type == "file_transaction_started" for event in state.events)


def test_deterministic_plan_fallback_rejects_general_or_multi_file_requests():
    assert _deterministic_simple_file_plan("crie um plano de implementação para o projeto") is None
    assert _deterministic_simple_file_plan("refatore toda a aplicação e altere vários arquivos") is None


def test_empty_model_response_uses_approved_single_file_plan_fallback(tmp_path: Path):
    class EmptyPlanningLLM:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise RuntimeError("Ollama model 'lfm3:latest' returned an empty response (done_reason=length).")

    loop = AgentLoop(EmptyPlanningLLM(), Settings(max_iterations=2))
    state = TaskState(
        "crie um arquivo chamado calculadora.py e coloque o código da calculadora dentro dele",
        str(tmp_path),
    )
    plan = loop._create_plan(tmp_path, state.task, state)
    assert plan is not None
    assert "calculadora.py" in plan.summary
    assert any(event.event_type == "plan_fallback_created" for event in state.events)


def test_deterministic_plan_resolves_file_from_recent_user_history():
    plan = _deterministic_simple_file_plan(
        "quero que você altere esse código para virar uma calculadora simples",
        conversation_history=[
            {"role": "user", "content": "oque tem dentro do arquivo loucura.py?"},
            {"role": "assistant", "content": "O arquivo contém a = 5+5"},
        ],
    )
    assert plan is not None
    assert "loucura.py" in plan.summary
    assert "Inspecionar" in plan.steps[0]
    assert "reler o arquivo" in plan.steps[1]


def test_deterministic_plan_resolves_referential_edit_from_active_editor():
    plan = _deterministic_simple_file_plan(
        "altere esse código para virar uma calculadora",
        active_editor_context={"path": "src/loucura.py", "content": "a = 5 + 5", "dirty": False},
    )
    assert plan is not None
    assert "src/loucura.py" in plan.summary


def test_single_file_edit_skips_model_planning_and_preserves_approval_gate(tmp_path: Path):
    class ContextLimitedLLM:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise RuntimeError(
                "Ollama model 'qwen2.5-coder:3b' has insufficient safe output-token headroom "
                "(0 tokens; prompt=9675, working_limit=4096)."
            )

    loop = AgentLoop(ContextLimitedLLM(), Settings(max_iterations=2))
    state = TaskState(
        "quero que você altere esse código para virar uma calculadora simples",
        str(tmp_path),
    )
    plan = loop._create_plan(
        tmp_path,
        state.task,
        state,
        conversation_history=[
            {"role": "user", "content": "oque tem dentro do arquivo loucura.py?"},
        ],
    )
    assert plan is not None
    assert "loucura.py" in plan.summary
    assert any(
        event.event_type == "plan_fallback_created"
        and event.data.get("planning_mode") == "deterministic_single_file"
        and event.data.get("requires_user_approval") is True
        for event in state.events
    )
    assert not any(event.event_type == "plan_response" for event in state.events)


def test_single_file_execution_uses_minimal_context_after_plan_approval(tmp_path: Path):
    import json

    (tmp_path / "loucura.py").write_text("print('antes')\n", encoding="utf-8")

    class ContextInspectingLLM:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            payload = json.loads(messages[1]["content"])
            parent = payload["parent_context"]
            assert set(parent) == {"task", "project", "project_files", "project_map"}
            assert parent["project_files"] == ["loucura.py"]
            assert parent["project_map"]["total_files"] >= 1
            raise RuntimeError("stop after asserting the compact execution payload")

    loop = AgentLoop(ContextInspectingLLM(), Settings(max_iterations=1))
    state = loop.run(
        tmp_path,
        'eu quero que voce coloque dentro do arquivo loucura.py o seguinte comando print("kardec")',
        approval_callback=lambda _plan: True,
    )

    compacted = [
        event for event in state.events
        if event.event_type == "small_model_context_compacted"
    ]
    assert len(compacted) == 1
    assert compacted[0].data["mode"] == "single_file_bounded_plan"
    assert compacted[0].data["target_path"] == "loucura.py"


def test_literal_append_microtask_prepares_exact_content_and_fingerprint(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')\n", encoding="utf-8")

    operation = _deterministic_literal_append_operation(
        tmp_path,
        'coloque dentro do arquivo loucura.py o seguinte comando print("kardec")',
        "loucura.py",
    )

    assert operation is not None
    assert operation["kind"] == "append_line"
    assert operation["path"] == "loucura.py"
    assert operation["line"] == 'print("kardec")'
    assert operation["append_text"] == 'print("kardec")\n'
    assert len(operation["expected_sha256"]) == 64


def test_literal_append_microtask_rejects_multiline_and_missing_files(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')\n", encoding="utf-8")
    assert _deterministic_literal_append_operation(
        tmp_path,
        "adicione o seguinte comando print('a')\nprint('b')",
        "loucura.py",
    ) is None
    assert _deterministic_literal_append_operation(
        tmp_path, "adicione o comando print('a')", "missing.py"
    ) is None


def test_plan_roundtrip_preserves_deterministic_operation(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')\n", encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))
    state = TaskState("coloque dentro do arquivo loucura.py o comando print('kardec')", str(tmp_path))
    plan = loop._create_plan(tmp_path, state.task, state)
    assert plan is not None
    restored = parse_plan(__import__("json").dumps(plan.as_dict(), ensure_ascii=False))
    assert restored.deterministic_operation == plan.deterministic_operation


def test_literal_file_microtask_completes_without_model_inference(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')\n", encoding="utf-8")

    class NoModelInference:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("A deterministic literal append must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))
    state = loop.run(
        tmp_path,
        'eu quero que voce coloque dentro do arquivo loucura.py o seguinte comando print("kardec")',
        approval_callback=lambda _plan: True,
    )

    assert state.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == "print('antes')\nprint(\"kardec\")\n"
    completed = [event for event in state.events if event.event_type == "deterministic_microtask_completed"]
    assert len(completed) == 1
    assert completed[0].data["model_inference_used"] is False
    assert completed[0].data["readback_verified"] is True
    assert any(
        event.event_type == "verification"
        and event.data["verification"]["checks"][0]["kind"] == "file_readback"
        for event in state.events
    )
    report_event = next(event for event in state.events if event.event_type == "execution_report")
    assert report_event.data["report"]["reconciliation"]["completion_consistent"] is True
    assert report_event.data["report"]["reconciliation"]["review_required"] is False



def test_literal_file_microtask_does_not_write_without_plan_approval(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "print('antes')\n"
    target.write_text(original, encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))

    state = loop.run(
        tmp_path,
        'coloque dentro do arquivo loucura.py o comando print("kardec")',
        approval_callback=lambda _plan: False,
    )

    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original
    assert not any(event.event_type == "deterministic_microtask_started" for event in state.events)


def test_literal_file_microtask_refuses_concurrent_file_changes(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')\n", encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))

    def approve_after_external_change(_plan):
        target.write_text("print('alterado por fora')\n", encoding="utf-8")
        return True

    state = loop.run(
        tmp_path,
        'adicione dentro do arquivo loucura.py o comando print("kardec")',
        approval_callback=approve_after_external_change,
    )

    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == "print('alterado por fora')\n"
    assert any(event.event_type == "deterministic_microtask_failed" for event in state.events)


def test_deterministic_single_file_plan_rejects_multiple_explicit_paths():
    assert _deterministic_simple_file_plan(
        "altere os arquivos app.py e tests/test_app.py"
    ) is None


def _failed_specialist_board():
    board = TaskBoard()
    board.add(Subtask(
        id="sub-1", title="Implement API", objective="Implement API",
        role="developer", scope=("src/api.py",), plan_steps=(1,),
        status=SubtaskStatus.FAILED, current_step=2,
    ))
    return board


def _specialist_recommendation_state():
    state = TaskState("implement API", ".")
    state.record(
        "specialist_failure_route_recommended",
        "A specialist role was recommended.",
        subtask_id="sub-1",
        recommendation={
            "failure_category": "tool_execution",
            "current_role": "developer",
            "suggested_role": "debugger",
            "requires_user_approval": True,
            "automatic_reassignment": False,
        },
    )
    return state


def test_specialist_reassignment_requires_explicit_approval_and_exact_recommendation():
    state = _specialist_recommendation_state()
    board = _failed_specialist_board()
    with pytest.raises(Exception, match="explicit user approval"):
        _validate_specialist_reassignment(
            state, board, {"subtask_id": "sub-1", "role": "debugger"}
        )
    with pytest.raises(Exception, match="does not match"):
        _validate_specialist_reassignment(
            state, board, {"approved": True, "subtask_id": "sub-1", "role": "tester"}
        )
    approved = _validate_specialist_reassignment(
        state, board, {"approved": True, "subtask_id": "sub-1", "role": "debugger"}
    )
    assert approved == {
        "subtask_id": "sub-1",
        "previous_role": "developer",
        "new_role": "debugger",
        "recommendation_sequence": state.events[-1].sequence,
    }


def test_specialist_reassignment_rejects_non_failed_or_unknown_subtask():
    state = _specialist_recommendation_state()
    board = _failed_specialist_board()
    with pytest.raises(Exception, match="persisted subtask"):
        _validate_specialist_reassignment(
            state, board, {"approved": True, "subtask_id": "missing", "role": "debugger"}
        )
    board.get("sub-1").status = SubtaskStatus.COMPLETED
    with pytest.raises(Exception, match="only a failed subtask"):
        _validate_specialist_reassignment(
            state, board, {"approved": True, "subtask_id": "sub-1", "role": "debugger"}
        )
    board.get("sub-1").status = SubtaskStatus.FAILED
    with pytest.raises(Exception, match="unsupported role"):
        _validate_specialist_reassignment(
            state, board, {"approved": True, "subtask_id": "sub-1", "role": "superuser"}
        )


def test_task_board_reassignment_preserves_cursor_but_clears_failed_result():
    board = _failed_specialist_board()
    board.get("sub-1").result = "failed attempt"
    board.get("sub-1").evidence = ["partial evidence"]
    board.reassign_failed("sub-1", role="debugger")
    subtask = board.get("sub-1")
    assert subtask.status is SubtaskStatus.PENDING
    assert subtask.role == "debugger"
    assert subtask.current_step == 2
    assert subtask.result is None
    assert subtask.evidence == []


def test_deterministic_plan_recognizes_implemente_with_typo_in_arquivo(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')" + chr(10), encoding="utf-8")
    task = 'eu preciso que voce faça implemente no arquiov loucura.py o seguinte comando print("kardec")'
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))
    state = TaskState(task, str(tmp_path))

    plan = loop._create_plan(tmp_path, task, state)

    assert plan is not None
    assert plan.deterministic_operation is not None
    assert plan.deterministic_operation["path"] == "loucura.py"
    assert plan.deterministic_operation["line"] == 'print("kardec")'
    assert any(event.event_type == "plan_fallback_created" for event in state.events)


def test_reported_implemente_request_completes_as_verified_single_file_microtask(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')" + chr(10), encoding="utf-8")

    class NoModelInference:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("A solicitação literal deve usar a microtarefa determinística.")

    task = 'eu preciso que voce faça implemente no arquiov loucura.py o seguinte comando print("kardec")'
    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))
    state = loop.run(
        tmp_path,
        task,
        approval_callback=lambda _plan: True,
    )

    assert state.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == 'print(\'antes\')' + chr(10) + 'print("kardec")' + chr(10)
    completed = next(
        event for event in state.events
        if event.event_type == "deterministic_microtask_completed"
    )
    assert completed.data["model_inference_used"] is False
    assert completed.data["readback_verified"] is True
    report = next(event for event in state.events if event.event_type == "execution_report")
    assert report.data["report"]["reconciliation"]["completion_consistent"] is True


def test_literal_append_extracts_code_without_natural_language_wrapper(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("a = 5+5\nprint(a)\n", encoding="utf-8")
    task = "vamos adicionar mais um codigo na proxima linha esse aqui print(\"kardec\") dentro desse arquivo loucura.py"

    operation = _deterministic_literal_append_operation(tmp_path, task, "loucura.py")

    assert operation is not None
    assert operation["line"] == 'print("kardec")'
    assert operation["append_text"] == 'print("kardec")\n'


def test_literal_remove_uses_exact_line_mentioned_in_user_request(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text('a = 5+5\nprint(a)\nprint("kardec")\n', encoding="utf-8")
    task = 'eu quero apagar a linha que tem "na proxima linha esse aqui print("kardec") dentro desse arquivo loucura.py"'

    operation = _deterministic_literal_remove_operation(tmp_path, task, "loucura.py")

    assert operation is not None
    assert operation["kind"] == "remove_line"
    assert operation["line"] == 'print("kardec")'
    assert operation["line_index"] == 2
    assert len(operation["expected_sha256"]) == 64


def test_literal_remove_resolves_recently_added_line_from_conversation(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text('a = 5+5\nprint(a)\nprint("kardec")\n', encoding="utf-8")
    task = "excelente agora vamos apagar esse comando que acabamos de adicionar"
    history = [{
        "role": "user",
        "content": 'vamos adicionar mais um codigo na proxima linha esse aqui print("kardec") dentro desse arquivo loucura.py',
    }]
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))
    state = TaskState(task, str(tmp_path))

    plan = loop._create_plan(tmp_path, task, state, conversation_history=history)

    assert plan is not None
    assert plan.deterministic_operation is not None
    assert plan.deterministic_operation["kind"] == "remove_line"
    assert plan.deterministic_operation["line"] == 'print("kardec")'


def test_literal_remove_refuses_ambiguous_duplicate_lines(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text('print("kardec")\nprint("kardec")\n', encoding="utf-8")
    task = 'apague a linha print("kardec") do arquivo loucura.py'

    assert _deterministic_literal_remove_operation(tmp_path, task, "loucura.py") is None


def test_literal_remove_microtask_completes_without_model_inference(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = 'a = 5+5\nprint(a)\nprint("kardec")\n'
    target.write_text(original, encoding="utf-8")

    class NoModelInference:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("A deterministic literal removal must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))
    task = 'eu quero apagar a linha que tem "na proxima linha esse aqui print("kardec") dentro desse arquivo loucura.py"'
    state = loop.run(tmp_path, task, approval_callback=lambda _plan: True)

    assert state.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == 'a = 5+5\nprint(a)\n'
    completed = next(event for event in state.events if event.event_type == "deterministic_microtask_completed")
    assert completed.data["operation"] == "remove_line"
    assert completed.data["changed"] is True
    assert completed.data["readback_verified"] is True
    assert completed.data["model_inference_used"] is False


def test_literal_remove_microtask_requires_approval(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = 'print("kardec")\n'
    target.write_text(original, encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))

    state = loop.run(
        tmp_path,
        'apague a linha print("kardec") do arquivo loucura.py',
        approval_callback=lambda _plan: False,
    )

    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original
    assert not any(event.event_type == "deterministic_microtask_started" for event in state.events)


def test_literal_remove_refuses_concurrent_change_after_approval(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = 'print("kardec")\n'
    target.write_text(original, encoding="utf-8")

    class NoModelInference:
        model = "lfm3:latest"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("A deterministic literal removal must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))

    def mutate_then_approve(_plan):
        target.write_text('print("kardec")\n# user change\n', encoding="utf-8")
        return True

    state = loop.run(
        tmp_path,
        'apague a linha print("kardec") do arquivo loucura.py',
        approval_callback=mutate_then_approve,
    )

    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == 'print("kardec")\n# user change\n'
    assert any(event.event_type == "deterministic_microtask_failed" for event in state.events)


def test_python_symbol_removal_prepares_exact_decorated_function_span(tmp_path: Path):
    target = tmp_path / "loucura.py"
    source = (
        "def keep():\n    return 1\n\n"
        "@staticmethod\ndef apagar():\n    return 2\n\n"
        "class Other:\n    pass\n"
    )
    target.write_text(source, encoding="utf-8", newline="\n")

    operation = _deterministic_python_symbol_remove_operation(
        tmp_path, "remova a função apagar do arquivo loucura.py", "loucura.py"
    )

    assert operation is not None
    assert operation["kind"] == "remove_python_symbol"
    assert operation["symbol_name"] == "apagar"
    assert operation["symbol_kind"] == "function"
    assert operation["start_line"] == 4
    assert operation["end_line"] == 6
    assert operation["original_span"] == "@staticmethod\ndef apagar():\n    return 2\n"


def test_python_symbol_removal_rejects_ambiguous_duplicate_names(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text(
        "def apagar():\n    return 1\n\nclass A:\n    def apagar(self):\n        return 2\n",
        encoding="utf-8",
    )
    assert _deterministic_python_symbol_remove_operation(
        tmp_path, "remova a função apagar do arquivo loucura.py", "loucura.py"
    ) is None


def test_python_symbol_removal_plan_and_execution_are_approval_gated(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "def manter():\n    return 1\n\ndef apagar():\n    return 2\n"
    target.write_text(original, encoding="utf-8")

    class NoModelInference:
        model = "qwen3.5:4b"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("AST symbol removal must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))
    task = "remova a função apagar do arquivo loucura.py"
    rejected = loop.run(
        tmp_path, task, approval_callback=lambda _plan: False,
    )
    assert rejected.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original

    completed = loop.run(
        tmp_path, task, approval_callback=lambda _plan: True,
    )
    assert completed.status is TaskStatus.COMPLETED
    final = target.read_text(encoding="utf-8")
    assert "def manter():" in final
    assert "def apagar():" not in final
    import ast
    ast.parse(final)
    event = next(
        item for item in completed.events
        if item.event_type == "deterministic_microtask_completed"
    )
    assert event.data["operation"] == "remove_python_symbol"
    assert event.data["readback_verified"] is True
    assert event.data["model_inference_used"] is False


def test_python_symbol_removal_refuses_concurrent_change_after_approval(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "def apagar():\n    return 2\n"
    target.write_text(original, encoding="utf-8")

    class NoModelInference:
        model = "qwen3.5:4b"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("AST symbol removal must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))

    def concurrent_edit(_plan):
        target.write_text(original + "# alteração do usuário\n", encoding="utf-8")
        return True

    state = loop.run(
        tmp_path, "remova a função apagar do arquivo loucura.py",
        approval_callback=concurrent_edit,
    )
    assert state.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original + "# alteração do usuário\n"


def test_python_symbol_replacement_extracts_only_one_valid_fenced_definition(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("def greet():\n    return 'old'\n", encoding="utf-8", newline="\n")
    task = (
        "substitua a função greet do arquivo loucura.py por esta implementação:\n"
        "```python\n"
        "def greet():\n    return 'new'\n"
        "```"
    )

    operation = _deterministic_python_symbol_replace_operation(
        tmp_path, task, "loucura.py"
    )

    assert operation is not None
    assert operation["kind"] == "replace_python_symbol"
    assert operation["symbol_name"] == "greet"
    assert operation["original_span"] == "def greet():\n    return 'old'\n"
    assert operation["replacement_span"] == "def greet():\n    return 'new'\n"


def test_python_symbol_replacement_rejects_invalid_or_mismatched_snippet(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("def greet():\n    return 'old'\n", encoding="utf-8")
    invalid = "substitua a função greet do arquivo loucura.py por:\n```python\ndef greet(:\n    pass\n```"
    mismatched = "substitua a função greet do arquivo loucura.py por:\n```python\ndef other():\n    pass\n```"

    assert _deterministic_python_symbol_replace_operation(tmp_path, invalid, "loucura.py") is None
    assert _deterministic_python_symbol_replace_operation(tmp_path, mismatched, "loucura.py") is None


def test_python_symbol_replacement_executes_only_after_approval_and_validates_syntax(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "def greet():\n    return 'old'\n\ndef keep():\n    return 7\n"
    target.write_text(original, encoding="utf-8")

    class NoModelInference:
        model = "qwen3.5:4b"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("AST replacement must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))
    task = (
        "substitua a função greet do arquivo loucura.py por esta implementação:\n"
        "```python\n"
        "def greet():\n    return 'new'\n"
        "```"
    )
    rejected = loop.run(tmp_path, task, approval_callback=lambda _plan: False)
    assert rejected.status is TaskStatus.FAILED
    assert target.read_text(encoding="utf-8") == original

    completed = loop.run(tmp_path, task, approval_callback=lambda _plan: True)
    assert completed.status is TaskStatus.COMPLETED
    final = target.read_text(encoding="utf-8")
    assert "return 'new'" in final
    assert "return 7" in final
    import ast
    ast.parse(final)
    event = next(
        item for item in completed.events
        if item.event_type == "deterministic_microtask_completed"
    )
    assert event.data["operation"] == "replace_python_symbol"
    assert event.data["readback_verified"] is True


def test_python_symbol_insertion_prepares_before_and_after_named_anchor(tmp_path: Path):
    target = tmp_path / "loucura.py"
    source = "def anchor():\n    return 1\n"
    target.write_text(source, encoding="utf-8")
    block = "def nova():\n    return 2"

    before_task = (
        "insira esta função antes da função anchor no arquivo loucura.py:\n"
        "```python\n" + block + "\n```"
    )
    after_task = (
        "insira esta função depois da função anchor no arquivo loucura.py:\n"
        "```python\n" + block + "\n```"
    )
    before = _deterministic_python_symbol_insert_operation(
        tmp_path, before_task, "loucura.py"
    )
    after = _deterministic_python_symbol_insert_operation(
        tmp_path, after_task, "loucura.py"
    )

    assert before is not None and before["position"] == "before"
    assert after is not None and after["position"] == "after"
    assert before["symbol_name"] == "nova"
    assert before["insert_at_line"] == 0
    assert after["insert_at_line"] == 2


def test_python_symbol_insertion_rejects_duplicate_anchor_and_existing_symbol(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text(
        "def anchor():\n    return 1\n\ndef nova():\n    return 2\n",
        encoding="utf-8",
    )
    task = (
        "insira esta função antes da função anchor no arquivo loucura.py:\n"
        "```python\ndef nova():\n    return 3\n```"
    )
    assert _deterministic_python_symbol_insert_operation(tmp_path, task, "loucura.py") is None


def test_python_symbol_insertion_executes_after_approval_and_preserves_valid_syntax(tmp_path: Path):
    target = tmp_path / "loucura.py"
    original = "def anchor():\n    return 1\n\ndef keep():\n    return 7\n"
    target.write_text(original, encoding="utf-8")

    class NoModelInference:
        model = "qwen3.5:4b"

        def chat(self, messages: list[dict]) -> LLMResponse:
            raise AssertionError("AST insertion must not call the model.")

    loop = AgentLoop(NoModelInference(), Settings(max_iterations=1))
    task = (
        "insira esta função antes da função anchor no arquivo loucura.py:\n"
        "```python\ndef nova():\n    return 2\n```"
    )
    state = loop.run(tmp_path, task, approval_callback=lambda _plan: True)

    assert state.status is TaskStatus.COMPLETED
    final = target.read_text(encoding="utf-8")
    assert final.index("def nova():") < final.index("def anchor():")
    assert "def keep():" in final
    import ast
    ast.parse(final)
    event = next(
        item for item in state.events
        if item.event_type == "deterministic_microtask_completed"
    )
    assert event.data["operation"] == "insert_python_symbol"
    assert event.data["readback_verified"] is True


def test_approved_multi_file_transaction_completes_with_exact_readback(tmp_path: Path):
    import hashlib
    from kardecagent.agent.plan import ExecutionPlan

    one = "value = 1\n"
    two = "value = 2\n"
    (tmp_path / "one.py").write_text(one, encoding="utf-8", newline="\n")
    (tmp_path / "two.py").write_text(two, encoding="utf-8", newline="\n")
    operation = {
        "kind": "batch_write_files",
        "files": [
            {
                "path": "one.py", "original_content": one, "content": "value = 10\n",
                "expected_sha256": hashlib.sha256(one.encode()).hexdigest(),
            },
            {
                "path": "two.py", "original_content": two, "content": "value = 20\n",
                "expected_sha256": hashlib.sha256(two.encode()).hexdigest(),
            },
        ],
    }
    plan = ExecutionPlan(
        "Update two modules", ["Inspect both", "Apply transaction"],
        ["Read back both"], completion_criteria=["Both files updated", "Read-back verified"],
        deterministic_operation=operation,
    )
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))
    state = TaskState("update two modules", str(tmp_path))
    state.transition(TaskStatus.RUNNING, reason="Test starts with an approved plan.")
    result = loop.execute_approved_plan(tmp_path, state.task, plan, state)

    assert result.status is TaskStatus.COMPLETED
    assert (tmp_path / "one.py").read_text(encoding="utf-8") == "value = 10\n"
    assert (tmp_path / "two.py").read_text(encoding="utf-8") == "value = 20\n"
    completed = next(event for event in result.events if event.event_type == "file_transaction_completed")
    assert completed.data["changed_paths"] == ["one.py", "two.py"]
    assert completed.data["readback_verified"] is True


def test_approved_multi_file_transaction_refuses_stale_second_file_without_partial_write(tmp_path: Path):
    import hashlib
    from kardecagent.agent.plan import ExecutionPlan

    one = "value = 1\n"
    two = "value = 2\n"
    (tmp_path / "one.py").write_text(one, encoding="utf-8")
    (tmp_path / "two.py").write_text("user edit\n", encoding="utf-8")
    operation = {
        "kind": "batch_write_files",
        "files": [
            {
                "path": "one.py", "original_content": one, "content": "value = 10\n",
                "expected_sha256": hashlib.sha256(one.encode()).hexdigest(),
            },
            {
                "path": "two.py", "original_content": two, "content": "value = 20\n",
                "expected_sha256": hashlib.sha256(two.encode()).hexdigest(),
            },
        ],
    }
    plan = ExecutionPlan(
        "Update two modules", ["Inspect both", "Apply transaction"],
        ["Read back both"], completion_criteria=["Both files updated"],
        deterministic_operation=operation,
    )
    loop = AgentLoop(FakeLLM([]), Settings(max_iterations=1))
    state = TaskState("update two modules", str(tmp_path))
    state.transition(TaskStatus.RUNNING, reason="Test starts with an approved plan.")
    result = loop.execute_approved_plan(tmp_path, state.task, plan, state)

    assert result.status is TaskStatus.FAILED
    assert (tmp_path / "one.py").read_text(encoding="utf-8") == one
    assert (tmp_path / "two.py").read_text(encoding="utf-8") == "user edit\n"


def test_deterministic_remove_last_line_builds_exact_fingerprint_guarded_operation(tmp_path: Path):
    import hashlib

    original = 'print("first")\nprint("last")\n'
    target = tmp_path / "loucura.py"
    target.write_text(original, encoding="utf-8", newline="\n")

    operation = _deterministic_literal_remove_operation(
        tmp_path, "apague a ultima linha do arquivo loucura.py", "loucura.py"
    )

    assert operation == {
        "kind": "remove_line",
        "path": "loucura.py",
        "line": 'print("last")',
        "line_index": 1,
        "expected_sha256": hashlib.sha256(original.encode("utf-8")).hexdigest(),
    }


def test_deterministic_remove_last_line_executes_without_model_and_preserves_newline(tmp_path: Path):
    original = 'print("first")\nprint("last")\n'
    target = tmp_path / "loucura.py"
    target.write_text(original, encoding="utf-8")

    class NoModel:
        model = "lfm3:latest"

        def chat(self, _messages):
            raise AssertionError("last-line removal must not require model inference")

    loop = AgentLoop(NoModel(), Settings(max_iterations=2))
    task = "quero que voce apague a ultima linha do arquivo loucura.py"
    state = TaskState(task, str(tmp_path))
    state.transition(TaskStatus.RUNNING, reason="Test starts with an approved task.")
    plan = loop._create_plan(tmp_path, task, state)

    assert plan is not None and plan.deterministic_operation is not None
    assert plan.deterministic_operation["kind"] == "remove_line"

    result = loop.execute_approved_plan(tmp_path, task, plan, state)

    assert result.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == 'print("first")\n'
    assert any(
        event.event_type == "deterministic_microtask_started"
        and event.data.get("model_inference_required") is False
        for event in result.events
    )


def test_deterministic_remove_last_duplicate_line_uses_approved_position(tmp_path: Path):
    original = 'print("same")\nprint("same")\n'
    target = tmp_path / "loucura.py"
    target.write_text(original, encoding="utf-8")

    class NoModel:
        model = "lfm3:latest"

        def chat(self, _messages):
            raise AssertionError("last-line removal must not require model inference")

    loop = AgentLoop(NoModel(), Settings(max_iterations=2))
    task = "apague a última linha do arquivo loucura.py"
    state = TaskState(task, str(tmp_path))
    state.transition(TaskStatus.RUNNING, reason="Test starts with an approved task.")
    plan = loop._create_plan(tmp_path, task, state)

    assert plan is not None and plan.deterministic_operation is not None
    result = loop.execute_approved_plan(tmp_path, task, plan, state)

    assert result.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == 'print("same")\n'


def test_simple_append_request_completes_and_reports_readback_without_model(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("# arquivo de teste\n", encoding="utf-8")

    class NoModel:
        model = "lfm3:latest"

        def chat(self, _messages):
            raise AssertionError("A literal one-line append should not need model inference")

    loop = AgentLoop(NoModel(), Settings(max_iterations=1))
    task = 'coloque o comando printo("kaka") dentro do arquivo loucura.py'
    state = loop.run(tmp_path, task, approval_callback=lambda _plan: True)

    assert state.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == '# arquivo de teste\nprinto("kaka")\n'
    completed = next(event for event in state.events if event.event_type == "deterministic_microtask_completed")
    assert completed.data["operation"] == "append_line"
    assert completed.data["readback_verified"] is True
    assert completed.data["model_inference_used"] is False



def test_calculator_single_file_plan_is_not_mistaken_for_deterministic_microtask(tmp_path: Path):
    from kardecagent.agent.adaptive_intelligence import AdaptiveIntelligenceEngine

    task = "basicamente criar uma calculadora em python e colocar dentro do arquivo loucura.py"
    plan = _deterministic_simple_file_plan(task)

    assert plan is not None
    assert plan.deterministic_operation is None
    assessment = AdaptiveIntelligenceEngine().assess(
        task,
        plan_steps=plan.steps,
        project_file_count=1,
    )
    assert assessment.recommend_decomposition is True


def test_true_literal_single_file_operation_remains_deterministic(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("print('antes')\n", encoding="utf-8")
    task = 'adicione dentro do arquivo loucura.py o comando print("kardec")'
    plan = _deterministic_simple_file_plan(task)

    assert plan is not None
    operation = _deterministic_literal_append_operation(tmp_path, task, "loucura.py")
    assert operation is not None
    assert operation["kind"] == "append_line"
