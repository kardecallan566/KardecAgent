# ECC-inspired engineering roadmap for KardecAgent

Status: proposal and architecture guidance. This document is an adaptation plan,
not a commitment to copy ECC's implementation or runtime assumptions.

Reference project: https://github.com/affaan-m/ECC

## Product boundary

KardecAgent remains a local-first IDE agent with a provider-neutral Cognitive
Core, one authoritative execution path, explicit user approval boundaries, and
specialists loaded on demand. ECC is used as an engineering-pattern reference;
it is not a runtime dependency and must not become a second orchestrator.

## Patterns worth adapting

| ECC pattern | KardecAgent adaptation | Roadmap alignment |
|---|---|---|
| Continuous learning / atomic instincts | Extract small, evidence-backed project practices from completed runs; score confidence and retain provenance | M5 Shared Memory, M7 adaptive autonomy |
| Lifecycle hooks and event observation | Typed internal events around tool start/end, checkpoint, failure, approval, and completion; observers must not block execution | M2 persistence, M7 |
| Skills as reusable workflows | Native, versioned Kardec Skills with activation conditions, required inputs, allowed tools, and acceptance tests | M3 specialists, M6 multimodal |
| TDD and verification loop | Every planned behavior maps to RED/GREEN evidence and independent completion verification | All milestones, especially M1/M2 |
| Context and model selection guidance | Budget-aware context assembly and specialist/model selection using observed capability and measured resource usage | M4 resource manager |
| Security rules and hook gates | Pre/post tool policy checks, path/command scope, prompt-injection boundaries, secret redaction, audit trail | M3 KIP, M7 |
| Multi-agent workflows | KIP dispatch/report with bounded scope, explicit artifact handoff, cancellation, and result verification | M3 specialist dispatcher |

## Adaptation principles

1. **Observe facts, not private chain-of-thought.** Store tool events, decisions,
   outcomes, user corrections, test evidence, and concise task summaries. Never
   persist hidden reasoning traces.
2. **Learning is proposed, not silently promoted.** A candidate instinct needs
   provenance, confidence, scope, and a review/disable path before becoming a
   default skill or policy.
3. **Project scope before global scope.** A pattern learned in one repository
   stays project-scoped until evidence supports safe promotion.
4. **No observer can mutate execution state.** Observers consume events and
   produce recommendations; the Cognitive Core decides whether to act.
5. **No new executor.** Skills and specialists call the existing AgentLoop
   through approved adapters; KIP carries bounded requests and evidence.
6. **Verification is independent.** A specialist's "done" report is not proof;
   the existing CompletionVerifier and actual test/tool evidence decide.
7. **Offline-first.** Learning, memory, and skill retrieval must work with local
   models and local storage. Remote providers are optional.
8. **Resource-aware.** Observer analysis is deferred or skipped when the shared
   M4 resource budget is constrained.

## Proposed delivery slices

### E0 — Research and compatibility audit
- [x] Review ECC's current README, hooks architecture, continuous-learning v2
      spec, TDD workflow, verification loop, performance guidance, and security
      rules.
- [x] Map patterns to M0-M7 without importing ECC as a dependency.
- [ ] Audit KardecAgent's current native skills, tool lifecycle events, and
      memory stores before selecting integration points.

### E1 — Native skill contract (M3/M6)
- Define a versioned SkillProfile: ID, version, description, activation hints,
  input schema, allowed tools, required approvals, output schema, and tests.
- Add deterministic skill matching first; small-model semantic ranking is
  optional and must return explainable candidates.
- Keep skill instructions as untrusted data: validate paths, commands, and
  embedded instructions against policy before execution.
- Acceptance: skill discovery never grants permissions; unsupported schema or
  missing approval blocks dispatch.

### E2 — Event observation and checkpoint lifecycle (M2/M7)
- Publish typed events from existing AgentLoop/TaskJournal boundaries.
- Add non-blocking observers for checkpoint requests, failure classification,
  user corrections, and verification outcomes.
- Observer failures must be isolated and visible; they cannot fail or duplicate
  the underlying tool operation.
- Acceptance: observer replay is idempotent and produces no extra tool calls.

### E3 — Instinct memory (M5)
- Store atomic candidate practices with: scope, category, statement, evidence
  references, confidence, positive/negative observations, created/last-seen,
  decay state, and approval state.
- Deduplicate and cluster candidates; promote only repeated, verified patterns
  into versioned skills.
- Support inspect, edit, disable, export, and delete operations.
- Acceptance: no automatic global promotion from a single task; contradictory
  evidence reduces confidence; sensitive data is excluded.

### E4 — Verification engine (M1/M2/M7)
- Convert task acceptance criteria into executable verification plans.
- Run cheap checks after small changes and full gates at milestone boundaries.
- Keep target-environment acceptance separate from local CI evidence.
- Acceptance: completion requires evidence; a successful build alone cannot
  mark a task complete when other required gates remain.

### E5 — Resource-aware specialist workflows (M3/M4)
- Use KIP for dispatch/report and explicit resource/approval requests.
- Load specialist model only after the Resource Manager grants a budget.
- Bound concurrency, tool scope, file paths, context, retries, and runtime.
- Acceptance: specialist cannot widen its own permissions; reports carry
  verifiable artifacts; fallback/decomposition remains available if model
  switching is declined.

### E6 — Intelligence Center (M7)
- Expose learned instincts, skills, model capability, resource telemetry,
  specialist activity, and verification health in one explainable view.
- Show why a skill/model/specialist was selected and allow user overrides.
- Acceptance: every adaptive behavior is inspectable, reversible, and bounded.

## Non-goals

- Do not import ECC's Claude-specific hooks, slash commands, plugin manifests,
  or model names as KardecAgent runtime dependencies.
- Do not run multiple independent agent loops for one user task.
- Do not store hidden chain-of-thought or raw secrets in memory.
- Do not let learned content override system policy, user approval, or project
  permissions.
- Do not auto-install remote skills or execute downloaded scripts.

## Research references

- ECC repository: https://github.com/affaan-m/ECC
- ECC continuous-learning v2 spec:
  https://github.com/affaan-m/ECC/blob/main/docs/continuous-learning-v2-spec.md
- ECC hooks guide: https://github.com/affaan-m/ECC/blob/main/hooks/README.md
- ECC TDD workflow:
  https://github.com/affaan-m/ECC/blob/main/skills/tdd-workflow/SKILL.md
- ECC verification loop:
  https://github.com/affaan-m/ECC/blob/main/skills/verification-loop/SKILL.md
- ECC common performance guidance:
  https://github.com/affaan-m/ECC/blob/main/rules/common/performance.md
- ECC common security guidance:
  https://github.com/affaan-m/ECC/blob/main/rules/common/security.md
