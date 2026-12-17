# Cognitive Core — architecture map and M0 contracts

## Current implementation map (baseline)

| Responsibility | Existing component | M0 decision |
|---|---|---|
| Conversation entry / runtime integration | Studio protocol and application adapters | Remains an adapter; not a second task authority |
| Main task execution | `agent.loop.AgentLoop` / `AgentExecutor` | Retained behind a thin Core facade in M1 |
| Plan decomposition and scoped execution | `agent.orchestrator.Orchestrator` | Reused as a planning/delegation adapter |
| Operational task state and legal transitions | `agent.state.TaskState` | Remains the runtime state authority during migration |
| Durable append-only events and recovery | `agent.persistence.TaskJournal`, `TaskStore` | Reused; M2 adds aggregate snapshot/migration guarantees |
| Subtask tree and dependencies | `tasks.Subtask`, `TaskBoard`, `SubtaskManager` | Reused; no duplicate subtask model |
| Specialist scope boundary | `agent.specialist_handoff.SpecialistHandoff` | Adapted to KIP dispatch/report |
| Completion evidence | `agent.verification`, independent review | Reused by Completion Verifier |
| Model capability / routing | `llm.model_capabilities`, `agent.model_intelligence`, task routing | Reused by Model Registry/Resource Manager |
| Project and semantic memory | `agent.project_memory`, `agent.memory_catalog` | Reused; operational state never moves into vector memory |

## Authority boundaries

- Cognitive Core will be the only authority that advances goal, plan, task status,
  delegation and completion decisions.
- Conversation Gateway will translate user/UI requests and Core events; it will not
  decide task lifecycle or hold a competing task state.
- Existing AgentLoop and Orchestrator remain implementation adapters until each
  responsibility is migrated behind the Core facade and parity tests pass.
- TaskJournal/TaskStore remain operational persistence. Project/vector memory is
  retrieval-only and cannot override task state.
- Specialists receive bounded scope and return reports/evidence. They never mutate
  the global aggregate directly.
- Completion is accepted only after deterministic evidence and validation checks;
  a model-generated "done" message is not sufficient.

## M0 versioned contract surface

Implemented in `kardecagent.agent.cognitive.contracts`:

- `GoalRequest`: normalized user goal, project root, constraints and request identity.
- `TaskAggregate`: versioned task envelope and active cursor; references existing
  task/subtask execution rather than replacing TaskState/TaskBoard.
- `ResourceBudget`: explicit limits for iterations, subtasks, depth, parallelism,
  runtime, context and memory.
- `DecisionRecord`: typed decision action, rationale, task identity and evidence.
- `EvidenceRef`: provenance-aware evidence reference, optional SHA-256.
- `KIPEnvelope`: versioned dispatch, report, request_resource and request_approval
  messages with strict message-specific validation.
- `ModelProfile` / `ModelRegistrySnapshot`: exact provider/model identity,
  digest, quantization, context and observed capabilities; unknown metadata stays null.
- `SpecialistProfile` / `SpecialistRegistrySnapshot`: role, capabilities,
  KIP schema versions, declared resource requirements, concurrency and approval policy.
- `ResourceRequirements`: optional RAM/VRAM/CPU declarations without fabricated
  defaults or inferred measurements.

All contracts are stdlib-only immutable DTOs. Unknown fields and unsupported schema
versions are rejected at deserialization boundaries. Missing measurements remain
absent; these contracts do not invent resource metrics or grant permissions.

## Migration strategy

1. M0: introduce and test DTOs without changing the current execution path.
2. M1: add a CognitiveCore facade that coordinates existing loop/orchestrator
   through adapters; keep one TaskState and one journal.
3. M2: persist versioned aggregate snapshots alongside the existing journal, with
   atomic writes, migrations and idempotent event replay.
4. M3: translate current specialist handoffs into KIP and validate reports before
   the Core accepts results.
5. M4+: progressively connect measured resource lifecycle, shared memory and
   specialist runtimes.

No new executor, task database, specialist process or automatic model switching is
introduced in M0.
