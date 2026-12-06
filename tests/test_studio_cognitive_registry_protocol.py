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
    snapshot = result["snapshot"]
    assert snapshot["schema_version"] == 1
    assert snapshot["models"]["profiles"] == []
    assert snapshot["specialists"]["specialists"] == []
    assert snapshot["models"]["schema_version"] == 1
    assert snapshot["specialists"]["schema_version"] == 1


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

    persisted = result["snapshot"]
    assert persisted["schema_version"] == snapshot["schema_version"]
    assert persisted["models"]["profiles"] == []
    assert persisted["specialists"]["specialists"] == []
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



def test_read_message_allows_bounded_cognitive_registry_save(monkeypatch):
    import io
    import json

    from kardecagent import studio_protocol

    command = {
        "type": "cognitive.registry.save",
        "schema_version": 1,
        "command_id": "registry-large-save",
        "payload": {"snapshot": {"padding": "x" * (studio_protocol.MAX_MESSAGE_BYTES + 100)}},
    }
    monkeypatch.setattr(
        studio_protocol.sys,
        "stdin",
        io.StringIO(json.dumps(command) + "\n"),
    )

    parsed = studio_protocol._read_message()

    assert parsed["command_id"] == "registry-large-save"
