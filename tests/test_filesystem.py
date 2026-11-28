from pathlib import Path
import pytest
from kardecagent.tools.filesystem import ProjectFilesystem
def test_read_write(tmp_path:Path):
    fs=ProjectFilesystem(tmp_path);fs.write_file("src/example.py","hello");assert fs.read_file("src/example.py")=="hello"
def test_escape(tmp_path:Path):
    with pytest.raises(ValueError):ProjectFilesystem(tmp_path).safe_path("../outside.txt")


def test_create_directory_and_append_file(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.create_directory("src/nested")
    fs.append_file("src/nested/example.py", "print(1)\n")
    fs.append_file("src/nested/example.py", "print(2)\n")
    assert fs.read_file("src/nested/example.py") == "print(1)\nprint(2)\n"
    assert (tmp_path / "src/nested").is_dir()


def test_replace_in_file_is_exact_and_reports_missing_text(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.write_file("src/example.py", "value = 1\nvalue = 1\n")
    assert fs.replace_in_file("src/example.py", "value = 1", "value = 2") == 1
    assert fs.read_file("src/example.py") == "value = 2\nvalue = 1\n"
    assert fs.replace_in_file("src/example.py", "not present", "x") == 0


def test_list_files_accepts_a_workspace_relative_directory(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.write_file("src/loucura.py", "print(1,2)")
    fs.write_file("tests/test_example.py", "pass")
    assert fs.list_files(relative_path="src") == ["src/loucura.py"]
    assert fs.list_files(relative_path=".") == ["src/loucura.py", "tests/test_example.py"]


def test_list_files_rejects_directory_outside_workspace(tmp_path: Path):
    outside = tmp_path.parent / "outside"
    outside.mkdir()
    with pytest.raises(ValueError, match="Path escapes"):
        ProjectFilesystem(tmp_path).list_files(relative_path="../outside")


def test_mutations_are_atomic_and_fingerprints_match_disk_bytes(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.write_file("src/example.txt", "before\n")
    before = fs.file_fingerprint("src/example.txt")
    fs.append_file("src/example.txt", "middle\n")
    fs.replace_in_file("src/example.txt", "middle", "after")

    expected = b"before\nafter\n"
    target = tmp_path / "src/example.txt"
    assert target.read_bytes() == expected
    fingerprint = fs.file_fingerprint("src/example.txt")
    assert fingerprint["sha256"] == __import__("hashlib").sha256(expected).hexdigest()
    assert fingerprint["size_bytes"] == len(expected)
    assert fingerprint["sha256"] != before["sha256"]


def test_append_and_replace_preserve_utf8_and_newlines(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.write_file("unicode.txt", "ação 🚀\r\n")
    fs.append_file("unicode.txt", "segunda linha\r\n")
    assert fs.read_file("unicode.txt") == "ação 🚀\r\nsegunda linha\r\n"
    assert fs.replace_in_file("unicode.txt", "segunda", "terceira") == 1
    assert fs.read_file("unicode.txt") == "ação 🚀\r\nterceira linha\r\n"


def test_append_rejects_invalid_utf8_without_corrupting_existing_file(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.write_file("stable.txt", "conteúdo válido")
    with pytest.raises(UnicodeEncodeError):
        fs.append_file("stable.txt", "\udcff")
    assert fs.read_file("stable.txt") == "conteúdo válido"


def test_atomic_write_replaces_existing_file_and_leaves_no_temporary_file(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    fs.write_file("nested/file.txt", "old")
    fs.write_file("nested/file.txt", "new")
    assert fs.read_file("nested/file.txt") == "new"
    assert [p.name for p in (tmp_path / "nested").iterdir()] == ["file.txt"]



def test_write_file_rejects_stale_expected_fingerprint(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("shared.txt", "initial")
    expected = hashlib.sha256(b"initial").hexdigest()
    (tmp_path / "shared.txt").write_text("external edit", encoding="utf-8")

    with pytest.raises(RuntimeError, match="changed concurrently"):
        fs.write_file("shared.txt", "agent replacement", expected_sha256=expected)

    assert fs.read_file("shared.txt") == "external edit"


def test_safe_path_rejects_symlinks_even_when_target_is_inside_workspace(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "file.txt").write_text("safe", encoding="utf-8")
    (tmp_path / "alias").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(ValueError, match="Symbolic links"):
        fs.read_file("alias/file.txt")


def test_safe_path_rejects_windows_style_parent_traversal(tmp_path: Path):
    fs = ProjectFilesystem(tmp_path)
    with pytest.raises(ValueError, match="escapes"):
        fs.safe_path(r"..\\outside.txt")


def test_delete_file_requires_current_fingerprint(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("shared.txt", "initial")
    expected = hashlib.sha256(b"initial").hexdigest()
    (tmp_path / "shared.txt").write_text("newer user edit", encoding="utf-8")
    with pytest.raises(RuntimeError, match="changed concurrently"):
        fs.delete_file("shared.txt", expected_sha256=expected)
    assert fs.read_file("shared.txt") == "newer user edit"


def test_append_rejects_stale_read_without_losing_external_edit(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("shared.txt", "initial")
    expected = hashlib.sha256(b"initial").hexdigest()
    (tmp_path / "shared.txt").write_text("user update", encoding="utf-8")
    with pytest.raises(RuntimeError, match="changed concurrently"):
        fs.append_file("shared.txt", "\\nagent append", expected_sha256=expected)
    assert fs.read_file("shared.txt") == "user update"


def test_replace_rejects_stale_read_without_losing_external_edit(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("shared.txt", "value = 1\\n")
    expected = hashlib.sha256(b"value = 1\\n").hexdigest()
    (tmp_path / "shared.txt").write_text("value = 1\\n# user note\\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="changed concurrently"):
        fs.replace_in_file(
            "shared.txt", "value = 1", "value = 2",
            expected_sha256=expected,
        )
    assert fs.read_file("shared.txt") == "value = 1\\n# user note\\n"
