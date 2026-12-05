from pathlib import Path

import pytest

from kardecagent.project.impact_analysis import analyze_python_impact


def _write(root: Path, relative: str, source: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def test_finds_direct_and_transitive_import_dependents(tmp_path):
    _write(tmp_path, "app/core.py", "VALUE = 1\n")
    _write(tmp_path, "app/service.py", "from app.core import VALUE\n")
    _write(tmp_path, "app/api.py", "import app.service\n")
    _write(tmp_path, "unrelated.py", "print('independent')\n")

    result = analyze_python_impact(tmp_path, ["app/core.py"])

    assert result["summary"] == {
        "direct": 1, "transitive": 1, "total": 2, "diagnostics": 0
    }
    assert [(item["path"], item["depth"]) for item in result["impacted_files"]] == [
        ("app/service.py", 1), ("app/api.py", 2)
    ]


def test_handles_cycles_without_repeating_files(tmp_path):
    _write(tmp_path, "a.py", "import b\n")
    _write(tmp_path, "b.py", "import a\n")
    _write(tmp_path, "c.py", "import b\n")

    result = analyze_python_impact(tmp_path, ["a.py"])

    assert [item["path"] for item in result["impacted_files"]] == ["b.py", "c.py"]
    assert result["summary"]["total"] == 2


def test_resolves_relative_package_imports(tmp_path):
    _write(tmp_path, "pkg/__init__.py")
    _write(tmp_path, "pkg/core.py", "VALUE = 1\n")
    _write(tmp_path, "pkg/consumer.py", "from .core import VALUE\n")

    result = analyze_python_impact(tmp_path, ["pkg/core.py"])

    assert result["impacted_files"][0]["path"] == "pkg/consumer.py"


def test_reports_syntax_diagnostics_without_executing_files(tmp_path):
    _write(tmp_path, "broken.py", "def invalid(:\n")
    _write(tmp_path, "consumer.py", "import broken\n")

    result = analyze_python_impact(tmp_path, ["broken.py"])

    assert result["summary"]["diagnostics"] == 1
    assert result["diagnostics"][0]["path"] == "broken.py"
    assert result["executed_project_code"] is False


def test_rejects_paths_outside_workspace_and_symlinks(tmp_path):
    _write(tmp_path, "inside.py")
    outside = tmp_path.parent / "outside.py"
    outside.write_text("", encoding="utf-8")
    (tmp_path / "linked.py").symlink_to(outside)

    with pytest.raises(ValueError, match="outside"):
        analyze_python_impact(tmp_path, ["../outside.py"])
    with pytest.raises(ValueError, match="Symlink"):
        analyze_python_impact(tmp_path, ["linked.py"])


def test_rejects_non_python_changed_files(tmp_path):
    _write(tmp_path, "main.js", "export const value = 1;")

    with pytest.raises(ValueError, match=".py"):
        analyze_python_impact(tmp_path, ["main.js"])


def test_does_not_follow_symlink_directories(tmp_path):
    _write(tmp_path, "real/hidden.py", "VALUE = 1\n")
    (tmp_path / "linked").symlink_to(tmp_path / "real", target_is_directory=True)
    _write(tmp_path, "consumer.py", "import hidden\n")

    result = analyze_python_impact(tmp_path, ["real/hidden.py"])

    assert all(not item["path"].startswith("linked/") for item in result["impacted_files"])
    assert result["files_scanned"] == 2
