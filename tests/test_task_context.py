from pathlib import Path

from kardecagent.agent.task_context import mentioned_context, relevant_history

HISTORY = [{"role": "user", "content": "coloque print no loucura.py"}]


def test_new_requests_do_not_inherit_old_files():
    assert relevant_history("resolva o error no arquivo calculadora.py", HISTORY) == []
    assert relevant_history('arrume isso\nTraceback (most recent call last):\n File "x.py", line 1', HISTORY) == []


def test_requests_that_point_back_keep_history():
    assert relevant_history("faça isso no outro arquivo", HISTORY) == HISTORY


def test_marked_function_and_folder_are_read(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("def um():\n    return 1\n\ndef dois():\n    return 2\n", encoding="utf-8")
    found = mentioned_context(tmp_path, "corrija @src/a.py#um e veja @src/ e @../fora")
    assert found["src/a.py#um"].strip() == "def um():\n    return 1"
    assert found["src/"] == "a.py"
    assert len(found) == 2
