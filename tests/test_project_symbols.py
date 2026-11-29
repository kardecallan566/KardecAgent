from pathlib import Path

import pytest

from kardecagent.project.symbols import build_symbol_index


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_symbol_index_extracts_definitions_imports_and_references(tmp_path):
    _write(
        tmp_path,
        "app/services.py",
        "from app.models import User\n\nclass AccountService:\n"
        "    def load_user(self, user_id: int):\n"
        "        return User.lookup(user_id)\n",
    )
    _write(tmp_path, "app/models.py", "class User:\n    @staticmethod\n    def lookup(key):\n        return key\n")

    result = build_symbol_index(tmp_path, query="AccountService load user", limit=10)

    names = {item["qualified_name"] for item in result["symbols"]}
    assert "AccountService" in names
    assert "AccountService.load_user" in names
    assert result["indexed_files"] == 2
    assert result["symbol_count"] == 3
    assert any(item["path"] == "app/services.py" and item["name"] == "User" for item in result["references"])


def test_symbol_index_builds_local_module_dependencies(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/models.py", "class User: pass\n")
    _write(tmp_path, "pkg/services.py", "from .models import User\n\ndef load():\n    return User()\n")

    result = build_symbol_index(tmp_path, query="load", limit=10)

    load = next(item for item in result["symbols"] if item["name"] == "load")
    assert load["dependencies"] == ["pkg/models.py"]


def test_symbol_index_reuses_unchanged_parse_and_updates_changed_files(tmp_path):
    _write(tmp_path, "src/service.py", "def first():\n    return 1\n")

    first = build_symbol_index(tmp_path)
    assert first["changed_files"] == 1
    assert first["indexed_files"] == 1

    second = build_symbol_index(tmp_path)
    assert second["reused_files"] == 1
    assert second["changed_files"] == 0

    _write(tmp_path, "src/service.py", "def second():\n    return 2\n")
    third = build_symbol_index(tmp_path)
    assert third["changed_files"] == 1
    assert [item["name"] for item in third["symbols"]] == ["second"]


def test_symbol_index_reports_syntax_errors_without_blocking_other_files(tmp_path):
    _write(tmp_path, "broken.py", "def broken(:\n")
    _write(tmp_path, "valid.py", "def valid():\n    return True\n")

    result = build_symbol_index(tmp_path)

    assert result["syntax_error_files"] == 1
    assert result["indexed_files"] == 1
    assert [item["name"] for item in result["symbols"]] == ["valid"]


def test_symbol_index_does_not_execute_project_code(tmp_path):
    marker = tmp_path / "executed.txt"
    _write(
        tmp_path,
        "danger.py",
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed')\n"
        "def harmless():\n    return 1\n",
    )

    result = build_symbol_index(tmp_path)

    assert [item["name"] for item in result["symbols"]] == ["harmless"]
    assert not marker.exists()


def test_symbol_index_is_bounded_and_validates_arguments(tmp_path):
    _write(tmp_path, "a.py", "def alpha(): pass\ndef alpine(): pass\ndef beta(): pass\n")

    result = build_symbol_index(tmp_path, query="alp", limit=1)

    assert len(result["symbols"]) == 1
    assert result["symbols"][0]["name"] in {"alpha", "alpine"}
    assert result["truncated"] is True

    with pytest.raises(ValueError):
        build_symbol_index(tmp_path, limit=-1)
    with pytest.raises(ValueError):
        build_symbol_index(tmp_path, limit=True)
    with pytest.raises(ValueError):
        build_symbol_index(tmp_path, query=123)


def test_symbol_index_skips_large_python_files(tmp_path, monkeypatch):
    import kardecagent.project.symbols as symbols_module

    monkeypatch.setattr(symbols_module, "MAX_SYMBOL_SOURCE_BYTES", 4)
    _write(tmp_path, "large.py", "def too_large(): pass")

    result = build_symbol_index(tmp_path)

    assert result["skipped_files"] == 1
    assert result["symbols"] == []


def test_agent_context_receives_bounded_symbol_summary(tmp_path):
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.config import Settings

    _write(tmp_path, "src/service.py", "def create_invoice():\n    return True\n")
    summary = build_symbol_index(tmp_path, query="invoice", limit=5)

    context = AgentLoop(object(), Settings())._build_context(
        tmp_path,
        "inspect invoice creation",
        project_symbol_data=summary,
    )

    assert context["project_symbols"]["symbols"][0]["name"] == "create_invoice"
    assert context["project_symbols"]["total_python_files"] == 1


def test_symbol_index_does_not_misclassify_nested_functions_as_methods(tmp_path):
    _write(
        tmp_path,
        "nested.py",
        "def outer():\n"
        "    def inner():\n"
        "        return 1\n"
        "    return inner()\n"
        "class Service:\n"
        "    def method(self):\n"
        "        def helper():\n"
        "            return 2\n"
        "        return helper()\n",
    )

    result = build_symbol_index(tmp_path)
    kinds = {item["qualified_name"]: item["kind"] for item in result["symbols"]}

    assert kinds["outer"] == "function"
    assert kinds["outer.inner"] == "function"
    assert kinds["Service.method"] == "method"
    assert kinds["Service.method.helper"] == "function"


def test_symbol_index_does_not_read_oversized_python_source(tmp_path, monkeypatch):
    import pathlib
    import kardecagent.project.symbols as symbols_module

    large = tmp_path / "large.py"
    _write(tmp_path, "large.py", "x" * 100)
    monkeypatch.setattr(symbols_module, "MAX_SYMBOL_SOURCE_BYTES", 10)
    original = pathlib.Path.read_bytes

    def guarded_read_bytes(path):
        if path == large:
            raise AssertionError("oversized source should not be read")
        return original(path)

    monkeypatch.setattr(pathlib.Path, "read_bytes", guarded_read_bytes)

    result = build_symbol_index(tmp_path)

    assert result["skipped_files"] == 1
    assert result["symbols"] == []
