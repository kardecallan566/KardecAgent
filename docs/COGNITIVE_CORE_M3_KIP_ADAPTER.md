# Cognitive Core M3 — bounded KIP adapter

## Purpose

This slice connects the existing `SpecialistHandoff` and
`SpecialistOutcome` contracts to the versioned KIP v1 envelope. It creates a
stable protocol boundary for a future specialist dispatcher without starting
models or changing the current AgentLoop execution path.

## Implemented

- Convert a validated specialist handoff into a KIP `dispatch` envelope.
- Convert terminal specialist outcomes into KIP `report` envelopes.
- Validate report correlation, subtask identity, exact payload fields and
  evidence before accepting a report.
- Represent resource and approval needs as KIP requests only.

## Authority and safety

- The parent plan and declared path scope remain authoritative.
- KIP dispatch does not grant tools, filesystem access, model changes or
  additional permissions.
- Resource and approval messages are requests; they do not reserve resources
  or approve actions.
- Only terminal `completed`, `failed` and `blocked` outcomes can be
  reported. A completed report requires evidence.
- Reports from another handoff or subtask are rejected.
- Unexpected privilege-bearing fields are rejected at the adapter boundary.
- This adapter does not load specialists, invoke providers, or create a second
  executor. The existing AgentLoop remains the sole execution path.

## Acceptance criteria

- [x] Dispatch contains only the approved subtask identity, role, objective,
  paths and parent-plan step numbers.
- [x] KIP reports round-trip with evidence and stable correlation.
- [x] Wrong correlation or subtask identity is rejected.
- [x] Non-terminal reports and completed reports without evidence are rejected.
- [x] Resource and approval requests cannot be interpreted as grants.
- [ ] Integrate dispatch with the M4 shared resource budget and the existing
  specialist execution adapter in a later M3/M4 slice.
