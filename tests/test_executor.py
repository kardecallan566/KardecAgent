from pathlib import Path

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.state import TaskState, TaskStatus
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse




import pytest

from kardecagent.agent.executor import AgentExecutor


@pytest.fixture(autouse=True)
def _stub_independent_reviewer_for_execution_fixtures(monkeypatch):
    """Keep deterministic execution tests independent from reviewer prompt calls.

    The reviewer contract and failure modes are covered in test_independent_review.py.
    These modules focus on execution behavior and use scripted implementer responses.
    """
    monkeypatch.setattr(
        AgentExecutor,
        "_independent_review",
        lambda self, root, task, plan, state, verification, allowed_scope: {
            "status": "pass",
            "summary": "Deterministic reviewer fixture approved the verified test artifact.",
            "findings": [],
        },
    )


class FakeLLM:
    def __init__(self, responses: list[str]) -> None:
        self.responses = iter(responses)

    def chat(self, messages: list[dict]) -> LLMResponse:
        return LLMResponse(next(self.responses), {})


def make_state(tmp_path: Path) -> TaskState:
    return TaskState("subtask", str(tmp_path))


def test_execute_approved_plan_does_not_request_approval(tmp_path: Path):
    (tmp_path / "index.html").write_text(
        "<!doctype html><html lang='pt-BR'><head>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Site</title></head><body>OK</body></html>",
        encoding="utf-8",
    )
    llm = FakeLLM([
        '{"tool":"run_checks","arguments":{"kind":"validate"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Static HTML validation passed."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["verified"]}}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=3))
    plan = ExecutionPlan("Approved", ["Validate"], ["validator"], [], ["verified"])
    state = make_state(tmp_path)

    result = loop.execute_approved_plan(tmp_path, "parent", plan, state)

    assert result.status.value == "completed"
    assert not any(e.event_type == "plan_approval" for e in result.events)


def test_subtask_scope_blocks_write_outside_scope(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    llm = FakeLLM([
        '{"tool":"write_file","arguments":{"path":"outside.txt","content":"blocked"},"plan_step":1}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=1))
    plan = ExecutionPlan("Scoped", ["Implement"], ["checks"], [], ["done"])
    state = make_state(tmp_path)

    result = loop.execute_approved_plan(
        tmp_path, "parent", plan, state, allowed_scope=("src",), allow_plan_changes=False
    )

    assert result.status.value == "failed"
    assert any(e.event_type == "retry_decision" and e.data.get("allowed") is False for e in result.events)
    assert not (tmp_path / "outside.txt").exists()
    assert any(e.event_type == "tool_error" and "scope violation" in e.message for e in result.events)


def test_dependency_install_commands_are_blocked_by_default(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call

    loop = AgentLoop(FakeLLM([]), Settings())
    for command in ("pip install requests", "npm install", "uv add httpx", "cargo add serde"):
        action = parse_tool_call(json.dumps({
            "tool": "run_command", "arguments": {"command": command}, "plan_step": 1
        }))
        try:
            loop.executor._execute_tool(tmp_path, action, None)
        except PermissionError as exc:
            assert "explicit user authorization" in str(exc)
        else:
            raise AssertionError(f"dependency installation was not blocked: {command}")


def test_non_install_commands_are_not_blocked(tmp_path: Path):
    assert not AgentLoop(FakeLLM([]), Settings()).executor._is_dependency_install_command("pytest -q")
    assert not AgentLoop(FakeLLM([]), Settings()).executor._is_dependency_install_command("npm test")


def test_run_command_detects_new_file_outside_scope(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call

    (tmp_path / "inside").mkdir()
    llm = FakeLLM([])
    loop = AgentLoop(llm, Settings())
    plan = ExecutionPlan("Scoped", ["Command"], ["checks"], [], ["done"])
    state = make_state(tmp_path)
    action = parse_tool_call(
        json.dumps({
            "tool": "run_command",
            "arguments": {"command": "python -c \"open('outside.txt', 'w').write('x')\""},
            "plan_step": 1,
        })
    )
    try:
        loop.executor._execute_tool(tmp_path, action, ("inside",))
    except ValueError as exc:
        assert "scope violation" in str(exc)
    else:
        raise AssertionError("expected scope violation")
    assert not (tmp_path / "outside.txt").exists()


def test_run_command_detects_change_to_preexisting_dirty_file(tmp_path: Path):
    import json
    import subprocess
    from kardecagent.agent.tools_schema import parse_tool_call
    (tmp_path / "inside").mkdir()
    (tmp_path / "outside.txt").write_text("before", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-m", "fixture"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "outside.txt").write_text("already dirty", encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings())
    action = parse_tool_call(
        json.dumps({
            "tool": "run_command",
            "arguments": {"command": "python -c \"open('outside.txt', 'w').write('changed')\""},
            "plan_step": 1,
        })
    )
    try:
        loop.executor._execute_tool(tmp_path, action, ("inside",))
    except ValueError as exc:
        assert "scope violation" in str(exc)
    else:
        raise AssertionError("expected scope violation")
    assert (tmp_path / "outside.txt").read_text(encoding="utf-8") == "already dirty"


def test_mutation_records_integrity_fingerprints(tmp_path: Path):
    llm = FakeLLM([])
    loop = AgentLoop(llm, Settings())
    plan = ExecutionPlan("Audit", ["Implement"], ["checks"], [], ["done"])
    state = make_state(tmp_path)
    from kardecagent.agent.tools_schema import parse_tool_call
    action = parse_tool_call(
        '{"tool":"write_file","arguments":{"path":"inside.txt","content":"after"},"plan_step":1}'
    )

    loop.executor._execute_tool(tmp_path, action, ("inside.txt",), state)

    changes = [e for e in state.events if e.event_type == "integrity_change"]
    assert len(changes) == 1
    record = changes[0].data["changes"][0]
    assert record["path"] == "inside.txt"
    assert record["sha256_before"] is None
    assert len(record["sha256_after"]) == 64
    assert record["tool"] == "write_file"
    assert record["plan_step"] == 1
    assert record["subtask"] is True
    assert record["subtask_id"] is None
    assert changes[0].timestamp


def test_audited_operation_can_be_rolled_back(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings())
    plan = ExecutionPlan("Audit", ["Implement"], ["checks"], [], ["done"])
    state = make_state(tmp_path)
    from kardecagent.agent.tools_schema import parse_tool_call
    action = parse_tool_call(
        '{"tool":"write_file","arguments":{"path":"inside.txt","content":"after"},"plan_step":1}'
    )
    loop.executor._execute_tool(tmp_path, action, ("inside.txt",), state)
    loop.executor.rollback_operation(tmp_path, state, 0)
    assert not (tmp_path / "inside.txt").exists()
    assert any(e.event_type == "integrity_rollback" for e in state.events)


def test_audited_rollback_refuses_concurrent_modification(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings())
    state = make_state(tmp_path)
    from kardecagent.agent.tools_schema import parse_tool_call
    action = parse_tool_call(
        '{"tool":"write_file","arguments":{"path":"inside.txt","content":"after"},"plan_step":1}'
    )
    loop.executor._execute_tool(tmp_path, action, ("inside.txt",), state)
    (tmp_path / "inside.txt").write_text("changed-after-audit", encoding="utf-8")
    try:
        loop.executor.rollback_operation(tmp_path, state, 0)
    except RuntimeError as exc:
        assert "rollback conflict" in str(exc)
    else:
        raise AssertionError("expected rollback conflict")


def test_finish_rejects_missing_criterion_evidence_before_accepting_complete_evidence(tmp_path: Path):
    (tmp_path / "index.html").write_text(
        "<!doctype html><html lang='pt-BR'><head>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Site</title></head><body>OK</body></html>",
        encoding="utf-8",
    )
    llm = FakeLLM([
        '{"tool":"run_checks","arguments":{"kind":"validate"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Static HTML validation passed."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":'
        '[{"criterion":"Page validates","evidence":"validator passed"}]}}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":'
        '[{"criterion":"Page validates","evidence":"validator passed"},'
        '{"criterion":"Mobile viewport exists","evidence":"viewport meta tag is present"}]}}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=4))
    plan = ExecutionPlan(
        "Approved",
        ["Validate"],
        ["validator"],
        [],
        ["Page validates", "Mobile viewport exists"],
    )
    result = loop.execute_approved_plan(tmp_path, "parent", plan, make_state(tmp_path))

    assert result.status.value == "completed"
    rejected = [event for event in result.events if event.event_type == "completion_criteria_failed"]
    assert len(rejected) == 1
    assert rejected[0].data["missing"] == ["Mobile viewport exists"]
    completed = next(event for event in result.events if event.event_type == "completed")
    assert len(completed.data["criteria_evidence"]) == 2


def test_verify_includes_structured_check_summary_without_rerunning_checks(tmp_path: Path, monkeypatch):
    loop = AgentLoop(FakeLLM([]), Settings())
    results = iter([
        {"kind": "test", "available": True, "passed": True, "summary": "3 passed"},
        {"kind": "typecheck", "available": False},
        {"kind": "lint", "available": True, "passed": False, "summary": "lint errors"},
        {"kind": "build", "available": False},
        {"kind": "validate", "available": False},
    ])
    monkeypatch.setattr(loop.executor, "_run_check", lambda root, kind: next(results))

    report = loop.executor.verify(tmp_path)

    assert not report["verified"]
    assert report["summary"] == {
        "verified": False,
        "total": 5,
        "available": 2,
        "passed": 1,
        "failed": 1,
        "skipped": 3,
    }
    assert [check["status"] for check in report["checks"]] == [
        "passed", "skipped", "failed", "skipped", "skipped"
    ]


def test_agent_file_tools_create_directory_append_and_replace(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call
    loop = AgentLoop(FakeLLM([]), Settings())
    state = make_state(tmp_path)
    actions = [
        parse_tool_call(json.dumps({"tool":"create_directory","arguments":{"path":"src/new"},"plan_step":1})),
        parse_tool_call(json.dumps({"tool":"append_file","arguments":{"path":"src/new/loucura.py","content":"print(1,2)\n"},"plan_step":1})),
        parse_tool_call(json.dumps({"tool":"replace_in_file","arguments":{"path":"src/new/loucura.py","find":"print(1,2)","replace":"print(3,4)"},"plan_step":1})),
    ]
    for action in actions:
        loop.executor._execute_tool(tmp_path, action, None, state)
    assert (tmp_path / "src/new/loucura.py").read_text(encoding="utf-8") == "print(3,4)\n"


def test_agent_file_tools_respect_subtask_scope(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call
    loop = AgentLoop(FakeLLM([]), Settings())
    action = parse_tool_call(json.dumps({"tool":"create_directory","arguments":{"path":"outside"},"plan_step":1}))
    try:
        loop.executor._execute_tool(tmp_path, action, ("src",))
    except ValueError as exc:
        assert "scope violation" in str(exc)
    else:
        raise AssertionError("expected scope violation")
    assert not (tmp_path / "outside").exists()


def test_agent_appends_requested_line_to_existing_file(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call

    target = tmp_path / "loucura.py"
    target.write_text("print('inicio')\n", encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings())
    state = make_state(tmp_path)
    action = parse_tool_call(json.dumps({
        "tool": "append_file",
        "arguments": {"path": "loucura.py", "content": "print(1,2)\n"},
        "plan_step": 1,
    }))

    result = loop.executor._execute_tool(tmp_path, action, None, state)

    assert json.loads(result)["ok"] is True
    assert target.read_text(encoding="utf-8") == "print('inicio')\nprint(1,2)\n"


def test_git_shell_mutations_are_detected_and_redacted(tmp_path: Path):
    executor = AgentLoop(FakeLLM([]), Settings()).executor
    assert executor._contains_git_mutation_command("git push origin main")
    assert executor._contains_git_mutation_command("git -C repo pull --ff-only origin main")
    assert executor._contains_git_mutation_command("npm test && gh pr merge 12 --squash")
    assert not executor._contains_git_mutation_command("git status && git log -5")
    redacted = executor._redact_git_command("git push https://token123@github.com/org/repo")
    assert "token123" not in redacted
    assert "[REDACTED]" in redacted


def test_git_mutation_requires_separate_explicit_approval(tmp_path: Path):
    import subprocess

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("initial\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=tmp_path, check=True, capture_output=True)

    class StaticLLM:
        def chat(self, messages):
            return LLMResponse('{"tool":"git_create_branch","arguments":{"branch":"feature/approval"},"plan_step":1}', {})

    loop = AgentLoop(StaticLLM(), Settings(max_iterations=2))
    plan = ExecutionPlan("Git change", ["Create a branch"], ["verify branch"], [], ["branch created"])
    result = loop.execute_approved_plan(tmp_path, "create branch", plan, make_state(tmp_path))

    assert result.status.value == "max_iterations"
    assert any(event.event_type == "git_approval_denied" for event in result.events)
    assert not subprocess.run(["git", "branch", "--list", "feature/approval"], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout.strip()


def test_git_mutation_executes_only_after_high_risk_approval(tmp_path: Path):
    import subprocess

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("initial\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=tmp_path, check=True, capture_output=True)

    class StaticLLM:
        def chat(self, messages):
            return LLMResponse('{"tool":"git_create_branch","arguments":{"branch":"feature/approved"},"plan_step":1}', {})

    loop = AgentLoop(StaticLLM(), Settings(max_iterations=2))
    plan = ExecutionPlan("Git change", ["Create a branch"], ["verify branch"], [], ["branch created"])
    approvals = []
    result = loop.execute_approved_plan(
        tmp_path, "create branch", plan, make_state(tmp_path),
        high_risk_approval_callback=lambda proposed: approvals.append(proposed) or True,
    )

    assert result.status.value == "failed"
    assert any(event.event_type == "plan_execution_stalled" for event in result.events)
    assert approvals and approvals[0].security_level == "high_risk"
    assert any(event.event_type == "git_approval_granted" for event in result.events)
    assert "feature/approved" in subprocess.run(
        ["git", "branch", "--list"], cwd=tmp_path, check=True, capture_output=True, text=True
    ).stdout


def test_shell_git_mutations_cannot_bypass_approval_or_destructive_guards():
    executor = AgentLoop(FakeLLM([]), Settings()).executor
    assert executor._contains_git_mutation_command("python -c \"import subprocess; subprocess.run(['git','push'])\"")
    assert executor._contains_git_mutation_command("git add src/app.py")
    assert executor._contains_git_mutation_command("gh pr create --title feature")
    assert executor._is_forbidden_git_command("git push --force-with-lease origin main")
    assert executor._is_forbidden_git_command("git reset --hard HEAD~1")
    assert executor._is_forbidden_git_command("git checkout -- .")
    assert not executor._is_forbidden_git_command("git pull --ff-only origin main")



def test_model_request_failure_is_journaled_and_task_is_terminal(tmp_path: Path):
    class FailingLLM:
        model = "fixture-model"

        def chat(self, messages):
            raise TimeoutError("model request timed out")

    loop = AgentLoop(FailingLLM(), Settings(max_iterations=2, llm_timeout_seconds=17))
    plan = ExecutionPlan("Approved", ["Inspect"], ["checks"], [], ["done"])
    state = make_state(tmp_path)
    state.transition(TaskStatus.RUNNING)
    persisted = []

    result = loop.executor.execute(
        tmp_path,
        "inspect",
        plan,
        state,
        persistence_callback=lambda current, current_plan: persisted.append(
            (current.status.value, current.events[-1].event_type)
        ),
    )

    assert result.status is TaskStatus.FAILED
    started = next(event for event in result.events if event.event_type == "model_request_started")
    failed = next(event for event in result.events if event.event_type == "model_request_failed")
    assert started.data["model"] == "fixture-model"
    assert started.data["timeout_seconds"] == 17
    assert failed.data["error"] == "TimeoutError: model request timed out"
    assert failed.data["duration_seconds"] >= 0
    assert ("running", "model_request_started") in persisted
    assert any(status == "failed" for status, _event in persisted)
    assert not any(event.event_type == "model_response" for event in result.events)



def test_executor_stops_repeated_future_step_actions_instead_of_burning_iterations(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KARDECAGENT_STRICT_STEPS", "1")
    llm = FakeLLM([
        '{"tool":"write_file","arguments":{"path":"teste.py","content":"for i in range(11):\n    print(i)"},"plan_step":2}',
        '{"tool":"create_directory","arguments":{"path":"./"},"plan_step":1}',
        '{"tool":"write_file","arguments":{"path":"teste.py","content":"for i in range(11):\n    print(i)"},"plan_step":2}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=20))
    plan = ExecutionPlan(
        "Create a counter",
        ["Inspect the project manifest before creating the counter", "Create teste.py if missing", "Write a counter from 0 to 10"],
        ["Read back teste.py"],
        [],
        ["teste.py contains a counter from 0 to 10"],
    )

    result = loop.execute_approved_plan(tmp_path, "create counter", plan, make_state(tmp_path))

    assert result.status is TaskStatus.FAILED
    assert not (tmp_path / "teste.py").exists()
    assert sum(event.event_type == "iteration_started" for event in result.events) == 3
    assert any(event.event_type == "repeated_future_step_action_blocked" for event in result.events)
    stalled = next(event for event in result.events if event.event_type == "plan_execution_stalled")
    assert stalled.data["active_step"] == 1
    assert stalled.data["consecutive_no_progress"] == 1
    assert any(event.event_type == "plan_scope_violation" for event in result.events)
    assert any(event.event_type == "execution_no_progress" for event in result.events)


def test_create_directory_reports_existing_directory_as_noop(tmp_path: Path):
    loop = AgentLoop(FakeLLM([]), Settings())
    action = __import__("kardecagent.agent.tools_schema", fromlist=["parse_tool_call"]).parse_tool_call(
        '{"tool":"create_directory","arguments":{"path":"./"},"plan_step":1}'
    )

    result = loop.executor._execute_tool(tmp_path, action, None)

    import json
    payload = json.loads(result)
    assert payload["created"] is False
    assert payload["changed"] is False



def test_executor_advances_only_after_explicit_step_completion(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='counter-fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_example.py").write_text(
        "def test_example():\n    assert True\n",
        encoding="utf-8",
    )
    llm = FakeLLM([
        '{"tool":"read_file","arguments":{"path":"pyproject.toml"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Inspected the project manifest and confirmed its project metadata before creating the counter."},"plan_step":1}',
        '{"tool":"write_file","arguments":{"path":"teste.py","content":"# counter placeholder\\n"},"plan_step":2}',
        '{"tool":"complete_step","arguments":{"step":2,"evidence":"Created teste.py and verified it exists."},"plan_step":2}',
        '{"tool":"append_file","arguments":{"path":"teste.py","content":"for i in range(11):\n    print(i)\n"},"plan_step":3}',
        '{"tool":"complete_step","arguments":{"step":3,"evidence":"Read back the file and confirmed the loop prints values 0 through 10."},"plan_step":3}',
        '{"tool":"finish","arguments":{"reason":"Counter file created and verified.","criteria_evidence":[{"criterion":"teste.py contains a counter from 0 to 10","evidence":"Read-back confirms range(11) and print(i)."}]}}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=10))
    plan = ExecutionPlan(
        "Create a counter",
        ["Inspect the project manifest before creating the counter", "Create teste.py if missing", "Write a counter from 0 to 10"],
        ["Read back teste.py"],
        [],
        ["teste.py contains a counter from 0 to 10"],
    )

    result = loop.execute_approved_plan(tmp_path, "create counter", plan, make_state(tmp_path))

    assert result.status is TaskStatus.COMPLETED, [
        (event.event_type, event.data)
        for event in result.events
        if event.event_type in {
            "semantic_step_evidence", "semantic_step_completion_rejected",
            "artifact_verification", "artifact_verification_failed",
            "integrity_change", "plan_scope_violation", "tool_result", "tool_error",
        }
    ]
    assert (tmp_path / "teste.py").read_text(encoding="utf-8") == "# counter placeholder\nfor i in range(11):\n    print(i)\n"
    assert [event.data["step"] for event in result.events if event.event_type == "plan_step_completed"] == [1, 2, 3]



def test_executor_escalates_after_repeated_invalid_tool_protocol_with_approval(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='escalation-fixture'\nversion='0.1.0'\n",
        encoding="utf-8",
    )
    (tmp_path / "test_example.py").write_text(
        "def test_example():\n    assert True\n",
        encoding="utf-8",
    )
    from kardecagent.llm.client import LLMResponse
    from kardecagent.llm.router import EscalatingLLMClient

    class SequenceClient:
        def __init__(self, model, responses):
            self.model = model
            self.responses = iter(responses)
            self.calls = 0

        def chat(self, messages, *, temperature=0.2):
            self.calls += 1
            return LLMResponse(next(self.responses), {"model": self.model})

    weak = SequenceClient("small-coder", ["not-json", "not-json"])
    strong = SequenceClient("strong-coder", [
        '{"tool":"read_file","arguments":{"path":"pyproject.toml"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Inspected the project manifest and test fixture before proceeding."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":[{"criterion":"done","evidence":"verified"}]}}',
    ])
    approvals = []
    llm = EscalatingLLMClient(weak, [strong])
    llm.set_approval_callback(lambda request: approvals.append(request) or True)
    loop = AgentLoop(llm, Settings(max_iterations=6))
    plan = ExecutionPlan("Small task", ["Inspect and finish"], ["checks"], [], ["done"])

    result = loop.execute_approved_plan(tmp_path, "small task", plan, make_state(tmp_path))

    assert result.status is TaskStatus.COMPLETED, [(e.event_type, e.data.get("verification")) for e in result.events if e.event_type in {"verification", "verification_failed"}]
    assert len(approvals) == 1
    assert approvals[0].current_model == "small-coder"
    assert approvals[0].target_model == "strong-coder"
    assert any(event.event_type == "model_switch_approved" for event in result.events)
    assert any(event.event_type == "model_escalated" for event in result.events)



def test_subtask_defers_global_verification_until_parent_integration(tmp_path: Path):
    llm = FakeLLM([
        '{"tool":"write_file","arguments":{"path":"component.py","content":"VALUE = 1\\n"},"plan_step":1}',
        '{"tool":"read_file","arguments":{"path":"component.py"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Created component.py and read it back to confirm VALUE = 1."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"component ready","criteria_evidence":[{"criterion":"component exists","evidence":"component.py exists and its contents were read back"}]}}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=4))
    plan = ExecutionPlan(
        "Implement component.py",
        ["Implement component.py"],
        ["Run full project tests"],
        [],
        ["component exists"],
    )

    result = loop.execute_approved_plan(
        tmp_path,
        "implement component",
        plan,
        make_state(tmp_path),
        context={"subtask": {"id": "component"}},
    )

    assert result.status is TaskStatus.COMPLETED
    assert any(event.event_type == "verification_deferred" for event in result.events)
    assert not any(event.event_type == "verification" for event in result.events)



def test_finish_rejects_tampered_artifact_then_allows_verified_repair(tmp_path: Path):
    page = (
        "<!doctype html><html lang='pt-BR'><head>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Verified page</title></head><body>Expected</body></html>"
    )
    target = tmp_path / "index.html"

    class TamperingLLM:
        def __init__(self):
            self.responses = iter([
                '{"tool":"write_file","arguments":{"path":"index.html","content":' + __import__("json").dumps(page) + '},"plan_step":1}',
                '{"tool":"complete_step","arguments":{"step":1,"evidence":"Page created."},"plan_step":1}',
                '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":[{"criterion":"Page contains expected content","evidence":"Read back index.html."}]}}',
                '{"tool":"read_file","arguments":{"path":"index.html"},"plan_step":1}',
                '{"tool":"write_file","arguments":{"path":"index.html","content":' + __import__("json").dumps(page) + '},"plan_step":1}',
                '{"tool":"finish","arguments":{"reason":"repaired and verified","criteria_evidence":[{"criterion":"Page contains expected content","evidence":"Read back index.html after repair."}]}}',
            ])
            self.calls = 0

        def chat(self, messages):
            self.calls += 1
            if self.calls == 3:
                target.write_text("tampered outside the agent", encoding="utf-8")
            return LLMResponse(next(self.responses), {})

    loop = AgentLoop(TamperingLLM(), Settings(max_iterations=8))
    plan = ExecutionPlan(
        "Create a verified page",
        ["Create index.html"],
        ["Validate project"],
        [],
        ["Page contains expected content"],
    )

    result = loop.execute_approved_plan(tmp_path, "create page", plan, make_state(tmp_path))

    assert result.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == page
    assert any(event.event_type == "artifact_verification_failed" for event in result.events)
    assert any(
        event.event_type == "artifact_verification"
        and event.data["verification"]["verified"]
        for event in result.events
    )


def test_complete_step_rejects_artifact_that_changed_after_write(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call

    loop = AgentLoop(FakeLLM([]), Settings())
    state = make_state(tmp_path)
    action = parse_tool_call(json.dumps({
        "tool": "write_file",
        "arguments": {"path": "result.txt", "content": "expected"},
        "plan_step": 1,
    }))
    loop.executor._execute_tool(tmp_path, action, None, state)
    (tmp_path / "result.txt").write_text("changed by another process", encoding="utf-8")

    report = loop.executor._verify_artifacts(tmp_path, state, plan_step=1)

    assert report["verified"] is False
    assert report["files"][0]["status"] == "mismatch"



def test_complete_step_requires_disk_verification_and_repairs_mismatch(tmp_path: Path):
    target = tmp_path / "artifact.txt"

    class TamperingLLM:
        def __init__(self):
            self.responses = iter([
                '{"tool":"write_file","arguments":{"path":"artifact.txt","content":"expected"},"plan_step":1}',
                '{"tool":"complete_step","arguments":{"step":1,"evidence":"created"},"plan_step":1}',
                '{"tool":"read_file","arguments":{"path":"artifact.txt"},"plan_step":1}',
                '{"tool":"write_file","arguments":{"path":"artifact.txt","content":"expected"},"plan_step":1}',
                '{"tool":"read_file","arguments":{"path":"artifact.txt"},"plan_step":1}',
                '{"tool":"complete_step","arguments":{"step":1,"evidence":"re-read after repair"},"plan_step":1}',
                '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":[{"criterion":"artifact exists","evidence":"disk fingerprint verified"}]}}',
            ])
            self.calls = 0

        def chat(self, messages):
            self.calls += 1
            if self.calls == 2:
                target.write_text("external edit", encoding="utf-8")
            return LLMResponse(next(self.responses), {})

    loop = AgentLoop(TamperingLLM(), Settings(max_iterations=8))
    plan = ExecutionPlan("Create artifact.txt", ["Create artifact.txt"], ["Check artifact.txt"], [], ["artifact exists"])

    result = loop.execute_approved_plan(
        tmp_path, "create artifact", plan, make_state(tmp_path),
        context={"subtask": {"id": "artifact-verification-test"}},
    )

    assert result.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == "expected"
    assert sum(event.event_type == "plan_step_completed" for event in result.events) == 1
    assert any(event.event_type == "artifact_verification_failed" for event in result.events)
    assert any(event.event_type == "artifact_verification" and event.data["verification"]["verified"]
               for event in result.events)



def test_write_file_does_not_overwrite_changes_since_agent_read(tmp_path: Path):
    target = tmp_path / "shared.txt"
    target.write_text("initial", encoding="utf-8")

    class ConcurrentLLM:
        def __init__(self):
            self.responses = iter([
                '{"tool":"read_file","arguments":{"path":"shared.txt"},"plan_step":1}',
                '{"tool":"write_file","arguments":{"path":"shared.txt","content":"agent version"},"plan_step":1}',
            ])
            self.calls = 0

        def chat(self, messages):
            self.calls += 1
            if self.calls == 2:
                target.write_text("user's newer version", encoding="utf-8")
            return LLMResponse(next(self.responses), {})

    loop = AgentLoop(ConcurrentLLM(), Settings(max_iterations=2))
    plan = ExecutionPlan("Update shared.txt", ["Update shared.txt"], ["Read back shared.txt"], [], ["file updated"])

    result = loop.execute_approved_plan(
        tmp_path, "update shared file", plan, make_state(tmp_path),
        context={"subtask": {"id": "concurrent-write-test"}},
    )

    assert result.status is TaskStatus.MAX_ITERATIONS
    assert target.read_text(encoding="utf-8") == "user's newer version"
    assert any(
        event.event_type == "tool_error" and "changed concurrently" in event.message
        for event in result.events
    )


def test_agent_executes_full_existing_file_replacement_and_reads_back(tmp_path: Path):
    """Regression for the user-visible failure: explain/edit guidance is not a file mutation."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname = \"file-edit-fixture\"\nversion = \"0.1.0\"\n", encoding="utf-8")
    (tmp_path / "test_example.py").write_text("def test_example():\n    assert True\n", encoding="utf-8")
    original = "a = 5 + 5\nprint(a)\n"
    calculator = (
        "def calculadora(num1, num2, operacao):\n"
        "    if operacao == '+':\n"
        "        return num1 + num2\n"
        "    elif operacao == '-':\n"
        "        return num1 - num2\n"
        "    elif operacao == '*':\n"
        "        return num1 * num2\n"
        "    elif operacao == '/':\n"
        "        if num2 == 0:\n"
        "            return \"Erro: Divisão por zero\"\n"
        "        return num1 / num2\n"
        "    return \"Erro: Operação inválida\"\n"
        "\n"
        "num1 = float(input(\"Digite o primeiro número: \"))\n"
        "num2 = float(input(\"Digite o segundo número: \"))\n"
        "operacao = input(\"Digite a operação (+, -, *, /): \")\n"
        "print(\"O resultado é:\", calculadora(num1, num2, operacao))\n"
    )
    target = tmp_path / "loucura.py"
    target.write_text(original, encoding="utf-8")
    llm = FakeLLM([
        '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":1}',
        '{"tool":"write_file","arguments":{"path":"loucura.py","content":' + __import__("json").dumps(calculator, ensure_ascii=False) + '},"plan_step":1}',
        '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Read-back exactly matches the requested calculator implementation."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"File replacement completed and verified","criteria_evidence":[{"criterion":"loucura.py contains the calculator implementation","evidence":"The file was re-read from disk and matches the requested content."}]}}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=5))
    plan = ExecutionPlan(
        "Replace loucura.py with a simple two-number calculator",
        ["Inspect and replace loucura.py with the calculator, then read it back"],
        ["Read back loucura.py and verify the saved content"],
        [],
        ["loucura.py contains the calculator implementation"],
    )

    result = loop.execute_approved_plan(tmp_path, "Replace the code in loucura.py with the calculator", plan, make_state(tmp_path))

    assert result.status is TaskStatus.COMPLETED, next((e.data.get("verification") for e in result.events if e.event_type == "verification"), [(e.event_type, e.message) for e in result.events[-10:]])
    assert target.read_text(encoding="utf-8") == calculator
    assert any(event.event_type == "tool_result" and event.data.get("tool") == "write_file" for event in result.events)
    assert any(event.event_type == "tool_result" and event.data.get("tool") == "read_file" for event in result.events)


def test_invalid_tool_protocol_cannot_cycle_through_multiple_models(tmp_path: Path):
    from kardecagent.llm.client import LLMResponse
    from kardecagent.llm.router import EscalatingLLMClient

    class SequenceClient:
        def __init__(self, model):
            self.model = model

        def chat(self, messages, *, temperature=0.2):
            return LLMResponse("This is a prose response, not a tool call.", {"model": self.model})

    weak = SequenceClient("small-model")
    alternative = SequenceClient("alternative-model")
    approvals = []
    llm = EscalatingLLMClient(weak, [alternative])
    llm.set_approval_callback(lambda request: approvals.append(request) or True)
    loop = AgentLoop(llm, Settings(max_iterations=8))
    plan = ExecutionPlan("Edit a file", ["Inspect and edit the file"], ["Read back the result"], [], ["file is updated"])

    result = loop.execute_approved_plan(tmp_path, "replace the file content", plan, make_state(tmp_path))

    assert result.status is TaskStatus.FAILED, [(e.event_type, e.message, e.data) for e in result.events]
    assert len(approvals) == 1
    assert any(event.event_type == "model_escalation_suppressed" for event in result.events)
    assert any(event.event_type == "model_protocol_stalled" for event in result.events)


def test_executor_uses_native_tool_calling_for_file_replacement(tmp_path: Path):
    import json
    from kardecagent.llm.client import LLMResponse
    (tmp_path / "pyproject.toml").write_text("[project]\nname = \"native-file-edit-fixture\"\nversion = \"0.1.0\"\n", encoding="utf-8")
    (tmp_path / "test_smoke.py").write_text("def test_project_smoke():\n    assert True\n", encoding="utf-8")
    target = tmp_path / "loucura.py"
    target.write_text("a = 5 + 5\nprint(a)\n", encoding="utf-8")
    calculator = "def calculadora(a, b):\n    return a + b\n"
    actions = [
        ("read_file", {"path": "loucura.py", "plan_step": 1}),
        ("write_file", {"path": "loucura.py", "content": calculator, "plan_step": 1}),
        ("read_file", {"path": "loucura.py", "plan_step": 1}),
        ("complete_step", {"step": 1, "evidence": "Read-back verified", "plan_step": 1}),
        ("finish", {"reason": "Saved and verified", "criteria_evidence": [{"criterion": "calculator saved", "evidence": "Read-back matched"}]})
    ]
    class NativeFakeLLM:
        model = "native-tools-fixture"
        def __init__(self):
            self.calls = 0
        def chat_with_tools(self, messages, tools, *, temperature=0.2):
            assert any(item["function"]["name"] == "write_file" for item in tools)
            name, arguments = actions[self.calls]
            self.calls += 1
            args = dict(arguments)
            step = args.pop("plan_step", None)
            payload = {"tool": name, "arguments": args}
            if step is not None:
                payload["plan_step"] = step
            return LLMResponse(json.dumps(payload), {})
        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("executor should use native tool calling")
    llm = NativeFakeLLM()
    loop = AgentLoop(llm, Settings(max_iterations=5))
    plan = ExecutionPlan("Replace file", ["Implement calculator by replacing loucura.py"], ["Read back saved file"], [], ["calculator saved"])
    result = loop.execute_approved_plan(tmp_path, "replace loucura.py with calculator", plan, make_state(tmp_path))
    assert result.status is TaskStatus.COMPLETED, [(e.event_type, e.message, e.data.get("error"), e.data.get("tool")) for e in result.events[-20:]]
    assert target.read_text(encoding="utf-8") == calculator
    assert llm.calls == 5


def test_file_mutation_records_bounded_unified_diff_and_verification_metadata(tmp_path: Path):
    import json
    from kardecagent.agent.tools_schema import parse_tool_call

    target = tmp_path / "sample.py"
    target.write_text("value = 1\n", encoding="utf-8")
    loop = AgentLoop(FakeLLM([]), Settings())
    state = make_state(tmp_path)
    action = parse_tool_call(json.dumps({
        "tool": "write_file",
        "arguments": {"path": "sample.py", "content": "value = 2\n"},
        "plan_step": 1,
    }))

    loop.executor._execute_tool(tmp_path, action, None, state)

    event = next(event for event in state.events if event.event_type == "file_change")
    change = event.data["files"][0]
    assert change["path"] == "sample.py"
    assert change["operation"] == "write_file"
    assert change["status"] == "verified"
    assert change["change_kind"] == "modified"
    assert change["sha256_before"] != change["sha256_after"]
    assert "-value = 1" in change["diff"]
    assert "+value = 2" in change["diff"]
    assert change["added_lines"] == 1
    assert change["removed_lines"] == 1
    assert change["diff_truncated"] is False


def test_read_only_inspection_step_can_complete_and_advance(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("a = 5 + 5\\nprint(a)\\n", encoding="utf-8")
    llm = FakeLLM([
        '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"Read loucura.py from disk; it defines a=5+5 and prints a."},"plan_step":1}',
        '{"tool":"finish","arguments":{"reason":"Inspection completed","criteria_evidence":[{"criterion":"The file contents were explained","evidence":"The read_file result was inspected and summarized."}]}}',
    ])
    loop = AgentLoop(llm, Settings(max_iterations=3))
    plan = ExecutionPlan(
        "Inspect loucura.py",
        ["Read and understand loucura.py"],
        ["Confirm the actual file contents"],
        [],
        ["The file contents were explained"],
    )
    result = loop.execute_approved_plan(
        tmp_path, "Tell me what is inside loucura.py", plan, make_state(tmp_path),
        context={"subtask": {"id": "read-only-inspection-step"}},
    )
    assert result.status is TaskStatus.COMPLETED, [
        (event.event_type, event.message, event.data) for event in result.events[-12:]
    ]
    assert any(
        event.event_type == "plan_step_completed"
        and event.data.get("step") == 1
        for event in result.events
    )
    assert any(
        event.event_type == "tool_result"
        and event.data.get("tool") == "read_file"
        and event.data.get("plan_step") == 1
        for event in result.events
    )


def test_bound_messages_marks_only_plain_history_as_optional(tmp_path: Path):
    from kardecagent.agent.executor import AgentExecutor
    from kardecagent.agent.plan import PlanTracker

    plan = ExecutionPlan("Inspect project", ["Inspect project files"], [], [], ["Files inspected"])
    state = make_state(tmp_path)
    messages = [
        {"role": "system", "content": "System policy."},
        {"role": "user", "content": "Original task contract."},
        {"role": "assistant", "content": "An older explanatory turn."},
        {"role": "user", "content": '{"tool":"read_file","result":"canonical file evidence"}'},
        {"role": "assistant", "content": '{"tool":"read_file","arguments":{"path":"main.py"}}'},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call-1"}]},
        {"role": "tool", "content": "Tool output must remain canonical."},
        {"role": "user", "content": "Latest user instruction."},
    ]

    bounded = AgentExecutor._bound_messages(messages, state, PlanTracker(plan))

    assert bounded[0] == messages[0]
    assert bounded[1] == messages[1]
    assert bounded[2]["kardecagent_ephemeral"] is True
    assert bounded[2]["kardecagent_context_source"] == "execution_history"
    assert "kardecagent_ephemeral" not in bounded[3]
    assert "kardecagent_ephemeral" not in bounded[4]
    assert "kardecagent_ephemeral" not in bounded[5]
    assert "kardecagent_ephemeral" not in bounded[6]
    assert "kardecagent_ephemeral" not in bounded[7]


def test_bound_messages_preserves_compacted_evidence_summary_as_canonical(tmp_path: Path):
    from kardecagent.agent.executor import AgentExecutor
    from kardecagent.agent.plan import PlanTracker

    plan = ExecutionPlan("Inspect project", ["Inspect project files"], [], [], ["Files inspected"])
    state = make_state(tmp_path)
    state.record("tool_result", "Read the main module.", tool="read_file", result="def main(): pass", plan_step=1)
    messages = [{"role": "system", "content": "System policy."}, {"role": "user", "content": "Original task."}]
    messages.extend(
        {"role": "assistant" if index % 2 == 0 else "user", "content": f"Conversation turn {index}"}
        for index in range(30)
    )

    bounded = AgentExecutor._bound_messages(messages, state, PlanTracker(plan))

    assert len(bounded) == 21
    summary = bounded[2]
    assert summary["kardecagent_canonical"] is True
    assert summary["kardecagent_context_source"] == "execution_evidence"
    assert "recent_evidence" in summary["content"]
    assert "kardecagent_ephemeral" not in summary


def test_executor_stops_before_third_identical_tool_failure(tmp_path: Path):
    action = '{"tool":"read_file","arguments":{"path":"missing.py"},"plan_step":1}'
    llm = FakeLLM([action, action, action])
    loop = AgentLoop(llm, Settings(max_iterations=3))
    plan = ExecutionPlan(
        "Inspect missing file",
        ["Read missing.py and report its contents"],
        [],
        [],
        ["The file inspection result was reported"],
    )

    result = loop.execute_approved_plan(
        tmp_path, "Inspect missing.py", plan, make_state(tmp_path)
    )

    failures = [event for event in result.events if event.event_type == "tool_error"]
    blocked = [event for event in result.events if event.event_type == "tool_retry_blocked"]
    assert result.status is TaskStatus.FAILED
    assert len(failures) == 2
    assert len(blocked) == 1
    assert blocked[0].data["failed_attempts"] == 2


def test_verified_single_file_append_is_reported_complete_if_followup_model_fails(tmp_path: Path):
    import hashlib
    import json

    target = tmp_path / "loucura.py"
    content = '# arquivo de teste\nprinto("kaka")\n'
    target.write_text(content, encoding="utf-8", newline="\n")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    plan = ExecutionPlan(
        "Append one literal line",
        ["Append the requested line", "Read the file back"],
        ["Confirm the requested line exists"],
        completion_criteria=["The requested line is present in loucura.py"],
        impact_analysis={"planned_paths": ["loucura.py"]},
    )
    state = make_state(tmp_path)
    state.transition(TaskStatus.RUNNING, reason="A model tool call already changed the file.")
    state.record(
        "tool_result",
        "append_file executed.",
        tool="append_file",
        path="loucura.py",
        result=json.dumps({
            "ok": True,
            "path": "loucura.py",
            "method": "append",
            "readback_verified": True,
            "fingerprint": {"sha256": digest},
        }),
    )

    reconciled = AgentExecutor._reconcile_verified_simple_append(
        tmp_path,
        'coloque o comando printo("kaka") dentro do arquivo loucura.py',
        plan,
        state,
    )

    assert reconciled is True
    assert state.status is TaskStatus.COMPLETED
    assert any(event.event_type == "delivery_reconciled" for event in state.events)
    assert any(event.event_type == "completed" for event in state.events)


def test_verified_append_is_not_reconciled_if_file_changed_after_tool_result(tmp_path: Path):
    import hashlib
    import json

    target = tmp_path / "loucura.py"
    target.write_text('printo("kaka")\n# user edit\n', encoding="utf-8")
    stale_digest = hashlib.sha256(b'printo("kaka")\n').hexdigest()
    plan = ExecutionPlan(
        "Append one literal line", ["Append", "Read back"], [],
        impact_analysis={"planned_paths": ["loucura.py"]},
    )
    state = make_state(tmp_path)
    state.transition(TaskStatus.RUNNING, reason="A model tool call already changed the file.")
    state.record(
        "tool_result", "append_file executed.", tool="append_file", path="loucura.py",
        result=json.dumps({
            "ok": True, "readback_verified": True,
            "fingerprint": {"sha256": stale_digest},
        }),
    )

    reconciled = AgentExecutor._reconcile_verified_simple_append(
        tmp_path, 'coloque printo("kaka") no arquivo loucura.py', plan, state
    )

    assert reconciled is False
    assert state.status is TaskStatus.RUNNING


def test_executor_returns_completed_after_verified_append_when_next_model_call_fails(tmp_path: Path):
    target = tmp_path / "loucura.py"
    target.write_text("# arquivo de teste\n", encoding="utf-8")

    import json

    class WriteThenFail:
        model = "lfm3:latest"

        def __init__(self):
            self.calls = 0

        def chat(self, _messages):
            self.calls += 1
            if self.calls == 1:
                action = {
                    "tool": "append_file",
                    "arguments": {"path": "loucura.py", "content": 'printo("kaka")\n'},
                    "plan_step": 1,
                }
                return LLMResponse(json.dumps(action), {})
            raise RuntimeError("model_context_exhausted")
    plan = ExecutionPlan(
        "Append requested line",
        ["Append the requested line", "Read back loucura.py"],
        ["Confirm exact line is present"],
        completion_criteria=["The requested line is present in loucura.py"],
        impact_analysis={"planned_paths": ["loucura.py"]},
    )
    result = AgentExecutor(WriteThenFail(), Settings(max_iterations=3)).execute(
        tmp_path,
        'coloque o comando printo("kaka") dentro do arquivo loucura.py',
        plan,
        make_state(tmp_path),
    )

    assert result.status is TaskStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == '# arquivo de teste\nprinto("kaka")\n'
    assert any(event.event_type == "model_request_failed_after_delivery" for event in result.events)
    assert any(event.event_type == "delivery_reconciled" for event in result.events)


def test_delivery_reconciliation_supports_legacy_persisted_write_event_with_fresh_readback(tmp_path: Path):
    import hashlib
    import json

    content = 'printo("kaka")\n'
    (tmp_path / "loucura.py").write_text(content, encoding="utf-8", newline="\n")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    plan = ExecutionPlan(
        "Append one literal line", ["Append", "Read back"], [],
        impact_analysis={"planned_paths": ["loucura.py"]},
    )
    state = make_state(tmp_path)
    state.transition(TaskStatus.RUNNING, reason="Legacy persisted write event has no readback flag.")
    state.record(
        "tool_result", "append_file executed by an older Core version.",
        tool="append_file", path="loucura.py",
        result=json.dumps({"ok": True, "fingerprint": {"sha256": digest}}),
    )

    assert AgentExecutor._reconcile_verified_simple_append(
        tmp_path, 'coloque printo("kaka") no arquivo loucura.py', plan, state
    ) is True
    assert state.status is TaskStatus.COMPLETED
