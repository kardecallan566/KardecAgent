from __future__ import annotations

import pytest

from kardecagent.llm.hardware import (
    GPUDevice,
    HardwareSnapshot,
    estimate_kv_cache,
    estimate_model_fit,
)
from kardecagent.llm.model_capabilities import ModelCapabilityProfile
from kardecagent.llm.ollama import OllamaClient
from kardecagent.llm.runtime_telemetry import parse_ollama_ps_response


def _architecture():
    return {
        "llama.block_count": 32,
        "llama.attention.head_count": 32,
        "llama.attention.head_count_kv": 8,
        "llama.embedding_length": 4096,
        "llama.context_length": 8192,
    }


def test_kv_cache_estimate_uses_architecture_and_context():
    result = estimate_kv_cache(_architecture(), 4096)

    assert result.status == "estimated"
    assert result.layers == 32
    assert result.kv_heads == 8
    assert result.head_dimension == 128
    assert result.bytes_per_token == 131072
    assert result.estimated_bytes == 536870912
    assert result.kv_cache_type == "f16"


def test_kv_cache_estimate_supports_explicit_quantized_cache_type():
    result = estimate_kv_cache(_architecture(), 2048, kv_cache_type="q8_0")

    assert result.status == "estimated"
    assert result.estimated_bytes == int(2 * 32 * 8 * 128 * 1.0625 * 2048)


def test_kv_cache_estimate_preserves_missing_architecture_as_unknown():
    result = estimate_kv_cache(
        {"llama.block_count": 32, "llama.embedding_length": 4096,
         "llama.attention.head_count": 32},
        4096,
    )

    assert result.status == "insufficient_data"
    assert result.estimated_bytes is None
    assert "attention.head_count_kv" in result.reasons[0]


@pytest.mark.parametrize("context_tokens", [0, -1, True, 1.5])
def test_kv_cache_estimate_rejects_invalid_context(context_tokens):
    result = estimate_kv_cache(_architecture(), context_tokens)
    assert result.status == "insufficient_data"
    assert result.estimated_bytes is None


def test_model_fit_includes_kv_cache_when_requested():
    profile = ModelCapabilityProfile(
        model="llama-test", parameter_billions=3.0, quantization="Q4_K_M"
    )
    hardware = HardwareSnapshot(
        cpu_model="test", logical_cores=8,
        physical_memory_total_bytes=32_000_000_000,
        physical_memory_available_bytes=24_000_000_000,
        disk_free_bytes=None,
        gpus=(GPUDevice("test", "NVIDIA", 8_000_000_000, 7_000_000_000),),
    )

    without_cache = estimate_model_fit(profile, hardware)
    with_cache = estimate_model_fit(
        profile, hardware, context_tokens=4096, model_info=_architecture()
    )

    assert with_cache.estimated_kv_cache_bytes == 536870912
    assert with_cache.context_tokens == 4096
    assert with_cache.estimated_runtime_bytes == (
        without_cache.estimated_runtime_bytes + 536870912
    )


def test_parse_ollama_ps_response_reports_loaded_model_memory():
    snapshot = parse_ollama_ps_response({
        "models": [{
            "name": "qwen3.5:4b",
            "model": "qwen3.5:4b",
            "digest": "sha256:abc",
            "size": 5_000_000_000,
            "size_vram": 4_000_000_000,
            "context_length": 8192,
            "expires_at": "2026-12-04T12:00:00Z",
            "details": {"family": "qwen", "parameter_size": "4B"},
        }]
    }, observed_at="2026-12-04T12:00:00+00:00")

    model = snapshot.models[0]
    assert model.name == "qwen3.5:4b"
    assert model.digest == "sha256:abc"
    assert model.size_bytes == 5_000_000_000
    assert model.size_vram_bytes == 4_000_000_000
    assert model.ram_resident_bytes == 1_000_000_000
    assert model.context_length == 8192
    assert snapshot.total_model_bytes == 5_000_000_000
    assert snapshot.total_vram_bytes == 4_000_000_000
    assert snapshot.total_ram_resident_bytes == 1_000_000_000


def test_runtime_snapshot_keeps_missing_measurements_unknown():
    snapshot = parse_ollama_ps_response({
        "models": [{"name": "unknown-model", "size": 1234}]
    }, observed_at="fixed")

    assert snapshot.models[0].size_vram_bytes is None
    assert snapshot.models[0].context_length is None
    assert snapshot.models[0].ram_resident_bytes is None
    assert snapshot.total_vram_bytes is None
    assert snapshot.total_ram_resident_bytes is None


def test_parse_ollama_ps_response_rejects_invalid_envelope():
    with pytest.raises(ValueError, match="models array"):
        parse_ollama_ps_response({"running": []})


def test_ollama_client_reads_live_running_models_endpoint(monkeypatch):
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"models": [{
                "name": "qwen3.5:4b", "size": 1000, "size_vram": 700,
                "context_length": 4096,
            }]}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("kardecagent.llm.ollama.httpx.get", fake_get)
    client = OllamaClient(base_url="http://127.0.0.1:11434", model="qwen3.5:4b")

    snapshot = client.get_runtime_memory_snapshot()

    assert calls[0][0] == "http://127.0.0.1:11434/api/ps"
    assert calls[0][1]["timeout"] == client.timeout
    assert snapshot.models[0].name == "qwen3.5:4b"
    assert snapshot.total_vram_bytes == 700


def test_ollama_model_fit_estimate_uses_cached_show_architecture(monkeypatch):
    from kardecagent.llm.hardware import GPUDevice, HardwareSnapshot
    from kardecagent.llm.model_capabilities import ModelCapabilityProfile

    client = OllamaClient(model="llama-test")
    profile = ModelCapabilityProfile(
        model="llama-test", parameter_billions=3.0, quantization="Q4_K_M"
    )
    monkeypatch.setattr(client, "get_model_capability_profile", lambda: profile)
    client._model_metadata = {"model_info": _architecture()}
    hardware = HardwareSnapshot(
        cpu_model="test", logical_cores=8,
        physical_memory_total_bytes=32_000_000_000,
        physical_memory_available_bytes=24_000_000_000,
        disk_free_bytes=None,
        gpus=(GPUDevice("test", "NVIDIA", 8_000_000_000, 7_000_000_000),),
    )

    result = client.get_model_fit_estimate(hardware, context_tokens=4096)

    assert result.estimated_kv_cache_bytes == 536870912
    assert result.context_tokens == 4096
