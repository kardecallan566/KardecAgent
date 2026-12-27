import sys

import pytest

from kardecagent import evaluation

from kardecagent.config import Settings
from kardecagent.evaluation import SCENARIOS, check_scenario, load_custom, run_evaluation
from kardecagent.llm.client import LLMResponse


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda item: item.name)
def test_no_task_passes_before_the_agent_works(scenario, tmp_path):
    for name, content in scenario.files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    assert not check_scenario(scenario, tmp_path)[0]


class Solver:
    model = "fake"
    turn = 0

    def chat(self, messages):
        if "planning phase" in messages[0]["content"]:
            return LLMResponse('{"summary":"s","steps":["Criar soma.py"],"validation":["ler"],"risks":[],'
                               '"completion_criteria":["ok"]}', {})
        if "findings" in messages[0]["content"]:
            return LLMResponse('{"status":"pass","summary":"ok","findings":[]}', {})
        self.turn += 1
        if self.turn > 1:
            return LLMResponse('{"tool":"finish","arguments":{"reason":"ok","criteria_evidence":["ok"]}}', {})
        return LLMResponse('{"tool":"write_file","arguments":{"path":"soma.py",'
                           '"content":"def soma(a, b):\\n    return a + b\\n"},"plan_step":1}', {})


def test_report_has_result_activity_and_answers(tmp_path):
    output = tmp_path / "relatorio.md"
    results = run_evaluation(["fake"], lambda model: Solver(), Settings(max_iterations=8), output,
                             only={"criar-funcao"}, progress=lambda text: None)
    report = output.read_text(encoding="utf-8")
    assert results["fake"][0]["passed"], report
    assert "| fake | 1/1 |" in report and "Atividades" in report and "write_file" in report


def test_badly_formatted_evidence_does_not_trap_a_finished_task(tmp_path):
    class Vague(Solver):
        def chat(self, messages):
            response = super().chat(messages)
            return LLMResponse(response.content.replace('["ok"]', '["a","b","c","d","e","f","g","h","i"]'), {})

    client = Vague()
    results = run_evaluation(["fake"], lambda model: client, Settings(max_iterations=8),
                             tmp_path / "r.md", only={"criar-funcao"}, progress=lambda text: None)
    item = results["fake"][0]
    assert item["status"] == "completed"
    assert any(event.event_type == "completion_evidence_waived" for event in item["events"])


def test_user_challenges_are_loaded_and_validated(tmp_path):
    path = tmp_path / "d.json"
    path.write_text('[{"name":"meu","prompt":"crie a.py","check":"import a"}]', encoding="utf-8")
    assert load_custom(path)[0].name == "meu"
    path.write_text('[{"name":"x","prompt":"p","check":"c","files":{"../fora":"1"}}]', encoding="utf-8")
    with pytest.raises(ValueError):
        load_custom(path)


def test_bundled_core_does_not_run_checks_with_itself(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(evaluation.shutil, "which", lambda name: "/usr/bin/python3" if name == "python" else None)
    assert evaluation.python_interpreter() == "/usr/bin/python3"
