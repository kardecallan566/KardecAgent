from __future__ import annotations

import pytest

from kardecagent.studio_protocol import (
    StudioProtocolError,
    _cognitive_registry_command,
)


def _command(kind: str, root, **payload):
    return {
        "type": kind,
        "payload": {"project_root": str(root), **payload},
    }


def test_cognitive_registry_get_returns_empty_project_snapshot(tmp_path):
    result = _cognitive_registry_command(
        tmp_path,
        _command("cognitive.registry.get", tmp_path),
    )

    assert result["project_path"] == str(tmp_path)
    assert result["snapshot"] == {
        "schema_version": 1,
        "models": {"profiles": []},
        "specialists": {"specialists": []},
    }


def test_cognitive_registry_save_validates_and_reads_back(tmp_path):
    snapshot = {
        "schema_version": 1,
        "models": {"profiles": []},
        "specialists": {"specialists": []},
    }

    result = _cognitive_registry_command(
        tmp_path,
        _command("cognitive.registry.save", tmp_path, snapshot=snapshot),
    )

    assert result["snapshot"] == snapshot
    assert (tmp_path / ".kardecagent" / "cognitive-registry.json").is_file()


def test_cognitive_registry_rejects_another_project_root(tmp_path):
    other = tmp_path / "other"
    other.mkdir()

    with pytest.raises(StudioProtocolError, match="does not match"):
        _cognitive_registry_command(
            tmp_path,
            _command("cognitive.registry.get", other),
        )


def test_cognitive_registry_rejects_invalid_snapshot_without_overwriting(tmp_path):
    store_path = tmp_path / ".kardecagent" / "cognitive-registry.json"
    store_path.parent.mkdir()
    store_path.write_text('{"preserve": true}', encoding="utf-8")

    with pytest.raises(ValueError):
        _cognitive_registry_command(
            tmp_path,
            _command(
                "cognitive.registry.save",
                tmp_path,
                snapshot={"schema_version": 1, "models": {}, "specialists": {}, "extra": True},
            ),
        )

    assert store_path.read_text(encoding="utf-8") == '{"preserve": true}'
