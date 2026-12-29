"""Failures seen in a real run with 1.5B to 3B models."""
import json
from pathlib import Path

import pytest

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.tools_schema import parse_tool_call
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse
from kardecagent.tools.filesystem import ProjectFilesystem


@pytest.mark.parametrize("call, tool, expected", [
    ({"tool": "write_file", "arguments": {"path": "a.py", "content": "x", "plan_step": 1}}, "write_file", {"path": "a.py", "content": "x"}),
    ({"tool": "list_files", "arguments": {"path": ".", "limit": 5, "plan_step": 2}}, "list_files", {"path": ".", "limit": 5}),
    ({"tool": "complete_step", "arguments": {"evidence": "ok"}, "plan_step": 2}, "complete_step", {"evidence": "ok", "step": 2}),
    ({"tool": "replace_in_file", "arguments": {"path": "a.py", "search": "a", "replace": "b", "plan_step": 1}}, "replace_in_file", {"path": "a.py", "find": "a", "replace": "b"}),
])
def test_shape_mistakes_are_repaired(call, tool, expected):
    action = parse_tool_call(json.dumps(call), expected_plan_step=1)
    assert (action.tool, action.arguments) == (tool, expected)


def test_multiline_replacement_works_on_windows_files(tmp_path: Path):
    (tmp_path / "m.py").write_bytes(b"def f(v):\r\n    return v - 1\r\n")
    count = ProjectFilesystem(tmp_path).replace_in_file("m.py", "def f(v):\n    return v - 1", "def f(v):\n    return v")
    assert count == 1 and (tmp_path / "m.py").read_bytes() == b"def f(v):\r\n    return v\r\n"


class SmallWriter:
    model = "qwen2.5-coder:1.5b"

    def __init__(self, root: Path):
        self.root = root

    def chat(self, messages):
        if "findings" in messages[0]["content"]:
            return LLMResponse('{"status":"pass","summary":"ok","findings":[]}', {})
        assert "planning phase" not in messages[0]["content"], "a single new file needs no model plan"
        # absolute path and nested plan_step, as observed
        return LLMResponse(json.dumps({"tool": "write_file", "arguments": {
            "path": str(self.root / "README.md"), "content": "Calculadora. Rode python calc.py\n", "plan_step": 1}}), {})


def test_readme_about_an_existing_file_is_one_short_task(tmp_path: Path):
    (tmp_path / "calc.py").write_text("print(1 + 1)\n", encoding="utf-8")
    task = "crie o arquivo README.md explicando que este projeto é uma calculadora e como executar calc.py"
    result = AgentLoop(SmallWriter(tmp_path.resolve()), Settings(max_iterations=8)).run(
        tmp_path, task, approval_callback=lambda *_: True)
    events = [e.event_type for e in result.events]
    assert result.status.value == "completed", [(e.event_type, e.message) for e in result.events][-12:]
    assert "micro_agents_planned" not in events and (tmp_path / "README.md").is_file()


def test_two_new_files_are_not_treated_as_one(tmp_path: Path):
    from kardecagent.agent.task_context import focused_creation_target
    assert focused_creation_target(tmp_path, "crie o arquivo a.py e main.py que importa a.py") is None


def test_text_is_verifiable_but_unchecked_code_is_not(tmp_path: Path):
    executor = AgentLoop(SmallWriter(tmp_path), Settings()).executor
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    (tmp_path / "a.ts").write_text("x", encoding="utf-8")
    assert executor.verify(tmp_path, changed_paths=["a.md"])["verified"]
    assert not executor.verify(tmp_path, changed_paths=["a.ts"])["verified"]
