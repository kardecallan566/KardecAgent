from __future__ import annotations

import json

import pytest

from kardecagent.agent.cognitive.contracts import (
    ModelProfile,
    ModelRegistrySnapshot,
    ResourceRequirements,
    SpecialistProfile,
    SpecialistRegistrySnapshot,
)
from kardecagent.agent.cognitive.registry_store import (
    CognitiveRegistrySnapshot,
    CognitiveRegistryStore,
    CognitiveRegistryStoreError,
)


def _snapshot() -> CognitiveRegistrySnapshot:
    model = ModelProfile(
        profile_id="ollama-qwen-small",
        provider="ollama",
        model_id="qwen3.5:4b",
        display_name="Qwen local",
        metadata_source="user_configured",
        capabilities=("chat",),
    )
    specialist = SpecialistProfile(
        specialist_id="python-reviewer",
        display_name="Python reviewer",
        version="1.0.0",
        role="code_review",
        capabilities=("python", "review"),
        input_schema_versions=(1,),
        output_schema_versions=(1,),
        resource_requirements=ResourceRequirements(ram_bytes=2_000_000_000),
        model_profile_id=model.profile_id,
        requires_approval=True,
    )
    return CognitiveRegistrySnapshot(
        models=ModelRegistrySnapshot((model,)),
        specialists=SpecialistRegistrySnapshot((specialist,)),
    )


def test_missing_registry_returns_empty_snapshots(tmp_path):
    store = CognitiveRegistryStore(tmp_path)
    loaded = store.load()
    assert loaded.models.profiles == ()
    assert loaded.specialists.specialists == ()


def test_registry_round_trips_atomically(tmp_path):
    store = CognitiveRegistryStore(tmp_path)
    path = store.save(_snapshot())
    assert path == tmp_path / ".kardecagent" / "cognitive-registry.json"
    loaded = store.load()
    expected = _snapshot()
    assert [item.profile_id for item in loaded.models.profiles] == [
        item.profile_id for item in expected.models.profiles
    ]
    assert [item.model_id for item in loaded.models.profiles] == [
        item.model_id for item in expected.models.profiles
    ]
    assert [item.specialist_id for item in loaded.specialists.specialists] == [
        item.specialist_id for item in expected.specialists.specialists
    ]
    assert not list(path.parent.glob("*.tmp"))


def test_registry_rejects_unknown_fields_and_bad_json(tmp_path):
    store = CognitiveRegistryStore(tmp_path)
    store.path.parent.mkdir()
    store.path.write_text(json.dumps({
        "schema_version": 1, "models": {"profiles": []},
        "specialists": {"specialists": []}, "executable": "no",
    }), encoding="utf-8")
    with pytest.raises(CognitiveRegistryStoreError, match="unknown fields"):
        store.load()
    store.path.write_text("{broken", encoding="utf-8")
    with pytest.raises(CognitiveRegistryStoreError, match="invalid JSON"):
        store.load()


def test_registry_rejects_specialist_model_reference_that_does_not_exist():
    specialist = SpecialistProfile(
        specialist_id="orphan", display_name="Orphan", version="1",
        role="analysis", capabilities=(), input_schema_versions=(1,),
        output_schema_versions=(1,), model_profile_id="missing",
    )
    with pytest.raises(CognitiveRegistryStoreError, match="unknown model profile"):
        CognitiveRegistrySnapshot(
            models=ModelRegistrySnapshot(()),
            specialists=SpecialistRegistrySnapshot((specialist,)),
        )


def test_registry_rejects_symlink_directory(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    link = tmp_path / ".kardecagent"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
    with pytest.raises(CognitiveRegistryStoreError, match="symlink"):
        CognitiveRegistryStore(tmp_path).save(_snapshot())


def test_registry_rejects_oversized_file(tmp_path):
    store = CognitiveRegistryStore(tmp_path)
    store.path.parent.mkdir()
    store.path.write_text(" " * (store.MAX_REGISTRY_BYTES + 1), encoding="utf-8")
    with pytest.raises(CognitiveRegistryStoreError, match="2 MiB"):
        store.load()
