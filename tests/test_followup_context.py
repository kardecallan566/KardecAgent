from pathlib import Path

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.agent.task_context import planning_memory
from kardecagent.config import Settings
from kardecagent.llm.router import _tiny_model

HISTORY = [
    {"role": "user", "content": "revise pq o arquivo @calculadora.py não esta funcionando"},
    {"role": "assistant", "content": "rode o sed em loucura.py"},
    {"role": "user", "content": "eu quero que voce faça essa correção"},
]


class NeverCalled:
    def chat(self, messages):
        raise AssertionError("a follow-up fix needs no planning call")


def test_follow_up_keeps_the_file_of_the_previous_request(tmp_path: Path):
    (tmp_path / "calculadora.py").write_text("x = 1\n", encoding="utf-8")
    task = HISTORY[-1]["content"]
    plan = AgentLoop(NeverCalled(), Settings())._create_plan(
        tmp_path, task, TaskState(task, str(tmp_path)), HISTORY)
    assert plan.summary.endswith("calculadora.py")
    assert "não esta funcionando" in plan.steps[0] and "loucura" not in str(plan.steps)


def test_old_pending_work_never_reaches_the_planner():
    memory = {"milestones": [{"text": "editar loucura.py"}],
              "requirements": [{"text": "entregar algo usável"}, {"text": "manter loucura.py"}]}
    found = planning_memory(memory, ["calculadora.py"])
    assert found["requirements"] == [{"text": "entregar algo usável"}]
    assert found["milestones"] == []


def test_tiny_models_are_not_offered_as_fallback():
    assert _tiny_model("deepseek-coder:1.3b-instruct")
    assert not _tiny_model("qwen3.5:4b") and not _tiny_model("lfm3:latest")
