from pathlib import Path

import pytest

from kardecagent.tools.code_search import search_code


def test_search_code_ranks_relevant_source_and_returns_line_context(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "unrelated.py").write_text(
        "def parse_config(value):\n    return value\n", encoding="utf-8"
    )
    (tmp_path / "src" / "context_budget.py").write_text(
        "class ContextBudgetManager:\n"
        "    def reserve_output_tokens(self, budget):\n"
        "        return budget\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_context.py").write_text(
        "def test_context_budget_manager():\n    assert True\n",
        encoding="utf-8",
    )

    result = search_code(tmp_path, "ContextBudgetManager reserve output tokens")

    assert result["results"]
    assert result["results"][0]["path"] == "src/context_budget.py"
    assert result["results"][0]["snippet"]["match_line"] == 1
    assert "class ContextBudgetManager" in result["results"][0]["snippet"]["text"]
    assert result["summary"]["files_scanned"] == 3


def test_search_code_can_restrict_search_to_relative_directories(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "agent.py").write_text("def run_agent(): pass\n", encoding="utf-8")
    (tmp_path / "docs" / "guide.md").write_text("run_agent documentation\n", encoding="utf-8")

    result = search_code(tmp_path, "run_agent", paths=["src"])

    assert [item["path"] for item in result["results"]] == ["src/agent.py"]


def test_search_code_reports_resource_bounded_scan(tmp_path: Path):
    for index in range(5):
        (tmp_path / f"module_{index}.py").write_text(
            f"def target_function_{index}(): return 'needle'\n", encoding="utf-8"
        )

    result = search_code(tmp_path, "needle", max_files=2)

    assert result["summary"]["files_scanned"] == 2
    assert result["summary"]["scan_truncated"] is True
    assert "incomplete" in result["notice"].lower()


@pytest.mark.parametrize("query", ["", "   ", "!!!"])
def test_search_code_rejects_empty_or_unsearchable_query(tmp_path: Path, query: str):
    with pytest.raises(ValueError):
        search_code(tmp_path, query)


def test_search_code_rejects_paths_that_escape_workspace(tmp_path: Path):
    with pytest.raises(ValueError):
        search_code(tmp_path, "target", paths=["../outside"])


def test_search_code_does_not_execute_project_source(tmp_path: Path):
    marker = tmp_path / "executed.txt"
    source = f"open({str(marker)!r}, 'w').write('executed')\ndef target(): pass\n"
    (tmp_path / "danger.py").write_text(source, encoding="utf-8")

    result = search_code(tmp_path, "target")

    assert result["results"]
    assert not marker.exists()
