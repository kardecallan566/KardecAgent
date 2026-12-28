from __future__ import annotations

"""Local hardware inventory and conservative model memory-fit estimates.

All measurements are best-effort. Missing platform/provider data remains None;
estimates are never presented as runtime measurements.
"""

from dataclasses import asdict, dataclass
import os
import platform
import re
import shutil
import subprocess
from typing import Any


@dataclass(frozen=True, slots=True)
class GPUDevice:
    name: str
    vendor: str | None = None
    memory_total_bytes: int | None = None
    memory_free_bytes: int | None = None
    source: str = "unknown"


@dataclass(frozen=True, slots=True)
class HardwareSnapshot:
    cpu_model: str | None
    logical_cores: int | None
    physical_memory_total_bytes: int | None
    physical_memory_available_bytes: int | None
    disk_free_bytes: int | None
    gpus: tuple[GPUDevice, ...] = ()
    sources: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["gpus"] = [asdict(device) for device in self.gpus]
        result["sources"] = list(self.sources)
        return result


@dataclass(frozen=True, slots=True)
class ModelFitEstimate:
    model: str
    status: str
    estimated_weight_bytes: int | None
    estimated_runtime_bytes: int | None
    available_vram_bytes: int | None
    available_ram_bytes: int | None
    confidence: str
    reasons: tuple[str, ...]
    estimated_kv_cache_bytes: int | None = None
    context_tokens: int | None = None

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["reasons"] = list(self.reasons)
        return result


@dataclass(frozen=True, slots=True)
class KVCacheEstimate:
    status: str
    context_tokens: int
    kv_cache_type: str
    estimated_bytes: int | None
    bytes_per_token: float | None
    layers: int | None
    kv_heads: int | None
    head_dimension: int | None
    confidence: str
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["reasons"] = list(self.reasons)
        return result


_QUANT_BITS = {
    "Q2": 2.6, "Q3": 3.4, "Q4": 4.5, "Q5": 5.5,
    "Q6": 6.5, "Q8": 8.5, "F16": 16.0, "BF16": 16.0, "F32": 32.0,
}


def _read_memory() -> tuple[int | None, int | None, str | None]:
    try:
        import psutil  # type: ignore[import-not-found]
        memory = psutil.virtual_memory()
        return int(memory.total), int(memory.available), "psutil"
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys), int(status.ullAvailPhys), "windows_global_memory_status"
        except Exception:
            pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        available_pages = os.sysconf("SC_AVPHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return int(pages * page_size), int(available_pages * page_size), "sysconf"
    except (AttributeError, OSError, ValueError):
        return None, None, None


def _nvidia_devices() -> tuple[GPUDevice, ...]:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return ()
    try:
        completed = subprocess.run(
            [executable, "--query-gpu=name,memory.total,memory.free",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=False,
         stdin=subprocess.DEVNULL)
        if completed.returncode != 0:
            return ()
        devices = []
        for line in completed.stdout.splitlines():
            fields = [field.strip() for field in line.split(",")]
            if len(fields) != 3:
                continue
            try:
                total = int(fields[1]) * 1024 * 1024
                free = int(fields[2]) * 1024 * 1024
            except ValueError:
                total = free = None
            devices.append(GPUDevice(
                name=fields[0], vendor="NVIDIA", memory_total_bytes=total,
                memory_free_bytes=free, source="nvidia-smi",
            ))
        return tuple(devices)
    except (OSError, subprocess.SubprocessError):
        return ()


def detect_hardware(*, project_path: str | None = None) -> HardwareSnapshot:
    """Collect local hardware facts without requiring optional dependencies."""
    cpu_model = platform.processor().strip() or None
    if cpu_model is None and platform.system() == "Linux":
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as cpuinfo:
                for line in cpuinfo:
                    if line.lower().startswith(("model name", "hardware")):
                        cpu_model = line.split(":", 1)[-1].strip() or None
                        if cpu_model:
                            break
        except OSError:
            pass

    total, available, memory_source = _read_memory()
    gpus = _nvidia_devices()
    sources = ["platform", "os.cpu_count"]
    if memory_source:
        sources.append(memory_source)
    if gpus:
        sources.append("nvidia-smi")

    disk_free = None
    if project_path:
        try:
            disk_free = int(shutil.disk_usage(project_path).free)
            sources.append("shutil.disk_usage")
        except OSError:
            pass

    return HardwareSnapshot(
        cpu_model=cpu_model,
        logical_cores=os.cpu_count(),
        physical_memory_total_bytes=total,
        physical_memory_available_bytes=available,
        disk_free_bytes=disk_free,
        gpus=gpus,
        sources=tuple(sources),
    )


def _quantization_bits(value: str | None) -> float | None:
    if not value:
        return None
    normalized = re.sub(r"[^A-Z0-9]", "", value.upper())
    # Ollama labels commonly include a family prefix such as Q4_K_M.
    match = re.search(r"(Q[234568]|F16|BF16|F32)", normalized)
    return _QUANT_BITS.get(match.group(1)) if match else None


def _architecture_value(model_info: Any, suffix: str) -> int | None:
    if not isinstance(model_info, dict):
        return None
    values = [
        value for key, value in model_info.items()
        if isinstance(key, str) and (key == suffix or key.endswith("." + suffix))
        and isinstance(value, int) and not isinstance(value, bool) and value > 0
    ]
    return min(values) if values else None


def estimate_kv_cache(
    model_info: Any,
    context_tokens: int,
    *,
    kv_cache_type: str = "f16",
) -> KVCacheEstimate:
    """Estimate K+V cache bytes from explicit GGUF architecture metadata.

    Quantized cache byte rates include approximate block metadata overhead.
    Missing architecture facts remain unknown; no head-count or layer defaults
    are inferred from model family names.
    """
    cache_type = kv_cache_type.strip().casefold() if isinstance(kv_cache_type, str) else ""
    bytes_per_element = {
        "f16": 2.0,
        "bf16": 2.0,
        "q8_0": 1.0625,
        "q4_0": 0.5625,
    }.get(cache_type)
    if isinstance(context_tokens, bool) or not isinstance(context_tokens, int) or context_tokens <= 0:
        return KVCacheEstimate(
            "insufficient_data", context_tokens if isinstance(context_tokens, int) else 0,
            cache_type or "unknown", None, None, None, None, None, "none",
            ("Context token count must be a positive integer.",),
        )
    layers = _architecture_value(model_info, "block_count")
    query_heads = _architecture_value(model_info, "attention.head_count")
    kv_heads = _architecture_value(model_info, "attention.head_count_kv")
    embedding_length = _architecture_value(model_info, "embedding_length")
    if not all((layers, query_heads, kv_heads, embedding_length, bytes_per_element)):
        missing = [
            name for name, value in (
                ("block_count", layers), ("attention.head_count", query_heads),
                ("attention.head_count_kv", kv_heads), ("embedding_length", embedding_length),
                ("supported kv_cache_type", bytes_per_element),
            ) if not value
        ]
        return KVCacheEstimate(
            "insufficient_data", context_tokens, cache_type or "unknown",
            None, None, layers, kv_heads, None, "none",
            ("Missing or unsupported KV-cache metadata: " + ", ".join(missing),),
        )
    if embedding_length % query_heads:
        return KVCacheEstimate(
            "insufficient_data", context_tokens, cache_type, None, None,
            layers, kv_heads, None, "none",
            ("Embedding length is not divisible by the query attention head count.",),
        )
    head_dimension = embedding_length // query_heads
    bytes_per_token = 2 * layers * kv_heads * head_dimension * bytes_per_element
    estimated = int(bytes_per_token * context_tokens)
    return KVCacheEstimate(
        "estimated", context_tokens, cache_type, estimated, bytes_per_token,
        layers, kv_heads, head_dimension, "estimated",
        ("Uses reported layer/head/embedding metadata and the selected cache type.",
         "Allocator alignment, sliding-window attention and runtime-specific cache layout may change actual usage."),
    )


def estimate_model_fit(
    profile: Any,
    hardware: HardwareSnapshot,
    *,
    runtime_overhead_factor: float = 1.25,
    safety_fraction: float = 0.20,
    context_tokens: int | None = None,
    model_info: Any = None,
    kv_cache_type: str = "f16",
) -> ModelFitEstimate:
    """Estimate whether model weights fit; KV cache and runtime specifics stay caveated.

    This is a preflight estimate, not a guarantee. Unknown quantization or model
    size returns insufficient_data rather than assuming a convenient default.
    """
    model = str(getattr(profile, "model", "unknown") or "unknown")
    parameters = getattr(profile, "parameter_billions", None)
    bits = _quantization_bits(getattr(profile, "quantization", None))
    if not isinstance(parameters, (int, float)) or parameters <= 0 or bits is None:
        return ModelFitEstimate(
            model, "insufficient_data", None, None, None,
            hardware.physical_memory_available_bytes, "none",
            ("Parameter count or supported quantization metadata is unknown.",),
        )

    weight_bytes = int(parameters * 1_000_000_000 * bits / 8 * 1.10)
    kv_estimate = (
        estimate_kv_cache(model_info, context_tokens, kv_cache_type=kv_cache_type)
        if context_tokens is not None and model_info is not None else None
    )
    kv_bytes = kv_estimate.estimated_bytes if kv_estimate and kv_estimate.status == "estimated" else None
    runtime_bytes = int(weight_bytes * runtime_overhead_factor) + (kv_bytes or 0)
    gpu_free_values = [
        gpu.memory_free_bytes for gpu in hardware.gpus
        if isinstance(gpu.memory_free_bytes, int) and gpu.memory_free_bytes > 0
    ]
    vram_available = sum(gpu_free_values) if gpu_free_values else None
    ram_available = hardware.physical_memory_available_bytes
    reasons = [
        "Weight size is an estimate derived from parameter count and quantization.",
        "Runtime overhead is a conservative multiplier; KV cache is included only when architecture metadata is available.",
    ]
    if context_tokens is not None and kv_bytes is None:
        reasons.append("KV cache could not be estimated from complete architecture metadata.")
    if vram_available is not None:
        safe_vram = int(vram_available * (1 - safety_fraction))
        if runtime_bytes <= safe_vram:
            return ModelFitEstimate(model, "compatible", weight_bytes, runtime_bytes,
                                    vram_available, ram_available, "estimated", tuple(reasons),
                                    estimated_kv_cache_bytes=kv_bytes, context_tokens=context_tokens)
        reasons.append("Estimated runtime footprint exceeds the safety-adjusted free VRAM.")
    if ram_available is not None:
        safe_ram = int(ram_available * (1 - safety_fraction))
        # CPU/offload path has additional staging and allocator overhead.
        offload_bytes = int(runtime_bytes * 1.15)
        if offload_bytes <= safe_ram:
            reasons.append("A CPU/RAM or partial-offload path may fit; runtime speed is not predicted.")
            return ModelFitEstimate(model, "compatible_with_offload", weight_bytes,
                                    offload_bytes, vram_available, ram_available,
                                    "estimated", tuple(reasons),
                                    estimated_kv_cache_bytes=kv_bytes, context_tokens=context_tokens)
    if vram_available is None and ram_available is None:
        return ModelFitEstimate(model, "insufficient_data", weight_bytes, runtime_bytes,
                                None, None, "low",
                                ("No usable free VRAM or available RAM measurement.",))
    reasons.append("Estimated footprint exceeds available memory after the safety reserve.")
    return ModelFitEstimate(model, "incompatible", weight_bytes, runtime_bytes,
                            vram_available, ram_available, "estimated", tuple(reasons),
                            estimated_kv_cache_bytes=kv_bytes, context_tokens=context_tokens)
