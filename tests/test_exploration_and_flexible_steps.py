from pathlib import Path

from kardecagent.agent.exploration import explore, parse_request, relevant_files
from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse

PLAN = ('{"summary":"s","steps":["Alterar auth.py"],"validation":["pytest"],'
        '"risks":[],"completion_criteria":["ok"]}')


class Scripted:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.seen = []

    def chat(self, messages):
        self.seen.append(str(messages))
        return LLMResponse(next(self.responses), {})


def test_related_files_are_read_and_secrets_are_not(tmp_path: Path):
    (tmp_path / "auth.py").write_text("def login():\n    pass\n", encoding="utf-8")
    (tmp_path / ".env").write_text("login=hunter2\n", encoding="utf-8")
    assert list(relevant_files(tmp_path, "corrija o login")) == ["auth.py"]
    report = explore(tmp_path, {"read": [".env", "../fora.py"], "search": ["login"]})
    assert set(report["files"].values()) == {"[not readable]"}
    assert report["matches"]["login"] == ["auth.py:1: def login():"]


def test_a_plan_is_not_an_exploration_request():
    assert parse_request(PLAN) is None


def test_model_can_look_at_code_before_planning(tmp_path: Path):
    (tmp_path / "zzz.py").write_text("SEGREDO_DO_CODIGO = 1\n", encoding="utf-8")
    llm = Scripted('{"explore":{"read":["zzz.py"]}}', PLAN)
    task = "implemente autenticação"
    plan = AgentLoop(llm, Settings())._create_plan(tmp_path, task, TaskState(task, str(tmp_path)))
    assert plan.steps == ["Alterar auth.py"]
    assert "SEGREDO_DO_CODIGO" in llm.seen[1]


def test_wrong_step_number_and_insisted_finish_do_not_block(tmp_path: Path):
    llm = Scripted(
        '{"tool":"write_file","arguments":{"path":"app.py","content":"x = 1\\n"},"plan_step":2}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["ok"]}}',
        '{"tool":"finish","arguments":{"reason":"done","criteria_evidence":["ok"]}}',
        '{"status":"pass","summary":"ok","findings":[]}',
    )
    plan = ExecutionPlan("Criar", ["Criar app.py", "Revisar app.py"], ["ler"], [], ["ok"])
    result = AgentLoop(llm, Settings(max_iterations=6)).execute_approved_plan(
        tmp_path, "crie app.py", plan, TaskState("crie app.py", str(tmp_path)))
    events = [event.event_type for event in result.events]
    assert "plan_step_rebound" in events and "plan_steps_closed_by_finish" in events
    assert result.status.value == "completed"
