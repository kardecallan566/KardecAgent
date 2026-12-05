# Ollama runtime telemetry and KV-cache-aware model fit

This slice extends the local hardware preflight with live observations from the
Ollama daemon and a metadata-driven KV-cache estimate.

## Live loaded-model telemetry

The client reads `GET /api/ps` on demand. The snapshot records the model name,
manifest digest, total resident size, VRAM allocation, active context length,
and unload expiry when Ollama reports them. Missing fields remain unknown.

The snapshot derives RAM-resident bytes as `max(0, size - size_vram)` only when
both values are present. Aggregate totals are withheld when any member value is
unknown, avoiding misleading partial sums. These values describe the daemon's
current loaded-model inventory; they are not process-wide GPU/RAM measurements.

## KV-cache estimate

For an architecture with explicit GGUF metadata, the estimate uses:

`2 × layers × KV heads × head dimension × context tokens × bytes per element`

The head dimension is derived from embedding length divided by query head count.
Layer count, query heads, KV heads, and embedding length must all be present and
valid. The estimator does not infer missing architecture values from model names.

Supported cache assumptions:
- `f16` / `bf16`: 2 bytes per element
- `q8_0`: approximately 1.0625 bytes per element including block overhead
- `q4_0`: approximately 0.5625 bytes per element including block overhead

The default is `f16`, explicitly exposed in the estimate. Runtime alignment,
sliding-window attention, cache layout, and backend implementation can change
actual usage. The estimate is therefore advisory, not a measurement.

## Integrated fit preflight

`estimate_model_fit(..., context_tokens=..., model_info=...)` adds a KV-cache
estimate to the weight/runtime estimate when the required metadata is available.
If metadata is incomplete, weight fit remains available but the result explains
that KV cache could not be included.

`OllamaClient.get_model_fit_estimate(...)` connects the selected model's
`/api/show` metadata to this calculation. `get_runtime_memory_snapshot()`
provides a separate live observation from `/api/ps`.

## Safety and scope

- All requests remain local to the configured Ollama base URL.
- No model is loaded, unloaded, switched, or benchmarked by these read-only calls.
- No hosted fallback or automatic model selection is introduced.
- Runtime measurements and architecture-derived estimates remain separate.
- A missing `/api/ps` field is unknown, not zero.

## Validation

Unit tests cover the official `/api/ps` response shape, incomplete telemetry,
KV-cache arithmetic, unsupported/missing architecture metadata, and the
Ollama client endpoint wrapper.
