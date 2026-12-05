# Cognitive Core M2 — journal-aligned aggregate snapshots (slice 1)

## Objective

Introduce durable Cognitive Core state without replacing or competing with the
existing operational persistence implementation.

## Authority model

- `TaskStore` remains the owner of approved plans, operational `TaskState`,
  `TaskBoard`, and atomic task snapshots.
- `TaskJournal` remains append-only, hash-chained, and authoritative for the
  execution event sequence and recovery cursor.
- `CognitiveSnapshotStore` stores only a versioned projection
  (`TaskAggregate` plus typed `DecisionRecord` history).
- Cognitive snapshots are accepted only when their journal sequence exactly
  matches the authoritative journal. A snapshot behind the journal is a cache
  miss; a snapshot ahead of the journal is an integrity error.
- The snapshot cannot authorize execution, completion, approval, or status
  transitions. It is never used to reconstruct operational state.

## Implemented in this slice

- Versioned snapshot envelope with schema version 1.
- Stable task identity derived from the existing `task_id(goal, project_root)`.
- Canonical SHA-256 integrity digest.
- Atomic temp-file write, fsync, and replace.
- Monotonic journal sequence enforcement and idempotent same-sequence writes.
- Conflict rejection when different state is presented at the same sequence.
- Strict contract deserialization for aggregate and decision records.
- Project identity and symlink-boundary checks.
- Tests for round-trip, journal alignment, idempotency, regression, tampering,
  and project identity.

## Deliberately not included yet

This slice does not move the runtime to a new store, rewrite TaskJournal, or
claim crash-resume is complete through the Cognitive Core facade. Existing
CLI/AgentLoop resume remains the production recovery path. The next M2 slice
will add a persistence adapter that reads the validated TaskStore/TaskJournal
cursor, writes snapshots at safe checkpoints, and hydrates the Core projection
from journal-backed state. Only after parity tests will Conversation Gateway
resume flow consume that projection.

## Acceptance criteria

- [x] No second executor or operational task database.
- [x] No snapshot can override a newer journal.
- [x] Snapshot corruption fails closed.
- [x] Same-sequence retries are idempotent.
- [x] Existing TaskStore and TaskJournal APIs remain unchanged.
- [ ] CI Python, frontend, Rust/Tauri, and Windows installer gates pass.
- [ ] Integration test proves restart + resume uses the existing journal cursor
      and does not repeat completed plan steps or side effects.
