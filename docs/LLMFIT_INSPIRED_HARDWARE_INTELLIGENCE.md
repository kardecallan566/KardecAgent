# Hardware Intelligence and Model Fit

This slice introduces a local, best-effort hardware snapshot and a conservative
model memory preflight inspired by llmfit.

## Hardware inventory
- CPU model and logical core count from the operating system.
- Physical RAM total/available through optional psutil, Windows memory APIs, or
  POSIX sysconf. Missing measurements remain null.
- NVIDIA GPU name and free/total VRAM through `nvidia-smi`, when installed.
- Optional free disk space for a supplied project/model path.

The detector does not install drivers, execute model code, contact hosted
services, or assume that a missing GPU means no accelerator exists.

## Model fit estimate
The estimator consumes the existing model capability profile and uses the
reported parameter count and quantization. It estimates weight memory, applies
runtime overhead and a safety reserve, and classifies the candidate as:
`compatible`, `compatible_with_offload`, `incompatible`, or
`insufficient_data`.

This is not a benchmark and does not promise a model will load. KV-cache usage
depends on architecture, context length, cache type, and runtime; exact layer
and KV-head metadata will be added before making context-specific predictions.
A missing quantization or parameter count is never guessed.

## Next slices
1. Add provider/runtime memory observations and reconcile estimates against
   Ollama loaded-model telemetry.
2. Estimate KV cache from architecture metadata and requested context.
3. Calibrate fit confidence using measured load outcomes and peak RAM/VRAM.
4. Feed fit eligibility into the task-aware router while retaining explicit
   approval for model changes.
5. Surface measurements, estimates, confidence, and provenance in Studio.
