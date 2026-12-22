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
    try:
        (tmp_path / "alias").symlink_to(tmp_path / "real", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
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
        fs.append_file("shared.txt", "\nagent append", expected_sha256=expected)
    assert fs.read_file("shared.txt") == "user update"


def test_replace_rejects_stale_read_without_losing_external_edit(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("shared.txt", "value = 1\n")
    expected = hashlib.sha256(b"value = 1\n").hexdigest()
    (tmp_path / "shared.txt").write_text("value = 1\n# user note\n", encoding="utf-8", newline="\n")
    with pytest.raises(RuntimeError, match="changed concurrently"):
        fs.replace_in_file(
            "shared.txt", "value = 1", "value = 2",
            expected_sha256=expected,
        )
    assert fs.read_file("shared.txt") == "value = 1\n# user note\n"


def test_write_files_transaction_commits_all_files_after_validation(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "value = 1\n")
    fs.write_file("nested/two.py", "value = 2\n")
    result = fs.write_files_transaction([
        {
            "path": "one.py", "content": "value = 10\n",
            "expected_sha256": hashlib.sha256(b"value = 1\n").hexdigest(),
        },
        {
            "path": "nested/two.py", "content": "value = 20\n",
            "expected_sha256": hashlib.sha256(b"value = 2\n").hexdigest(),
        },
    ])

    assert result["committed"] is True
    assert result["file_count"] == 2
    assert result["changed_paths"] == ["one.py", "nested/two.py"]
    assert fs.read_file("one.py") == "value = 10\n"
    assert fs.read_file("nested/two.py") == "value = 20\n"


def test_write_files_transaction_validates_every_fingerprint_before_writing(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "value = 1\n")
    fs.write_file("two.py", "value = 2\n")
    (tmp_path / "two.py").write_text("user edit\n", encoding="utf-8", newline="\n")

    with pytest.raises(RuntimeError, match="changed concurrently"):
        fs.write_files_transaction([
            {
                "path": "one.py", "content": "agent edit\n",
                "expected_sha256": hashlib.sha256(b"value = 1\n").hexdigest(),
            },
            {
                "path": "two.py", "content": "agent edit\n",
                "expected_sha256": hashlib.sha256(b"value = 2\n").hexdigest(),
            },
        ])

    assert fs.read_file("one.py") == "value = 1\n"
    assert fs.read_file("two.py") == "user edit\n"


def test_write_files_transaction_rejects_duplicate_paths_and_invalid_shapes(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "value = 1\n")
    change = {
        "path": "one.py", "content": "value = 2\n",
        "expected_sha256": hashlib.sha256(b"value = 1\n").hexdigest(),
    }
    with pytest.raises(ValueError, match="duplicate"):
        fs.write_files_transaction([change, change])
    with pytest.raises(ValueError, match="invalid shape"):
        fs.write_files_transaction([{"path": "one.py", "content": "x"}])
    assert fs.read_file("one.py") == "value = 1\n"


def test_write_files_transaction_rejects_path_escape_without_mutation(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "value = 1\n")
    with pytest.raises(ValueError, match="escapes"):
        fs.write_files_transaction([
            {
                "path": "one.py", "content": "value = 2\n",
                "expected_sha256": hashlib.sha256(b"value = 1\n").hexdigest(),
            },
            {
                "path": "../outside.py", "content": "unsafe",
                "expected_sha256": "0" * 64,
            },
        ])
    assert fs.read_file("one.py") == "value = 1\n"


def test_write_files_transaction_rolls_back_prior_replacements_on_commit_failure(tmp_path: Path, monkeypatch):
    import hashlib
    import kardecagent.tools.filesystem as filesystem_module

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "one = 1\n")
    fs.write_file("two.py", "two = 2\n")
    original_replace = filesystem_module.os.replace
    def fail_second_destination_replace(source, destination):
        if Path(destination) == tmp_path / "two.py":
            raise OSError("simulated second-file commit failure")
        return original_replace(source, destination)

    monkeypatch.setattr(filesystem_module.os, "replace", fail_second_destination_replace)
    with pytest.raises(OSError, match="simulated"):
        fs.write_files_transaction([
            {
                "path": "one.py", "content": "one = 10\n",
                "expected_sha256": hashlib.sha256(b"one = 1\n").hexdigest(),
            },
            {
                "path": "two.py", "content": "two = 20\n",
                "expected_sha256": hashlib.sha256(b"two = 2\n").hexdigest(),
            },
        ])

    assert fs.read_file("one.py") == "one = 1\n"
    assert fs.read_file("two.py") == "two = 2\n"
    assert not list(tmp_path.rglob("*.kardecagent-tmp"))



def test_file_transaction_journal_recovers_partial_commit_on_filesystem_startup(tmp_path: Path):
    import hashlib
    from kardecagent.tools.transaction_journal import FileTransactionJournal

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "one = 1\\n")
    fs.write_file("two.py", "two = 2\\n")
    one = tmp_path / "one.py"
    two = tmp_path / "two.py"
    staged_one = tmp_path / ".one.py.recovery-fixture.kardecagent-tmp"
    staged_two = tmp_path / ".two.py.recovery-fixture.kardecagent-tmp"
    journal = FileTransactionJournal(tmp_path)
    identifier = journal.prepare([
        {
            "path": one, "temporary": staged_one,
            "original": b"one = 1\\n", "replacement": b"one = 10\\n",
            "mode": one.stat().st_mode,
        },
        {
            "path": two, "temporary": staged_two,
            "original": b"two = 2\\n", "replacement": b"two = 20\\n",
            "mode": two.stat().st_mode,
        },
    ])

    # Simulate process termination after the first atomic replacement.
    one.write_bytes(b"one = 10\\n")
    staged_one.write_bytes(b"one = 10\\n")
    staged_two.write_bytes(b"two = 20\\n")

    recovered = ProjectFilesystem(tmp_path)

    assert recovered.recovery_conflicts == []
    assert one.read_bytes() == b"one = 1\\n"
    assert two.read_bytes() == b"two = 2\\n"
    assert not journal._journal_path(identifier).exists()
    assert not staged_one.exists()
    assert not staged_two.exists()


def test_file_transaction_recovery_preserves_external_edits_and_reports_conflict(tmp_path: Path):
    from kardecagent.tools.transaction_journal import FileTransactionJournal

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("shared.py", "value = 1\\n")
    target = tmp_path / "shared.py"
    staged = tmp_path / ".shared.py.conflict.kardecagent-tmp"
    journal = FileTransactionJournal(tmp_path)
    identifier = journal.prepare([{
        "path": target, "temporary": staged,
        "original": b"value = 1\\n", "replacement": b"value = 2\\n",
        "mode": target.stat().st_mode,
    }])
    target.write_bytes(b"value = 2\\n")
    target.write_bytes(b"# external edit\\n")

    recovered = ProjectFilesystem(tmp_path)

    assert target.read_bytes() == b"# external edit\\n"
    assert recovered.recovery_conflicts == [{
        "transaction_id": identifier,
        "paths": ["shared.py"],
        "status": "conflict",
    }]
    assert journal._journal_path(identifier).is_file()


def test_file_transaction_journal_corruption_blocks_workspace_writes(tmp_path: Path):
    from kardecagent.tools.transaction_journal import TransactionJournalError

    journal_dir = tmp_path / ".kardecagent" / "transactions"
    journal_dir.mkdir(parents=True)
    (journal_dir / ("a" * 32 + ".json")).write_text("{broken", encoding="utf-8")

    with pytest.raises(TransactionJournalError, match="unreadable"):
        ProjectFilesystem(tmp_path)


def test_write_files_transaction_returns_durable_transaction_id_and_cleans_journal(tmp_path: Path):
    import hashlib

    fs = ProjectFilesystem(tmp_path)
    fs.write_file("one.py", "value = 1\\n")
    fs.write_file("two.py", "value = 2\\n")
    result = fs.write_files_transaction([
        {
            "path": "one.py", "content": "value = 10\\n",
            "expected_sha256": hashlib.sha256(b"value = 1\\n").hexdigest(),
        },
        {
            "path": "two.py", "content": "value = 20\\n",
            "expected_sha256": hashlib.sha256(b"value = 2\\n").hexdigest(),
        },
    ])

    assert len(result["transaction_id"]) == 32
    assert result["committed"] is True
    assert not list((tmp_path / ".kardecagent" / "transactions").glob("*.json"))
    assert not list(tmp_path.rglob("*.kardecagent-tmp"))
