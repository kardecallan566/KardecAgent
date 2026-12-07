# Cognitive model and specialist registries

The project-scoped registry is stored at `.kardecagent/cognitive-registry.json`.

## Scope

- Model profiles are declarative provider/model identities with evidence source, context length and reported capabilities.
- Specialist profiles declare role, capabilities, KIP schema versions, model profile reference, resource requirements and approval requirement.
- A specialist may reference only a model profile present in the same snapshot.
- Unknown resource/capability metadata remains unknown; it is never coerced to zero or inferred from a model name.

## Persistence guarantees

- Strict versioned schema; unknown top-level fields are rejected.
- Uses the existing `ModelProfile`, `SpecialistProfile`, and snapshot contracts.
- Atomic same-directory replacement, file fsync and best-effort directory fsync.
- Rejects symlink registry paths and prevents writes outside the project root.
- Missing registry loads as empty; malformed registry fails closed and is never silently overwritten.

## Runtime boundary

This slice supplies durable project-scoped metadata only. It does not load a model, activate a specialist, grant app/tool permissions, or dispatch work. The next integration connects validated snapshots to Studio's registry editor and the existing admission/dispatcher path, retaining user approval and the single AgentLoop executor.


## Studio protocol integration (M5.4.1)

The active Studio Core process exposes two versioned JSONL commands:

- `cognitive.registry.get`: loads the validated snapshot for the already-bound workspace.
- `cognitive.registry.save`: validates the complete submitted snapshot, writes it atomically through `CognitiveRegistryStore`, then reads it back before acknowledging.

Both commands require `project_root` to resolve to the runtime's existing workspace. A mismatched root, invalid schema, malformed registry or unsafe path is rejected. Responses use `cognitive.registry.snapshot`; failures use `cognitive.registry.error`.

## AgentLoop dispatch integration

`AgentLoop` now reads `.kardecagent/cognitive-registry.json` through `CognitiveRegistryStore` during cognitive strategy preparation (failing closed on malformed files without fabricating profiles). When the persistent cognitive brain selects `DELEGATE`, `AgentLoop` routes the handoff through `SpecialistDispatcher` using M4 hardware admission, exclusive lease acquisition, explicit `specialist_dispatch` user approval when required, Ollama lifecycle load/unload, and `AgentLoop.execute_specialist_handoff`. Any rejection, missing profile, or insufficient resource headroom records `cognitive_specialist_fallback` and falls back to decomposition on the authorized model.
