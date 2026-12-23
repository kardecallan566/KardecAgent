from pathlib import Path

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.test_gate import failed_checks_only, needs_test
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse

COMMANDS = {"test": "python -m pytest"}


def test_planned_test_that_was_not_written_is_flagged():
    assert needs_test("adicione a soma", ["app.py"], COMMANDS, ["app.py", "tests/test_app.py"])


def test_without_planned_test_only_strict_mode_asks(monkeypatch):
    assert not needs_test("adicione a soma", ["app.py"], COMMANDS, ["app.py"])
    monkeypatch.setenv("KARDECAGENT_REQUIRE_TESTS", "strict")
    assert needs_test("adicione a soma", ["app.py"], COMMANDS)


def test_feature_with_test_passes():
    assert not needs_test("adicione a soma", ["app.py", "tests/test_app.py"], COMMANDS)
    assert not needs_test("add sum", ["sum.ts", "sum.test.ts"], COMMANDS)


def test_not_required_without_test_command_or_behavior_change():
    assert not needs_test("adicione a soma", ["app.py"], {})
    assert not needs_test("renomeie a variável", ["app.py"], COMMANDS)
    assert not needs_test("add docs", ["README.md"], COMMANDS)


def test_only_failures_reach_the_model():
    report = failed_checks_only({"git": {"diff": "x" * 9000}, "checks": [
        {"kind": "lint", "status": "passed"},
        {"kind": "test", "status": "failed", "output_tail": "y" * 9000},
    ]})
    assert [check["kind"] for check in report["failed_checks"]] == ["test"]
    assert len(report["failed_checks"][0]["output_tail"]) == 1500
    assert "git" not in report


class ScriptedLLM:
    def __init__(self, responses):
        self.responses = iter(responses)

    def chat(self, messages):
        return LLMResponse(next(self.responses), {})


def test_agent_is_asked_for_a_test_once(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KARDECAGENT_REQUIRE_TESTS", "strict")
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='x'\nversion='0.1.0'\n[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "test_smoke.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    finish = '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["ok"]}}'
    llm = ScriptedLLM([
        '{"tool":"write_file","arguments":{"path":"app.py","content":"x = 1\\n"},"plan_step":1}',
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"app.py written"},"plan_step":1}',
        finish,
        finish,
    ])
    plan = ExecutionPlan("Add", ["Create app.py"], ["pytest"], [], ["ok"])
    result = AgentLoop(llm, Settings(max_iterations=4)).execute_approved_plan(
        tmp_path, "adicione app.py", plan, TaskState("adicione app.py", str(tmp_path)))
    events = [event.event_type for event in result.events]
    assert events.count("tests_required") == 1
    assert "verification" in events
