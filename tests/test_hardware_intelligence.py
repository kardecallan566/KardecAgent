from types import SimpleNamespace

from kardecagent.llm.hardware import (
    GPUDevice, HardwareSnapshot, detect_hardware, estimate_model_fit,
)


def test_hardware_detection_returns_explicit_unknowns(monkeypatch):
    monkeypatch.setattr("kardecagent.llm.hardware._read_memory", lambda: (None, None, None))
    monkeypatch.setattr("kardecagent.llm.hardware._nvidia_devices", lambda: ())
    snapshot = detect_hardware()
    assert snapshot.logical_cores is None or snapshot.logical_cores > 0
    assert snapshot.physical_memory_total_bytes is None
    assert snapshot.gpus == ()
    assert "platform" in snapshot.sources


def test_model_fit_compatible_with_vram():
    profile = SimpleNamespace(model="small-q4", parameter_billions=3.0, quantization="Q4_K_M")
    hardware = HardwareSnapshot(
        cpu_model="test", logical_cores=8, physical_memory_total_bytes=16_000_000_000,
        physical_memory_available_bytes=8_000_000_000, disk_free_bytes=None,
        gpus=(GPUDevice("GPU", "NVIDIA", 8_000_000_000, 7_000_000_000, "test"),),
    )
    result = estimate_model_fit(profile, hardware)
    assert result.status == "compatible"
    assert result.estimated_weight_bytes is not None
    assert result.confidence == "estimated"


def test_model_fit_reports_offload_when_vram_is_insufficient_but_ram_is_available():
    profile = SimpleNamespace(model="medium-q4", parameter_billions=7.0, quantization="Q4_0")
    hardware = HardwareSnapshot(
        cpu_model="test", logical_cores=8, physical_memory_total_bytes=32_000_000_000,
        physical_memory_available_bytes=24_000_000_000, disk_free_bytes=None,
        gpus=(GPUDevice("GPU", "NVIDIA", 4_000_000_000, 2_000_000_000, "test"),),
    )
    assert estimate_model_fit(profile, hardware).status == "compatible_with_offload"


def test_unknown_quantization_is_not_guessed():
    profile = SimpleNamespace(model="unknown", parameter_billions=7.0, quantization=None)
    hardware = HardwareSnapshot("test", 8, 16_000_000_000, 8_000_000_000, None)
    result = estimate_model_fit(profile, hardware)
    assert result.status == "insufficient_data"
    assert result.estimated_weight_bytes is None


def test_fit_incompatible_when_memory_is_insufficient():
    profile = SimpleNamespace(model="large-q8", parameter_billions=30.0, quantization="Q8_0")
    hardware = HardwareSnapshot(
        cpu_model="test", logical_cores=4, physical_memory_total_bytes=8_000_000_000,
        physical_memory_available_bytes=2_000_000_000, disk_free_bytes=None,
        gpus=(GPUDevice("GPU", "NVIDIA", 4_000_000_000, 1_000_000_000, "test"),),
    )
    assert estimate_model_fit(profile, hardware).status == "incompatible"
