from types import SimpleNamespace

from kardecagent.agent.executor import AgentExecutor
from kardecagent.tools.terminal import command_environment


def _errors(root, path):
    executor = AgentExecutor.__new__(AgentExecutor)
    action = SimpleNamespace(tool="write_file", arguments={"path": path})
    return executor._syntax_errors(root, action)


def test_edit_with_broken_python_is_reported(tmp_path):
    (tmp_path / "broken.py").write_text("def f(:\n", encoding="utf-8")
    assert _errors(tmp_path, "broken.py")[0]["status"] == "failed"


def test_valid_edit_reports_nothing(tmp_path):
    (tmp_path / "ok.py").write_text("x = 1\n", encoding="utf-8")
    assert _errors(tmp_path, "ok.py") == []


def test_agent_commands_do_not_inherit_secrets(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("TOKENIZERS_PARALLELISM", "false")
    env = command_environment()
    assert "GITHUB_TOKEN" not in env and "OPENAI_API_KEY" not in env
    assert env["TOKENIZERS_PARALLELISM"] == "false"


def test_secret_can_be_passed_through_explicitly(monkeypatch):
    monkeypatch.setenv("NPM_TOKEN", "x")
    monkeypatch.setenv("KARDECAGENT_ENV_PASSTHROUGH", "NPM_TOKEN")
    assert command_environment()["NPM_TOKEN"] == "x"
