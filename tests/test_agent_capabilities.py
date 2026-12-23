from pathlib import Path

from kardecagent.agent.executor import small_model_tools
from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse


class PlanningLLM:
    calls = 0

    def chat(self, messages):
        self.calls += 1
        return LLMResponse(
            '{"summary":"login","steps":["Criar auth.py","Criar tests/test_auth.py"],'
            '"validation":["pytest"],"risks":[],"completion_criteria":["login funciona"]}', {})


def test_feature_naming_a_file_is_planned_by_the_model(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    llm = PlanningLLM()
    task = "implemente login com sessão no arquivo app.py"
    plan = AgentLoop(llm, Settings())._create_plan(tmp_path, task, TaskState(task, str(tmp_path)))
    assert llm.calls == 1
    assert "Criar tests/test_auth.py" in plan.steps


def test_small_models_get_git_and_web_tools_on_request():
    assert {"git_commit", "git_create_branch", "git_create_pr"} <= small_model_tools("faça o commit e abra um PR")
    assert "search_web" in small_model_tools("pesquise na internet a API nova")


def test_small_models_stay_lean_otherwise():
    names = small_model_tools("adicione uma função de soma")
    assert "git_push" not in names and "search_web" not in names


def test_project_without_test_command_is_verified_by_syntax_check(tmp_path: Path):
    (tmp_path / "soma.py").write_text("x = 1\n", encoding="utf-8")
    report = AgentLoop(PlanningLLM(), Settings()).executor.verify(tmp_path, changed_paths=["soma.py"])
    assert report["verified"]
