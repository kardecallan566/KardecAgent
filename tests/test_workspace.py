from pathlib import Path
import subprocess

import pytest

from kardecagent.tools.workspace import WorkspaceSnapshot, git_has_rename_or_copy


def init_git(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-m", "fixture"],
        cwd=root, check=True, capture_output=True,
    )


def test_new_file_is_removed_on_restore(tmp_path: Path):
    (tmp_path / "tracked.txt").write_text("original", encoding="utf-8")
    init_git(tmp_path)
    snapshot = WorkspaceSnapshot.for_git_repo(tmp_path)

    (tmp_path / "outside.txt").write_text("created", encoding="utf-8")
    assert git_has_rename_or_copy(tmp_path) is False
    assert snapshot.restore({"outside.txt"}) == ["outside.txt"]
    assert not (tmp_path / "outside.txt").exists()


def test_dirty_file_is_restored_byte_for_byte(tmp_path: Path):
    (tmp_path / "outside.txt").write_bytes(b"before\x00bytes")
    init_git(tmp_path)
    (tmp_path / "outside.txt").write_bytes(b"user changes")
    snapshot = WorkspaceSnapshot.for_git_repo(tmp_path)

    (tmp_path / "outside.txt").write_bytes(b"agent changed it")
    assert snapshot.restore({"outside.txt"}) == ["outside.txt"]
    assert (tmp_path / "outside.txt").read_bytes() == b"user changes"


def test_deleted_file_is_restored(tmp_path: Path):
    (tmp_path / "outside.txt").write_bytes(b"keep me")
    init_git(tmp_path)
    snapshot = WorkspaceSnapshot.for_git_repo(tmp_path)

    (tmp_path / "outside.txt").unlink()
    assert snapshot.restore({"outside.txt"}) == ["outside.txt"]
    assert (tmp_path / "outside.txt").read_bytes() == b"keep me"


def test_inside_scope_changes_can_be_kept(tmp_path: Path):
    (tmp_path / "inside.txt").write_text("before", encoding="utf-8")
    init_git(tmp_path)
    snapshot = WorkspaceSnapshot.for_git_repo(tmp_path)

    (tmp_path / "inside.txt").write_text("after", encoding="utf-8")
    assert snapshot.files["inside.txt"].data == b"before"
    assert snapshot.restore(set()) == []


def test_project_snapshot_detects_non_git_changes(tmp_path: Path):
    (tmp_path / "inside.txt").write_text("before", encoding="utf-8")
    snapshot = WorkspaceSnapshot.for_project(tmp_path)
    (tmp_path / "new.txt").write_text("created", encoding="utf-8")
    (tmp_path / "inside.txt").write_text("after", encoding="utf-8")
    after = WorkspaceSnapshot.for_project(tmp_path)
    assert after.changed_paths(snapshot) == {"inside.txt", "new.txt"}


def test_symlink_is_not_auto_remediated(tmp_path: Path):
    (tmp_path / "outside.txt").write_text("safe", encoding="utf-8")
    init_git(tmp_path)
    try:
        (tmp_path / "link.txt").symlink_to(tmp_path / "outside.txt")
    except OSError:
        pytest.skip("Symlink creation not permitted in this Windows environment")
    snapshot = WorkspaceSnapshot.for_git_repo(tmp_path)

    with pytest.raises(RuntimeError, match="symlink"):
        snapshot.restore({"link.txt"})



def test_recorded_artifacts_are_verified_against_current_disk_bytes(tmp_path: Path):
    import hashlib

    from kardecagent.tools.workspace import verify_recorded_changes

    target = tmp_path / "artifact.txt"
    target.write_bytes(b"verified")
    change = {
        "path": "artifact.txt",
        "exists_after": True,
        "sha256_after": hashlib.sha256(b"verified").hexdigest(),
    }
    assert verify_recorded_changes(tmp_path, [change])["verified"] is True

    target.write_bytes(b"changed externally")
    report = verify_recorded_changes(tmp_path, [change])
    assert report["verified"] is False
    assert report["files"][0]["status"] == "mismatch"


def test_recorded_artifact_verification_checks_expected_deletion(tmp_path: Path):
    from kardecagent.tools.workspace import verify_recorded_changes

    report = verify_recorded_changes(tmp_path, [{
        "path": "removed.txt",
        "exists_after": False,
        "sha256_after": None,
    }])
    assert report["verified"] is True


def test_multi_file_rollback_preflights_all_conflicts_before_mutating(tmp_path: Path):
    import base64
    import hashlib

    from kardecagent.tools.workspace import rollback_file_changes

    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_bytes(b"after-first")
    second.write_bytes(b"external-change")
    changes = [
        {
            "path": "first.txt",
            "exists_before": True,
            "before_data_b64": base64.b64encode(b"before-first").decode("ascii"),
            "sha256_after": hashlib.sha256(b"after-first").hexdigest(),
        },
        {
            "path": "second.txt",
            "exists_before": True,
            "before_data_b64": base64.b64encode(b"before-second").decode("ascii"),
            "sha256_after": hashlib.sha256(b"expected-second").hexdigest(),
        },
    ]

    with pytest.raises(RuntimeError, match="rollback conflict"):
        rollback_file_changes(tmp_path, changes)

    assert first.read_bytes() == b"after-first"
    assert second.read_bytes() == b"external-change"



def test_multi_file_rollback_restores_all_files_after_preflight(tmp_path: Path):
    import base64
    import hashlib

    from kardecagent.tools.workspace import rollback_file_changes

    changes = []
    for name in ("one.txt", "two.txt"):
        before = f"before-{name}".encode()
        after = f"after-{name}".encode()
        (tmp_path / name).write_bytes(after)
        changes.append({
            "path": name,
            "exists_before": True,
            "before_data_b64": base64.b64encode(before).decode("ascii"),
            "sha256_after": hashlib.sha256(after).hexdigest(),
        })

    restored = rollback_file_changes(tmp_path, changes)

    assert set(restored) == {"one.txt", "two.txt"}
    assert (tmp_path / "one.txt").read_bytes() == b"before-one.txt"
    assert (tmp_path / "two.txt").read_bytes() == b"before-two.txt"


def _recorded_change(path: str, before: bytes | None, after: bytes | None) -> dict:
    import base64
    import hashlib

    return {
        "path": path,
        "exists_before": before is not None,
        "before_data_b64": base64.b64encode(before).decode("ascii") if before is not None else None,
        "sha256_before": hashlib.sha256(before).hexdigest() if before is not None else None,
        "sha256_after": hashlib.sha256(after).hexdigest() if after is not None else None,
        "exists_after": after is not None,
        "change_id": "change-1",
    }


def test_restore_preview_is_read_only_and_shows_unified_diff(tmp_path: Path):
    from kardecagent.tools.workspace import preview_file_change_restore

    target = tmp_path / "app.py"
    target.write_bytes(b"value = 2\n")
    change = _recorded_change("app.py", b"value = 1\n", b"value = 2\n")

    preview = preview_file_change_restore(tmp_path, change)

    assert preview["can_restore"] is True
    assert preview["conflict"] is False
    assert "-value = 2" in preview["diff"]
    assert "+value = 1" in preview["diff"]
    assert target.read_bytes() == b"value = 2\n"


def test_restore_requires_explicit_approval_and_returns_undo_record(tmp_path: Path):
    from kardecagent.tools.workspace import restore_file_change, rollback_file_change

    target = tmp_path / "app.py"
    target.write_bytes(b"value = 2\n")
    change = _recorded_change("app.py", b"value = 1\n", b"value = 2\n")

    with pytest.raises(PermissionError, match="explicit user approval"):
        restore_file_change(tmp_path, change)

    undo = restore_file_change(tmp_path, change, approved=True)
    assert target.read_bytes() == b"value = 1\n"
    assert undo["operation"] == "restore_file_change"
    assert undo["sha256_after"] is not None

    rollback_file_change(tmp_path, undo)
    assert target.read_bytes() == b"value = 2\n"


def test_restore_refuses_external_edit_after_recorded_change(tmp_path: Path):
    from kardecagent.tools.workspace import preview_file_change_restore, restore_file_change

    target = tmp_path / "app.py"
    target.write_bytes(b"user's newer version\n")
    change = _recorded_change("app.py", b"original\n", b"agent version\n")

    preview = preview_file_change_restore(tmp_path, change)
    assert preview["conflict"] is True
    assert preview["can_restore"] is False

    with pytest.raises(RuntimeError, match="restore conflict"):
        restore_file_change(tmp_path, change, approved=True)
    assert target.read_bytes() == b"user's newer version\n"


def test_restore_created_file_removes_only_the_recorded_version(tmp_path: Path):
    from kardecagent.tools.workspace import restore_file_change

    target = tmp_path / "created.txt"
    target.write_bytes(b"agent-created")
    change = _recorded_change("created.txt", None, b"agent-created")

    undo = restore_file_change(tmp_path, change, approved=True)

    assert not target.exists()
    assert undo["exists_before"] is True
    assert undo["exists_after"] is False
    assert undo["before_data_b64"] is not None


def test_restore_deleted_file_recreates_exact_before_image(tmp_path: Path):
    from kardecagent.tools.workspace import restore_file_change

    change = _recorded_change("deleted.txt", b"original bytes\x00", None)

    undo = restore_file_change(tmp_path, change, approved=True)

    assert (tmp_path / "deleted.txt").read_bytes() == b"original bytes\x00"
    assert undo["exists_before"] is False
    assert undo["exists_after"] is True


def test_restore_rejects_parent_traversal_and_symlink_paths(tmp_path: Path):
    from kardecagent.tools.workspace import preview_file_change_restore

    outside = tmp_path.parent / "outside-restore.txt"
    outside.write_text("do not touch", encoding="utf-8")
    traversal = _recorded_change("../outside-restore.txt", b"old", b"new")
    with pytest.raises(ValueError, match="invalid project-relative path"):
        preview_file_change_restore(tmp_path, traversal)

    real = tmp_path / "real.txt"
    real.write_text("new", encoding="utf-8")
    link = tmp_path / "alias.txt"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("Symlink creation not permitted in this Windows environment")
    symlink_change = _recorded_change("alias.txt", b"old", b"new")
    with pytest.raises(RuntimeError, match="symlink"):
        preview_file_change_restore(tmp_path, symlink_change)
    assert outside.read_text(encoding="utf-8") == "do not touch"
    assert real.read_text(encoding="utf-8") == "new"
