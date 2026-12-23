import json
import subprocess
from pathlib import Path

import pytest

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.micro_agents import micro_board, plan_files, should_use_micro_agents
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse
from kardecagent.tools import github

PLAN = ExecutionPlan("Calculadora", ["Criar calc.py", "Criar main.py que usa calc.py"], ["ler"], [], ["ok"])


class Small:
    model = "qwen3.5:4b"


def test_one_agent_per_file_runs_in_order():
    assert plan_files(PLAN) == ["calc.py", "main.py"]
    board = micro_board(PLAN)
    assert list(board.subtasks) == ["micro_1", "micro_2"]
    assert board.subtasks["micro_2"].scope == ("main.py", "calc.py")
    assert should_use_micro_agents(Small(), PLAN)


class Workers:
    model = "qwen3.5:4b"

    def __init__(self):
        self.turns = {}

    def chat(self, messages):
        text = str(messages)
        system = messages[0]["content"]
        if "planning phase" in system:
            return LLMResponse(json.dumps({"summary": "Calculadora", "steps": PLAN.steps,
                                           "validation": ["ler"], "risks": [], "completion_criteria": ["ok"]}), {})
        if "findings" in system and "review" in system.lower():
            return LLMResponse("isto não é json", {})
        target = "main.py" if "SOMENTE a parte de main.py" in text else "calc.py"
        turn = self.turns[target] = self.turns.get(target, 0) + 1
        action = [
            {"tool": "write_file", "arguments": {"path": target, "content": "x = 1\n"}, "plan_step": 1},
            {"tool": "complete_step", "arguments": {"step": 1, "evidence": "escrito"}, "plan_step": 1},
            {"tool": "finish", "arguments": {"reason": "ok", "criteria_evidence": ["ok"]}},
        ][min(turn, 3) - 1]
        return LLMResponse(json.dumps(action), {})


def test_small_agents_complete_a_two_file_task(tmp_path: Path):
    task = "crie calc.py e main.py"
    result = AgentLoop(Workers(), Settings(max_iterations=8)).run(
        tmp_path, task, approval_callback=lambda *_: True)
    failures = [(e.event_type, e.message) for e in result.events if "fail" in e.event_type or "error" in e.event_type]
    assert result.status.value == "completed", failures
    assert (tmp_path / "calc.py").exists() and (tmp_path / "main.py").exists()


def test_publishing_refuses_secrets(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "id_rsa").write_text("x", encoding="utf-8")
    with pytest.raises(github.GitHubError, match="secrets"):
        github.prepare_local_repository(tmp_path, "demo", "")


def test_create_repository_publishes_without_storing_the_token(tmp_path: Path, monkeypatch):
    project, remote = tmp_path / "p", tmp_path / "r.git"
    project.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@t")
    monkeypatch.setenv("KARDECAGENT_GITHUB_TOKEN", "segredo-de-teste")
    monkeypatch.setattr(github, "_api", lambda *a, **k: {"clone_url": str(remote), "html_url": "u"})
    (project / "app.py").write_text("x = 1\n", encoding="utf-8")
    (project / ".env").write_text("A=1\n", encoding="utf-8")
    assert github.create_repository(project, "demo")["url"] == "u"
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", "main"], cwd=remote,
                           capture_output=True, text=True).stdout.split()
    assert {"app.py", "README.md", ".gitignore"} <= set(files) and ".env" not in files
    assert "segredo-de-teste" not in (project / ".git" / "config").read_text()
