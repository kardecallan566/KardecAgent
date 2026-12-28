import ast
import json
import subprocess
import sys
from pathlib import Path

import kardecagent
from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse


def test_every_subprocess_gets_an_explicit_stdin():
    """Inherited stdin broke every task on Windows once the command pipe was detached."""
    missing = []
    for path in Path(kardecagent.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
                    and node.func.attr in {"run", "Popen", "check_output", "check_call", "call"}
                    and not {k.arg for k in node.keywords} & {"stdin", "input", None}):
                missing.append(f"{path.name}:{node.lineno}")
    assert not missing


class ReadsFirst:
    """Behaves like qwen 2B: keeps reading until the answer says what to do."""

    model = "qwen3.5:2b"

    def chat(self, messages):
        system, last = messages[0]["content"], messages[-1]["content"]
        if "findings" in system:
            return LLMResponse('{"status":"pass","summary":"ok","findings":[]}', {})
        if '"tool": "write_file"' in last:
            action = {"tool": "finish", "arguments": {"reason": "ok", "criteria_evidence": ["a", "b"]}}
        elif "FILE DOES NOT EXIST YET" in last:
            action = {"tool": "write_file", "plan_step": 1, "arguments": {
                "path": "soma.py", "content": "def soma(a, b):\n    return a + b\n"}}
        else:
            action = {"tool": "read_file", "arguments": {"path": "soma.py"}, "plan_step": 1}
        return LLMResponse(json.dumps(action), {})


def test_reading_a_file_that_does_not_exist_leads_to_creating_it(tmp_path: Path):
    task = "crie o arquivo soma.py com a função soma(a, b) que retorna a soma"
    result = AgentLoop(ReadsFirst(), Settings(max_iterations=10)).run(
        tmp_path, task, approval_callback=lambda *_: True)
    assert (tmp_path / "soma.py").exists(), [(e.event_type, e.message) for e in result.events]
    assert result.status.value == "completed"


class AnswersNothing:
    def chat(self, messages):
        raise RuntimeError("Ollama model returned an empty response (done_reason=stop).")


def test_empty_planner_answer_still_produces_an_approvable_plan(tmp_path: Path):
    (tmp_path / "calc.py").write_text("print(1)\n", encoding="utf-8")
    task = "crie o arquivo README.md explicando como executar calc.py"
    plan = AgentLoop(AnswersNothing(), Settings())._create_plan(tmp_path, task, TaskState(task, str(tmp_path)))
    assert plan is not None


def test_studio_launch_command_actually_runs():
    done = subprocess.run([sys.executable, "-m", "kardecagent.cli", "--help"], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60)
    assert "evaluate" in done.stdout
