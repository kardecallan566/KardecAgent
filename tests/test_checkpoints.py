from pathlib import Path

import pytest

from kardecagent import checkpoints
from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.agent.task_context import project_conventions
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse


class Writer:
    def __init__(self):
        self.responses = iter([
            '{"tool":"write_file","arguments":{"path":"app.py","content":"x = 2\\n"},"plan_step":1}',
            '{"tool":"write_file","arguments":{"path":"new.py","content":"y = 1\\n"},"plan_step":1}',
        ])

    def chat(self, messages):
        return LLMResponse(next(self.responses, '{"tool":"finish","arguments":{"reason":"ok","criteria_evidence":["ok"]}}'), {})


def _run(root: Path) -> str:
    plan = ExecutionPlan("s", ["Alterar app.py e criar new.py"], ["ler"], [], ["ok"])
    with checkpoints.session(root, "mudar app"):
        AgentLoop(Writer(), Settings(max_iterations=4)).execute_approved_plan(
            root, "mudar app", plan, TaskState("mudar app", str(root)))
    return checkpoints.available(root)[0]["id"]


def test_the_whole_task_can_be_undone(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    identifier = _run(tmp_path)
    assert sorted(checkpoints.restore(tmp_path, identifier)) == ["app.py", "new.py"]
    assert (tmp_path / "app.py").read_text(encoding="utf-8") == "x = 1\n"
    assert not (tmp_path / "new.py").exists()


def test_manual_edits_after_the_task_are_not_overwritten(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    identifier = _run(tmp_path)
    (tmp_path / "app.py").write_text("meu trabalho\n", encoding="utf-8")
    with pytest.raises(checkpoints.CheckpointError):
        checkpoints.restore(tmp_path, identifier)
    assert (tmp_path / "new.py").exists()
    with pytest.raises(checkpoints.CheckpointError):
        checkpoints.restore(tmp_path, "../..")


def test_project_rules_are_read(tmp_path: Path):
    (tmp_path / "KARDEC.md").write_text("Use nomes em português.", encoding="utf-8")
    assert project_conventions(tmp_path) == "Use nomes em português."
