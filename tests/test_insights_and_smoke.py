import shutil
import sqlite3
from pathlib import Path

import pytest

from kardecagent import insights
from kardecagent.agent import smoke
from kardecagent.project.detector import detect_project
from kardecagent.project.post_edit_validation import validate_changed_files


def _database(root: Path) -> None:
    with sqlite3.connect(root / "loja.db") as connection:
        connection.execute("CREATE TABLE item (nome TEXT, preco REAL)")
        connection.execute("INSERT INTO item VALUES ('maca', 3)")


def test_database_can_be_read(tmp_path: Path):
    _database(tmp_path)
    assert insights.list_databases(tmp_path) == ["loja.db"]
    assert insights.schema(tmp_path, "loja.db")[0]["columns"] == ["nome TEXT", "preco REAL"]
    assert insights.query(tmp_path, "loja.db", "SELECT * FROM item")["rows"] == [["maca", 3.0]]


@pytest.mark.parametrize("sql", ["DELETE FROM item", "DROP TABLE item", "ATTACH DATABASE 'x.db' AS x",
                                 "PRAGMA journal_mode=WAL", "SELECT 1; DELETE FROM item"])
def test_database_cannot_be_changed(tmp_path: Path, sql: str):
    _database(tmp_path)
    with pytest.raises(insights.DatabaseError):
        insights.query(tmp_path, "loja.db", sql)
    assert insights.query(tmp_path, "loja.db", "SELECT count(*) FROM item")["rows"] == [[1]]
    assert not (tmp_path / "x.db").exists()


def test_running_the_script_finds_runtime_errors(tmp_path: Path):
    main = '\nif __name__ == "__main__":\n    '
    (tmp_path / "ruim.py").write_text("x = {}" + main + "print(x['nada'])\n", encoding="utf-8")
    (tmp_path / "espera.py").write_text("x = 1" + main + "while True: input()\n", encoding="utf-8")
    assert smoke.smoke_targets(tmp_path, ["ruim.py", "espera.py"]) == ["ruim.py", "espera.py"]
    report = smoke.run_script(tmp_path, "ruim.py")
    assert not report["passed"] and "KeyError" in report["output_tail"]
    assert smoke.run_script(tmp_path, "espera.py")["passed"]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_broken_javascript_is_reported(tmp_path: Path):
    (tmp_path / "a.js").write_text("function (", encoding="utf-8")
    assert validate_changed_files(tmp_path, ["a.js"])["summary"]["failed"] == 1


def test_more_project_types_have_test_commands(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module x\n", encoding="utf-8")
    assert detect_project(tmp_path).commands["test"] == "go test ./..."


def test_dashboard_counts_code(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    assert insights.dashboard(tmp_path)["languages"] == [{"name": "Python", "files": 1, "lines": 2}]
