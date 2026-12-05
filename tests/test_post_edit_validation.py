from pathlib import Path

import pytest

from kardecagent.project.post_edit_validation import validate_changed_files


def test_validates_python_json_and_toml_without_executing_code(tmp_path: Path):
    (tmp_path / "sample.py").write_text("value = 42\n", encoding="utf-8")
    (tmp_path / "config.json").write_text('{"enabled": true}\n', encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\n', encoding="utf-8")

    result = validate_changed_files(
        tmp_path, ["sample.py", "config.json", "pyproject.toml"]
    )

    assert result["verified"]
    assert result["summary"] == {"total": 3, "passed": 3, "failed": 0, "skipped": 0}
    assert {item["check"] for item in result["files"]} == {
        "python_ast", "json_parse", "toml_parse"
    }


def test_reports_invalid_syntax_as_failure(tmp_path: Path):
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")

    result = validate_changed_files(tmp_path, ["broken.py"])

    assert not result["verified"]
    assert result["summary"]["failed"] == 1
    assert result["files"][0]["status"] == "failed"


def test_unsupported_languages_are_skipped_not_reported_as_passed(tmp_path: Path):
    (tmp_path / "app.ts").write_text("export const value: number = 1;\n", encoding="utf-8")

    result = validate_changed_files(tmp_path, ["app.ts"])

    assert not result["available"]
    assert not result["verified"]
    assert result["summary"]["skipped"] == 1
    assert result["files"][0]["status"] == "skipped"


def test_rejects_workspace_traversal_and_symlink_paths(tmp_path: Path):
    outside = tmp_path.parent / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")
    try:
        (tmp_path / "link.py").symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    traversal = validate_changed_files(tmp_path, ["../outside.py"])
    symlink = validate_changed_files(tmp_path, ["link.py"])

    assert traversal["files"][0]["status"] == "failed"
    assert symlink["files"][0]["status"] == "failed"


def test_empty_change_list_is_not_verified(tmp_path: Path):
    result = validate_changed_files(tmp_path, [])

    assert not result["available"]
    assert not result["verified"]
    assert result["files"] == []


def test_missing_file_is_skipped_for_separate_deletion_integrity_check(tmp_path: Path):
    result = validate_changed_files(tmp_path, ["removed.py"])

    assert result["summary"]["skipped"] == 1
    assert result["summary"]["failed"] == 0
    assert result["files"][0]["check"] == "missing_at_verification"
