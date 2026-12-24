import ast
from pathlib import Path

from kardecagent import studio_protocol
from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.persistence import TaskState
from kardecagent.agent.task_context import focused_fix_target
from kardecagent.config import Settings

TRACE = """@calculadora.py corrija os erros "
Traceback (most recent call last):
  File "\\\\?\\D:\\proj\\calculadora.py", line 12, in <module>
    print(input("x"))
" """


class NeverCalled:
    def chat(self, messages):
        raise AssertionError("a focused fix needs no planning call")


def test_fix_in_one_file_plans_only_that_file(tmp_path: Path):
    for name in ("calculadora.py", "loucura.py"):
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
    plan = AgentLoop(NeverCalled(), Settings())._create_plan(tmp_path, TRACE, TaskState(TRACE, str(tmp_path)))
    assert all("loucura" not in step for step in plan.steps)
    assert "calculadora.py" in plan.summary


def test_new_work_still_gets_a_full_plan():
    files = ["app.py"]
    assert focused_fix_target(Path("."), "corrija app.py e adicione testes", files) is None
    assert focused_fix_target(Path("."), "corrija o login", files) is None


def test_no_function_shadows_a_module_import():
    """A nested `import re` once broke every task with a free-variable error."""
    tree = ast.parse(Path(studio_protocol.__file__).read_text(encoding="utf-8"))
    top = {alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names}
    nested = {alias.name for function in ast.walk(tree) if isinstance(function, ast.FunctionDef)
              for node in ast.walk(function) if isinstance(node, ast.Import)
              for alias in node.names if not alias.asname}
    assert not top & nested
