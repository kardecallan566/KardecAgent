from __future__ import annotations

import os
import sys
import time
from typing import Any


def _token_count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def extract_model_usage(raw: Any) -> dict[str, int | float | None]:
    """Normalize token and provider timing fields without estimating missing usage."""
    payload = raw if isinstance(raw, dict) else {}
    usage = payload.get("usage")
    usage = usage if isinstance(usage, dict) else {}

    input_tokens = _token_count(usage.get("prompt_tokens"))
    output_tokens = _token_count(usage.get("completion_tokens"))
    total_tokens = _token_count(usage.get("total_tokens"))

    # Ollama's non-streaming /api/chat response uses provider-specific counters.
    if input_tokens is None:
        input_tokens = _token_count(payload.get("prompt_eval_count"))
    if output_tokens is None:
        output_tokens = _token_count(payload.get("eval_count"))
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens

    duration_ns = payload.get("total_duration")
    provider_duration_seconds = (
        round(duration_ns / 1_000_000_000, 6)
        if isinstance(duration_ns, (int, float))
        and not isinstance(duration_ns, bool)
        and duration_ns >= 0
        else None
    )
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "provider_duration_seconds": provider_duration_seconds,
    }


def process_memory_snapshot() -> tuple[int | None, str | None]:
    """Return an explicitly labeled process memory measurement when supported."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            ok = psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            )
            if ok:
                return int(counters.WorkingSetSize), "working_set"
        except Exception:
            pass
        return None, None

    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if isinstance(peak, (int, float)) and peak >= 0:
            # Linux and most BSDs report KiB; macOS reports bytes.
            multiplier = 1 if sys.platform == "darwin" else 1024
            return int(peak * multiplier), "peak_rss"
    except Exception:
        pass
    return None, None


def process_metrics(cpu_started: float) -> dict[str, int | float | str | None]:
    """Capture CPU time for this task and a labeled process-memory snapshot."""
    cpu_seconds = max(0.0, time.process_time() - cpu_started)
    memory_bytes, memory_kind = process_memory_snapshot()
    return {
        "process_cpu_seconds": round(cpu_seconds, 3),
        "process_memory_bytes": memory_bytes,
        "process_memory_kind": memory_kind,
    }
