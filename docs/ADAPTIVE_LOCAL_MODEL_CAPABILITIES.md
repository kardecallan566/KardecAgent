# Adaptive Local Model Capability Architecture

## Objective

Make the KardecAgent Core model-agnostic across compact and large local models, including Qwen, Qwen Coder, LFM, DeepSeek and future families. The Core owns task state, policy, evidence, tool execution, validation, retries and approvals; a model is a replaceable inference component.

## Non-negotiable constraints

- Inference remains local. No hosted model fallback or external reasoning agents.
- A model switch remains approval-gated. Capability scores never grant consent.
- Unknown capability is represented as unknown, never guessed from a model tag.
- Runtime telemetry is measured or explicitly marked estimated/unavailable.
- Canonical instructions, approved plans, tool evidence and the latest user request are not silently discarded.
- Tool execution, filesystem safety and final verification remain deterministic Core responsibilities.

## Capability profile contract

ModelCapabilityProfile normalizes facts from the local runtime's model metadata:

- model identity as configured;
- family, parameter count and quantization when reported;
- context window when reported;
- advertised capabilities such as tools, vision and embeddings;
- evidence provenance for each populated field;
- tri-state support (true, false, unknown) where absence of metadata is not proof of lack of support.

The initial Ollama adapter uses /api/show. Its capability list is treated as provider-reported metadata, not proof of task-level reliability. For example, tools=true means the runtime advertises tool support; it does not guarantee valid arguments, single-call behavior, correct tool selection or successful multi-step execution. Structured-output reliability therefore remains unknown until behavioral probes are introduced.

get_model_capabilities() remains as a compatibility adapter while new consumers should use get_model_capability_profile().

## Evolution sequence

1. Metadata foundation (current slice): normalize runtime facts with provenance and preserve unknown values.
2. Behavioral probes: run bounded, local, non-mutating probes for tool-call schema validity, JSON adherence, instruction following, context overflow and reasoning/task reliability. Cache by model digest/runtime version and expire when the installed model changes.
3. Task capability matrix: score models separately for conversation, extraction, planning, coding, debugging, tool use, long-context retrieval and review. Keep sample size, confidence and last-tested timestamp visible.
4. Adaptive context compiler: construct a compact role/task-specific context package, measure input/output headroom, preserve canonical evidence, and adapt compression to model budget without relying on byte count as an exact tokenizer.
5. Adaptive task decomposition: use deterministic Core steps and explicit intermediate artifacts; reduce step complexity for smaller models without weakening acceptance criteria.
6. Outcome-aware routing: choose among installed local models using measured task success, resource/latency constraints and user preferences. Propose model changes for explicit approval.
7. Continuous regression benchmarks: compare models on a fixed suite of real repository tasks, including malformed output, tool loops, context exhaustion, patch correctness and verification quality.

## Behavioral score policy

Do not collapse all model quality into parameter count or one leaderboard score. Maintain per-capability observations with:

- successes / attempts;
- schema-validity and tool-call success;
- task completion and independent verification outcomes;
- context overflow and empty/truncated response rates;
- latency and resource usage, with measurement source;
- runtime/model identity and quantization;
- confidence/sample size.

A capability should not be considered reliable from one successful probe. Routing should prefer known evidence, fall back conservatively when evidence is sparse, and never infer that a larger model is always better.

## Current implementation status

The first slice adds an immutable, evidence-backed Ollama capability profile and tests for reported metadata, unknown values, refresh and offline behavior. This does not yet implement behavioral benchmarking, adaptive routing, model switching changes or live validation against installed Qwen/LFM/DeepSeek models.