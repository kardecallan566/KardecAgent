# Safe Behavioral Benchmark Engine

## Purpose

The Behavioral Benchmark Engine measures observed model behavior rather than trusting model names, parameter counts, or provider-declared capabilities. It complements the existing coding and agentic benchmark suites.

## Non-mutating probes

The initial suite covers:

- Structured JSON: exact object shape and value adherence.
- Instruction following: exact output token compliance.
- Tool protocol: validity of a hypothetical read-only action envelope.
- Planning decomposition: exactly three numbered steps.
- Context handling: retrieval of a sentinel from a bounded context payload.

These probes call ordinary chat completion only. They do not invoke tools, execute generated code, access project files, or mutate a workspace. Passing the tool-envelope probe proves formatting only; it does not establish that the model can safely or reliably execute tool calls.

The existing agentic coding benchmark remains separate and runs in a temporary fixture with an explicit file allowlist and a fixed pytest command.

## Evidence and cache

Each result records model, probe, task type, pass/fail, latency, generated token count, throughput, response, and error. Reports aggregate a simple probe success rate while preserving individual evidence; this rate must not replace per-task evaluation profiles.

The optional process-local TTL cache key includes model identity, the exact digest discovered from the Ollama model manifest (or an explicitly supplied digest), runtime version, probe version, and probe definitions. Unknown digests remain unknown. A model tag alone is not treated as an immutable model identity. Changing the digest, runtime version, or probe definitions invalidates cached results.

The current cache is in-memory and is not persistent across application restarts. Durable storage across application restarts remains follow-up integration work.

## Safety and limitations

Probe prompts are read-only and validators are deterministic. No generated action is executed. A passing probe is evidence for that specific probe only, not a general guarantee of capability or safety. The default suite is a baseline and must be expanded/calibrated against real local models and representative KardecAgent tasks.
