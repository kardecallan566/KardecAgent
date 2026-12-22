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
    try:
        (tmp_path / "linked.py").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")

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
    try:
        (tmp_path / "linked").symlink_to(tmp_path / "real", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
    _write(tmp_path, "consumer.py", "import hidden\n")

    result = analyze_python_impact(tmp_path, ["real/hidden.py"])

    assert all(not item["path"].startswith("linked/") for item in result["impacted_files"])
    assert result["files_scanned"] == 2


def test_javascript_analyzer_finds_direct_and_transitive_imports(tmp_path):
    from kardecagent.project.impact_analysis import analyze_javascript_impact

    _write(tmp_path, "src/core.ts", "export const value = 1;")
    _write(tmp_path, "src/service.ts", "import { value } from './core';")
    _write(tmp_path, "src/view.tsx", "export { value } from './service';")
    _write(tmp_path, "src/unused.ts", "export const unused = true;")

    result = analyze_javascript_impact(tmp_path, ["src/core.ts"])

    assert [(item["path"], item["depth"]) for item in result["impacted_files"]] == [
        ("src/service.ts", 1), ("src/view.tsx", 2)
    ]
    assert result["summary"]["total"] == 2


def test_javascript_analyzer_resolves_index_and_commonjs_imports(tmp_path):
    from kardecagent.project.impact_analysis import analyze_javascript_impact

    _write(tmp_path, "lib/index.js", "module.exports = {};")
    _write(tmp_path, "app.cjs", "const lib = require('./lib');")

    result = analyze_javascript_impact(tmp_path, ["lib/index.js"])

    assert result["impacted_files"][0]["path"] == "app.cjs"


def test_javascript_analyzer_handles_cycles_and_ignores_external_packages(tmp_path):
    from kardecagent.project.impact_analysis import analyze_javascript_impact

    _write(tmp_path, "a.js", "import './b.js'; import 'react';")
    _write(tmp_path, "b.js", "import './a.js';")
    _write(tmp_path, "c.js", "import './b.js';")

    result = analyze_javascript_impact(tmp_path, ["a.js"])

    assert [item["path"] for item in result["impacted_files"]] == ["b.js", "c.js"]
    assert result["executed_project_code"] is False


def test_javascript_analyzer_rejects_symlinks_and_outside_paths(tmp_path):
    from kardecagent.project.impact_analysis import analyze_javascript_impact

    _write(tmp_path, "inside.ts")
    outside = tmp_path.parent / "outside.ts"
    outside.write_text("", encoding="utf-8")
    try:
        (tmp_path / "linked.ts").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")

    with pytest.raises(ValueError, match="outside"):
        analyze_javascript_impact(tmp_path, ["../outside.ts"])
    with pytest.raises(ValueError, match="Symlink"):
        analyze_javascript_impact(tmp_path, ["linked.ts"])


def test_javascript_analyzer_supports_literal_dynamic_imports(tmp_path):
    from kardecagent.project.impact_analysis import analyze_javascript_impact

    _write(tmp_path, "feature.ts", "export const enabled = true;")
    _write(tmp_path, "loader.ts", "const feature = import('./feature');")

    result = analyze_javascript_impact(tmp_path, ["feature.ts"])

    assert result["impacted_files"][0]["path"] == "loader.ts"


def test_project_dispatcher_combines_python_and_javascript(tmp_path):
    from kardecagent.project.impact_analysis import analyze_project_impact

    _write(tmp_path, "pkg/core.py", "VALUE = 1\n")
    _write(tmp_path, "pkg/service.py", "from pkg.core import VALUE\n")
    _write(tmp_path, "web/core.ts", "export const value = 1;")
    _write(tmp_path, "web/view.ts", "import { value } from './core';")

    result = analyze_project_impact(
        tmp_path, ["pkg/core.py", "web/core.ts"]
    )

    assert result["available"] is True
    assert result["complete"] is True
    assert result["languages"] == ["javascript", "python"]
    assert {item["path"] for item in result["impacted_files"]} == {
        "pkg/service.py", "web/view.ts"
    }
    assert result["executed_project_code"] is False


def test_project_dispatcher_reports_new_and_unsupported_files(tmp_path):
    from kardecagent.project.impact_analysis import analyze_project_impact

    _write(tmp_path, "existing.py", "VALUE = 1\n")
    result = analyze_project_impact(
        tmp_path, ["existing.py", "new_file.ts", "notes.md"]
    )

    assert result["available"] is True
    assert result["complete"] is False
    assert result["summary"]["skipped_changed_files"] == 2
    assert {item["reason"] for item in result["diagnostics"]} == {
        "not_present_before_edit", "unsupported_language"
    }


def test_project_dispatcher_rejects_symlink_and_outside_paths(tmp_path):
    from kardecagent.project.impact_analysis import analyze_project_impact

    outside = tmp_path.parent / "outside.py"
    outside.write_text("VALUE = 1\n", encoding="utf-8")
    try:
        (tmp_path / "linked.py").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")

    with pytest.raises(ValueError, match="outside"):
        analyze_project_impact(tmp_path, ["../outside.py"])
    with pytest.raises(ValueError, match="Symlink"):
        analyze_project_impact(tmp_path, ["linked.py"])


def test_executor_records_pre_edit_impact_evidence(tmp_path):
    from types import SimpleNamespace

    from kardecagent.agent.executor import AgentExecutor

    _write(tmp_path, "core.py", "VALUE = 1\n")
    _write(tmp_path, "consumer.py", "import core\n")
    executor = AgentExecutor.__new__(AgentExecutor)
    action = SimpleNamespace(
        tool="write_file",
        arguments={"path": "core.py", "content": "VALUE = 2\n"},
    )

    report = executor._analyze_impact_for_action(tmp_path, action)

    assert report["available"] is True
    assert report["impacted_files"][0]["path"] == "consumer.py"
    assert report["executed_project_code"] is False


def test_executor_skips_non_file_mutations_for_impact_analysis(tmp_path):
    from types import SimpleNamespace

    from kardecagent.agent.executor import AgentExecutor

    executor = AgentExecutor.__new__(AgentExecutor)
    action = SimpleNamespace(tool="create_directory", arguments={"path": "new"})
    assert executor._analyze_impact_for_action(tmp_path, action) is None
