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
