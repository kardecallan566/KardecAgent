# Local Inference Intelligence — Research and Strategic Roadmap

Status: research/planning only. No runtime implementation is authorized by this document.
Last reviewed: 2026-11-28.

## 1. Objective

Prepare KardecAgent to run stronger language models locally while using existing CPU, RAM, GPU/VRAM, and storage efficiently. The target is not merely maximum tokens/second: the agent should remain usable while long-running coding tasks execute.

The future infrastructure must be modular and provider/backend independent. It should select a suitable model and inference engine for each approved task, observe real resource use, enforce a desktop-friendly resource budget, and degrade gracefully when memory or acceleration is unavailable.

This initiative supports the long-term goal of completing software projects end-to-end: planning, implementation, tests, diagnosis, repair, review, and delivery.

## 2. Non-goals and constraints

- This is a research roadmap, not authorization to install engines, download multi-GB weights, run benchmarks, or change the runtime.
- No code or dependency changes are included in this milestone.
- Do not require a hardware upgrade as a prerequisite.
- Do not assume GPU availability, NVIDIA/CUDA, AVX-512, or a specific operating system.
- Do not treat model parameter count, advertised benchmark scores, or model names as reliable proxies for capability.
- Model changes remain subject to KardecAgent's existing explicit approval policy.
- Backend selection must not silently broaden tool permissions, task scope, or autonomy.
- Prefer stable upstream interfaces and isolated processes over linking multiple inference runtimes into the Core process.

## 3. Initial findings

### 3.1 OpenSet LLM

Repository: https://github.com/opensetlabs/openset-llm

The project currently focuses on CPU inference for PrismML's ternary Bonsai-2-27B, derived from Qwen3.8-27B. It is not a general-purpose engine for arbitrary models. Its published implementation is a patch set on a pinned PrismML llama.cpp fork, with specialized ternary kernels and an OpenAI-compatible server.

The upstream README reports:
- 17–20 tokens/s on selected 8-vCPU / 8-GB Ice Lake CPU-only test machines, with AVX-512 VNNI + VBMI.
- Approximately 5.8–7.7 tokens/s on the measured AVX2-only path, depending on settings and prompt.
- A model file around 5.95 GB, with a repacked resident working set around 7 GiB.
- A 4K default context on 8-GB systems; larger contexts disable speculative decoding automatically in some memory ranges.
- Int8/6-bit/5-bit KV cache options, with quality and speed trade-offs documented by the project.
- Speculative decoding using the model's multi-token prediction head.
- Prefix/agent-loop resume that avoids rereading unchanged prompt prefixes.
- A multi-request mode that shares weight reads, but disables speculative decoding and has memory/latency trade-offs.

Interpretation:
- This is a high-priority experiment for CPU-only hardware and a concrete candidate for a dedicated backend adapter.
- Its reported speedups are vendor-reported, tied to the tested model, CPU classes, prompt set, and settings. They are not a general guarantee.
- The 8-GB configuration leaves very little headroom. Fitting a model is not equivalent to preserving normal desktop responsiveness.
- The Linux/x86-64 focus and WSL2 route on Windows need compatibility and resource-isolation tests.
- The model format, ternary kernels, MTP grafting, and pinned fork create model/backend coupling. It must not become KardecAgent's only inference path.
- The repository declares MIT for its code and Apache-2.0 for the referenced model weights and MTP sidecar. Model and benchmark-data licenses must still be tracked independently.

Useful sources:
- https://github.com/opensetlabs/openset-llm
- https://github.com/opensetlabs/openset-llm/blob/main/bench/README.md
- https://github.com/opensetlabs/openset-llm/blob/main/NOTICE

### 3.2 llama.cpp and ggml

Repository: https://github.com/ggml-org/llama.cpp

The strongest general-purpose baseline for local-first testing. It supports CPU and multiple accelerator backends, GGUF quantization, hybrid CPU/GPU execution, quantized KV caches, memory-mapped loading, and MoE-related controls. Its OpenAI-compatible server makes it suitable for process isolation behind an adapter.

Particularly relevant capabilities:
- CPU/GPU layer offload and tensor placement.
- Multiple quantization formats and quantized K/V cache.
- mmap/lazy loading options; mmap can reduce eager loading but does not make the working set free.
- CPU-resident MoE weights with a bounded GPU expert cache in supported configurations.
- Speculative decoding implementations, including draft models, n-gram methods, and EAGLE-family approaches.
- Multiple platform backends; actual performance and feature parity differ by backend.

Assessment: first general-purpose baseline to benchmark. It provides a wide compatibility envelope and many memory-placement controls. Its breadth also means every model/quantization/backend combination needs a compatibility test.

Sources:
- https://github.com/ggml-org/llama.cpp
- https://github.com/ggml-org/llama.cpp/blob/master/docs/moe-cache.md
- https://github.com/ggml-org/llama.cpp/blob/master/docs/speculative.md
- https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md

### 3.3 ik_llama.cpp

Repository: https://github.com/ikawrakow/ik_llama.cpp

A technically valuable fork with additional quantization families, CPU kernels, ternary/trellis formats, MTP/speculative options, and MoE-related optimizations. It has diverged significantly from upstream and explicitly documents backend and hybrid-placement caveats.

Assessment: use as a research comparison and specialized candidate, not as the default foundation. In particular, quantization formats and repacking options may have CPU/GPU implementation asymmetries. A configuration that improves CPU decode can make GPU offload or prompt processing worse.

Sources:
- https://github.com/ikawrakow/ik_llama.cpp
- https://github.com/ikawrakow/ik_llama.cpp#quantization

### 3.4 ExLlamaV3 (rather than treating V2 as the current endpoint)

Repository: https://github.com/turboderp-org/exllamav3

The current repository describes EXL3 quantization based on QTIP, 2–8-bit cache quantization, tensor/expert parallelism, CPU offload for large MoE models, continuous/dynamic batching, speculative decoding, and an OpenAI-compatible serving integration through TabbyAPI. Its primary path requires a modern CUDA/PyTorch stack (the README specifies CUDA 12.4 or later). The current implementation also documents experimental CPU expert offload, pinned host-memory arenas, CPU worker threads, and bandwidth-aware expert streaming; these controls are promising but must be validated against the target GPU, PCIe topology, RAM, and model format.

Assessment: high priority when the machine has a compatible NVIDIA GPU and sufficient VRAM to benefit, especially for MoE offload research. It is not a universal CPU-only fallback. Keep ExLlamaV2 as historical/reference material; evaluate V3 for new experiments. Its EXL3 conversion path also needs temporary disk space for a full model copy, which must be included in operational planning.

Sources:
- https://github.com/turboderp-org/exllamav3
- https://github.com/turboderp-org/exllamav3/blob/master/LICENSE

### 3.5 MLC LLM

Repository: https://github.com/mlc-ai/mlc-llm

A compiler-oriented deployment engine. It compiles model execution for different targets and exposes a unified engine/API across supported GPU and device backends, including CUDA, Vulkan, ROCm, Metal, WebGPU, and other platform-specific paths.

Assessment: useful for portability and accelerator-specific compilation, particularly where Vulkan/Metal or non-NVIDIA GPUs matter. It adds compilation, model conversion, and target-specific operational complexity; it should be benchmarked as a separate backend, not assumed to be a drop-in replacement for GGUF runtimes.

Sources:
- https://github.com/mlc-ai/mlc-llm
- https://llm.mlc.ai/docs/get_started/introduction.html

### 3.6 vLLM and SGLang

Repositories:
- https://github.com/vllm-project/vllm
- https://github.com/sgl-project/sglang

Both are important references for memory-aware serving and agentic workloads. vLLM's PagedAttention, continuous batching, chunked prefill, prefix caching, quantization, and speculative decoding are relevant concepts. SGLang's RadixAttention/prefix reuse, scheduling, structured outputs, MoE support, and speculative execution are also relevant.

Assessment: study their algorithms and metrics. Do not assume their full serving stacks are optimal on a single desktop with constrained VRAM/RAM; their strongest advantages often target GPU serving and concurrent requests.

Sources:
- https://docs.vllm.ai/en/latest/
- https://github.com/vllm-project/vllm
- https://github.com/sgl-project/sglang

### 3.7 mistral.rs and additional MoE research

mistral.rs is worth retaining in the candidate set for its Rust implementation, CPU/CUDA/Metal support, quantization options, paged attention/prefix caching, multiple model load/unload, and server interface:
- https://github.com/EricLBuehler/mistral.rs
- https://docs.mistralrs.dev/reference/hardware-support/
- https://docs.mistralrs.dev/reference/quantization-types/

Additional MoE experiments worth tracking:
- https://github.com/Jakevin/moe-offload — experimental SSD + bounded LRU expert offload, including Apple Silicon and llama.cpp-oriented work.
- https://github.com/C5Hackr/llama-quik — experimental routing profiler and GPU expert-cache/promotion work.
- https://github.com/ggml-org/llama.cpp/discussions/28248 — expert-cache design discussion and measurements.
- https://github.com/deepseek-ai/DeepSeek-MoE — reference MoE model architecture.
- https://github.com/deepseek-ai/DeepInfer — large-scale MoE inference reference; likely too infrastructure-heavy for a normal desktop, but valuable for scheduling and expert-parallel concepts.

Experimental forks must be checked for active maintenance, license, supported models, reproducible benchmarks, and patch distance from upstream before any adoption.

## 4. Techniques and realistic trade-offs

### Quantization

Evaluate more than nominal bits per weight:
- GGUF K-quants and IQ/Trellis-style formats.
- EXL2/EXL3 mixed precision on compatible GPU runtimes.
- Ternary/PTQ1-style specialized weights where a model/runtime pair is explicitly supported.
- Per-layer or per-tensor precision allocation, preserving sensitive embeddings/output heads at higher precision.
- Calibration-aware quantization and task-level quality checks.

Trade-off: lower bits reduce weight storage and memory bandwidth, but may reduce code correctness, tool-call reliability, planning quality, or long-context consistency. Perplexity alone is insufficient for coding agents.

### RAM and model loading

Investigate:
- mmap and lazy/on-demand tensor loading.
- bounded page cache and explicit resident-memory budgets.
- model unloading and idle eviction.
- memory-mapped weights versus eager resident loading.
- KV-cache quantization and limits on context/concurrency.
- safe temporary storage and startup peak memory.
- process isolation, CPU affinity, low-priority scheduling, and platform resource controls.

Important: mmap is not a magic RAM reduction. Accessed pages still occupy memory and may be reclaimed; heavy page faults or swap can make token latency unstable. mlock can improve residency but consumes memory that desktop applications need.

### CPU/GPU placement

Use a budget-aware hybrid strategy:
- Place latency-sensitive dense/shared layers on GPU when VRAM headroom exists.
- Keep selected weights or MoE experts in RAM when VRAM is insufficient.
- Cache hot experts in VRAM with a hard cap and safe eviction.
- Account for PCIe transfer cost, pinned memory, GPU compute buffers, KV cache, and model weights before allocating.
- Avoid saturating CPU threads or GPU compute when the user is actively using the machine.

The best split is hardware- and model-dependent. A faster GPU is not automatically faster if every token causes expensive transfers.

### Mixture of Experts

MoE is promising because only a subset of experts is activated per token. However, the complete expert pool still has to reside in RAM/VRAM/storage or be fetched on demand. Expert caching/prefetching can reduce repeated transfers, but a cache miss can dominate decode latency. SSD offload is a last-resort capacity technique, not a performance guarantee.

### Speculative decoding and MTP

Measure end-to-end latency, not only draft acceptance. Draft models, MTP heads, n-gram lookup, EAGLE, and other approaches have different compute and memory overheads. They help when draft tokens are accepted often enough and verification is efficient; they can lose on unpredictable prompts, low acceptance, or memory-constrained systems.

### Context and agent-loop optimization

Prioritize:
- stable system/tool prefixes and prefix/KV reuse;
- incremental prompt updates rather than resending/reprocessing all prior content;
- summarizing completed steps and retaining only active evidence;
- retrieval of project files instead of dumping entire repositories into context;
- context budgets per task and per subagent;
- prompt caching and checkpointing with clear invalidation rules.

For KardecAgent this may yield more practical benefit than increasing the model size alone, because coding tasks repeatedly revisit a stable system prompt, tool schema, project profile, and task plan.

## 5. Proposed future architecture

Keep inference outside the Core process. KardecAgent should own orchestration and policy; external engines should own tensor execution.

### Layer A — Inference Gateway

A stable internal interface with:
- list_models / inspect_model;
- capabilities and context metadata;
- chat completion and streaming;
- cancellation;
- health/readiness;
- metrics and structured errors;
- optional embeddings and structured output capabilities.

Prefer an OpenAI-compatible HTTP adapter where sufficient, with native adapters only for features that cannot be represented through the common interface.

### Layer B — Backend adapters

Independent adapters/process supervisors for:
- OpenSet LLM;
- upstream llama.cpp;
- optional ik_llama.cpp;
- ExLlamaV3 + TabbyAPI;
- MLC LLM;
- mistral.rs;
- future engines after evaluation.

Each adapter declares tested OS, CPU ISA, accelerator, model formats, quantizations, context limits, tool/JSON support, streaming, cancellation, and resource controls. Unknown capability values remain unknown rather than inferred.

### Layer C — Model and capability registry

A local inventory containing model identity/version/hash, license, source, architecture, parameter count, active parameters if MoE, quantization, context, tested backend, measured quality, tool-call reliability, and measured resource envelope.

Routing must use declared/tested capabilities and benchmark evidence, not model-name heuristics.

### Layer D — Resource Budget Manager

Observe:
- system available RAM and commit/swap pressure;
- process RSS/working set;
- VRAM free/used and accelerator utilization;
- CPU utilization, temperature/throttling where available;
- model load peak and KV-cache growth;
- disk throughput/page faults where measurable.

Define configurable resource classes such as desktop-friendly, balanced, and maximum-throughput. Default to desktop-friendly. Use hysteresis to avoid oscillation. Reduce concurrency/context, pause low-priority work, or unload an idle model when limits are crossed. Never report unmeasured energy or memory estimates as actual measurements.

### Layer E — Task-aware Model Router

Select a model/backend using:
- task class (planning, coding, debugging, tests, review, documentation);
- declared capability and context window;
- task complexity and required reliability;
- current RAM/VRAM budget;
- expected latency and model warm/cold state;
- measured benchmark results.

A backend change that preserves model identity can be policy-controlled. A model identity change must continue to use KardecAgent's explicit model-switch approval gate. No routing decision grants new tools or expands approved scope.

### Layer F — Observability and safety

Expose backend, model, quantization, context use, prompt/decode tokens per second, time-to-first-token, request latency, RAM/VRAM, cache hit/miss, draft acceptance, fallback reason, and measured energy only when available. Redact prompts, secrets, and private source content from telemetry by default.

Use a separate process per engine, loopback-only binding by default, explicit shutdown, health checks, bounded logs, and no automatic shell command or model download without approval.

## 6. Incremental validation roadmap

### R0 — Research and hardware baseline (current)

- Finish source/architecture/license review.
- Record current PC OS, CPU model/ISA, physical RAM, GPU and VRAM, storage type/free space.
- Define desktop responsiveness and quality acceptance criteria.
- No code changes or model downloads.

Exit: approved test matrix and documented candidate shortlist.

### R1 — Isolated engine bake-off

Run engines manually, outside KardecAgent, using identical prompts, model revisions, context, sampling, and hardware. Begin with a small model and one OpenSet-supported model where hardware permits.

Compare:
- cold start and model load peak;
- RAM/VRAM idle and peak;
- prompt processing and decode tokens/s;
- time-to-first-token and end-to-end response latency;
- CPU/GPU utilization and desktop responsiveness;
- tool-call/JSON correctness;
- coding, debugging, planning, and long-context task quality.

Exit: reproducible baseline with raw logs and pinned versions.

### R2 — Model/quantization evaluation

Compare multiple quantizations of the same model and calibration settings. Include task-level evaluations and regression thresholds. Test context lengths and KV-cache formats separately.

Exit: shortlist of model/quantization profiles with quality-resource trade-offs.

### R3 — Resource-management experiments

Test CPU thread caps, process priority, memory limits, GPU headroom, model unload/idle eviction, mmap behavior, and MoE expert cache. Simulate low-memory pressure and verify graceful degradation.

Exit: safe resource profiles that preserve desktop responsiveness.

### R4 — Inference Gateway prototype (separate experimental branch)

Only after R1–R3 show measurable benefit, implement the smallest gateway and one or two adapters. Keep engines as external processes. Do not modify the agent's planning/execution safety rules.

Exit: contract tests, health/cancel/restart tests, adapter conformance, and no regression in Core stability.

### R5 — Task-aware routing and telemetry

Add model/backend selection from measured capabilities and resource budgets, with existing user approval for model changes. Display only real measured metrics.

Exit: deterministic routing tests and safe fallback tests.

### R6 — MoE, speculative decoding, and advanced optimizations

Evaluate hot-expert caches, prefetching, MTP/draft models, EAGLE-like methods, prefix cache, and advanced quantization one at a time. Keep only optimizations with repeatable net gains.

Exit: reproducible end-to-end benefit without unacceptable quality regression.

### R7 — Production hardening

Package engines independently, pin versions and hashes, verify licenses, provide explicit install/update/uninstall flows, secure local endpoints, recover from crashes, and maintain a known-good fallback engine.

Exit: opt-in release with rollback and compatibility matrix.

## 7. Benchmark protocol

All comparisons must use the same hardware and controlled conditions. Record:
- CPU model, ISA, core/thread count, RAM capacity/speed, GPU model/VRAM, driver/runtime, OS, storage;
- engine commit/release, compiler/build flags, model revision/hash, quantization, context, KV format, batch/concurrency, prompt/output lengths;
- cold and warm runs, at least 5 repeated runs where practical, median and p95;
- prompt processing tok/s, decode tok/s, time-to-first-token, total latency;
- peak/steady RAM and VRAM, swap/page faults, CPU/GPU utilization;
- task pass rate, tool-call schema validity, patch correctness, tests passed, regressions;
- foreground responsiveness during sustained inference.

Benchmark task sets should include: factual extraction, long-context retrieval, multi-step planning, repository understanding, code edit, bug diagnosis, test repair, structured tool calls, and multi-turn agent loops. Use deterministic prompts and pinned evaluation scripts. Report failed runs and OOM events, not only best results.

Primary success metric: the best task-quality/latency profile that keeps the computer responsive under a defined RAM/VRAM/CPU budget—not maximum tokens/s in isolation.

## 8. Main risks and mitigations

| Risk | Mitigation |
|---|---|
| Quantization damages coding/tool reliability | Task-level evaluation, per-layer precision, regression gates |
| Model fits but starves Windows/desktop RAM | Dynamic budget, hard headroom, low-priority execution, pause/unload |
| CPU/GPU transfers erase acceleration | Measure placement; cache experts; compare full CPU and hybrid |
| MoE experts cause random latency spikes | Routing traces, bounded expert cache, prefetch only when evidence supports it |
| Speculation increases memory or worsens latency | Enable only after per-task acceptance/latency measurement |
| Runtime/API differences break tool calls | Adapter conformance tests and structured-output tests |
| Backend updates break stability | Pin versions/hashes, isolate processes, maintain fallback |
| License/model terms are overlooked | Track code, model weights, adapters, datasets, and redistribution terms separately |
| Routing changes model silently | Preserve explicit model-switch approval and event audit |
| Benchmarks are not comparable | Same hardware, prompt tokens, settings, repetitions, and raw logs |

## 9. Initial priority

1. OpenSet LLM — CPU-first proof of concept for specialized ternary inference.
2. Upstream llama.cpp — general-purpose baseline, CPU/GPU hybrid, KV cache, and MoE cache.
3. ik_llama.cpp — quantization/kernel comparison, with careful hybrid-placement validation.
4. ExLlamaV3 — NVIDIA GPU/VRAM-constrained comparison.
5. MLC LLM — portability and compiler/backend comparison.
6. mistral.rs — alternative runtime and Rust integration candidate.
7. vLLM/SGLang — serving, cache, scheduling, and agentic workload research; defer full deployment until a suitable GPU/resource profile exists.
8. Experimental MoE expert-cache projects — research-only until repeatability, maintenance, and upstream compatibility are established.

## 10. Decisions still open

- The user's actual PC hardware and OS baseline.
- Which models are genuinely stronger on the target programming/planning tasks after quantization.
- Whether Windows-native, WSL2, or another isolated runtime is the most stable OpenSet path.
- Whether one general backend plus specialized backends is preferable to multiple always-installed engines.
- The RAM/VRAM reserve and responsiveness thresholds for each resource profile.
- Which local benchmarks and quality thresholds should gate production adoption.

## 11. Relationship to the existing KardecAgent roadmap

This initiative is a strategic extension of M6 — Advanced Autonomy and the existing Multi-Model Intelligence work. It should not interrupt M2 planning/verification or M3 shared-context/orchestration reliability. The recommended order is:

1. Finish current plan-step evidence and independent verification work.
2. Stabilize shared task context, handoffs, and safe parallel execution.
3. Continue persistent project memory and real task telemetry.
4. Run this inference research as a parallel, read-only planning track.
5. Implement inference adapters only after isolated benchmarks demonstrate a concrete benefit.

The core remains responsible for task policy, approvals, tools, and evidence. Inference engines remain replaceable execution providers.
