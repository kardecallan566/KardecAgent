# Tucano Architecture Research — Adaptation Roadmap

**Status:** research and planning only  
**Reference project:** [eduwxyz/tucano](https://github.com/eduwxyz/tucano)  
**Reference reviewed:** 2026-11-28  
**Observed release metadata:** package version 0.2.54; repository license Apache-2.0  
**KardecAgent implementation status:** no code changes or feature integrations are authorized by this document.

## 1. Purpose and non-negotiable constraints

This document studies Tucano as an architectural reference for future KardecAgent capabilities. It does not propose embedding Tucano, replacing the KardecAgent Core/IDE, or importing its subsystems.

The KardecAgent remains an independently designed product. External projects are sources of ideas, algorithms, protocol knowledge and test scenarios. Internal implementation is the default.

### Local inference requirement

**All agent intelligence and inference must run on locally available models.** This applies to planning, routing, delegation decisions, coding, review, memory extraction and summarization.

- No cloud LLM, external AI API, hosted inference gateway, subscription-backed coding harness or remote model fallback may be used for agent intelligence.
- Model discovery and capability metadata must describe locally configured runtimes/models only.
- A model being unavailable must not silently route work to a cloud provider. Any alternative model remains local and follows KardecAgent's explicit model-switch approval policy.
- MCP is considered a tool-integration protocol, not an inference provider. An MCP server may expose a local capability or an explicitly authorized external business tool, but it must never become an undisclosed path to remote model inference.
- When offline operation is required, network-backed MCP tools must be unavailable or explicitly reported as unavailable; local inference must remain functional.
- Tool outputs and remote data are untrusted inputs and cannot change system policy, permissions or approval state.

## 2. Tucano: observed architecture and capabilities

The assessment is based on the public README (English and Portuguese), package metadata, core source modules and user guides. These are documented product capabilities, not claims that every edge case or security property was independently penetration-tested.

### 2.1 Team model, routing and delegation

Tucano models agents with identities, handles, roles, instructions, model settings, tool grants, memory mode and reporting relationships. Channels provide a shared conversation surface. A router selects which agents should answer an unaddressed channel message; a separate handoff classifier interprets agent mentions and decides which mentioned specialists need to act.

Hierarchical delegation is represented as durable work requests. A request can be assigned to another agent, placed in a channel or private conversation, continued, answered, cancelled and returned to the requester. The implementation includes limits on delegations per reply and open delegations per requester. A delegation preserves the original requester identity so downstream work remains associated with the original authority and visibility boundary.

**Ideas worth learning:** explicit delegation records, request/return lifecycle, bounded chains, structured handoff, clear ownership and requester propagation.

**Caution:** natural-language @mentions are convenient UX, but should not be the source of truth for task ownership, permissions or dependency state. KardecAgent should use typed task/delegation records linked to its approved parent plan.

### 2.2 Roles and team structure

Agent profiles combine a role description, instructions, reporting relationship, channels, skills and tool access. A team can be exported/imported as a Markdown-oriented team definition, with validation of reporting relationships and connector references.

**Ideas worth learning:** reusable role profiles, clear responsibilities, hierarchy visualization and declarative team configuration.

**Caution:** importing a team definition must never import active permissions, credentials, approvals or model endpoints as trusted authority. Any imported role/skill is untrusted configuration and requires review.

### 2.3 Memory

Tucano distinguishes shared memories about a person/team from private work notes belonging to an individual agent. It also maintains conversation summaries and thread summaries, supports searching older memories outside the active prompt, and has explicit memory modes and review/forget flows. Memory extraction is evidence-oriented: a memory should be supported by what the person said or confirmed rather than an agent's unsupported assumption.

**Ideas worth learning:** memory scopes, private-vs-shared visibility, prompt budgets, retrieval of older items, evidence provenance, update/replace/forget semantics and summarization of long conversations.

**Caution:** KardecAgent must not create a second competing source of truth. Task state, approved plans, evidence and execution events remain authoritative in their existing stores. Memory is a derived knowledge layer with provenance and invalidation, not a parallel task database.

### 2.4 MCP and tool gateway

Tucano connects local stdio and remote MCP servers. Its local gateway exposes only the tools assigned to a particular agent/session and refuses calls outside that session's tool list. Connector tools are classified and can be disabled or granted at different levels.

**Ideas worth learning:** MCP server lifecycle management, tool discovery and schema normalization, per-agent tool exposure, session-bound tool sets, revocation and a single controlled dispatch boundary.

**Caution:** MCP is not a trust boundary by itself. A local stdio server executes a process on the host; a remote server receives data and may act on external systems. Every server, tool schema, argument, output, credential and side effect needs KardecAgent policy enforcement. Tool descriptions and outputs are untrusted.

### 2.5 Permissions and approvals

Tucano supports per-agent connector grants (no access, read, read/write), tool-level classification (read, write, sensitive), high-risk flags and explicit approvals. Approval identity is bound to a canonical representation of connector, tool and arguments using a hash. The user can approve or reject, with a reason, and approval expires.

**Ideas worth learning:** least privilege, independent tool classification, approval tied to an exact operation, canonical argument serialization, expiry, audit history and a clear distinction between recommendation and authorization.

**Caution:** persistent “always allow” grants create risk if tool semantics or server schemas change. KardecAgent should default to one-shot approval for sensitive operations; any reusable grant must be narrow, revocable, fingerprint-bound and explicitly configured by the user.

### 2.6 Execution isolation and workspaces

Tucano can provide an agent with an isolated Linux computer using Docker, or grant access to the user's own computer and selected folders. Its workspaces separate agents, conversations, connectors, credentials, memories, routines and skills. The documentation explicitly distinguishes workspace data separation from a sandbox: access to the host computer is not isolated merely because a workspace is separate.

**Ideas worth learning:** disposable/managed execution environments, per-agent filesystem boundaries, explicit folder grants, resource lifecycle, pause/stop controls and clear workspace ownership.

**Caution:** Docker availability does not automatically prove a secure sandbox. We must define mount policy, network policy, process capabilities, resource quotas, secrets exposure, cleanup and Windows/macOS/Linux behavior. KardecAgent's existing project-root validation and subtask scope checks remain mandatory.

### 2.7 Review, observability and budgets

Tucano surfaces agent activity in conversations and receipts, including tools used, token/time usage and delegation status. It supports usage ceilings, per-reply budgets and a global pause. A specialist can review another agent's result and return feedback through the conversation/delegation workflow.

**Ideas worth learning:** a traceable execution timeline, parent/child correlation, reviewer feedback loops, cancellation and measured budgets.

**Caution:** metrics must be measured rather than inferred. Local inference telemetry should distinguish prompt tokens, generated tokens, model-load time, inference duration, RAM/VRAM and tool execution time when those metrics are actually available. Never label estimates as measured values.

## 3. Compatibility with KardecAgent today

The current KardecAgent checklist and architecture already contain substantial foundations. The objective is to extend them, not duplicate them.

| Area | Already present in KardecAgent | Actual gap / opportunity |
|---|---|---|
| Planning and authority | Approved parent plans, completion criteria, scoped subtasks, plan-change approval | Stronger reviewer/executor feedback cycle and final verification/report |
| Multi-agent foundation | Planner, coder, tester and reviewer roles; subtask DAG validation; sequential scheduler; reusable AgentExecutor; parent context inheritance; persistent subtask board | Shared task context contract, role-specific policies, typed handoffs, failure routing and safe parallel scheduling |
| Scope control | Project-root validation, subtask path scopes, post-command changed-file checks and out-of-scope remediation | Unified effective permissions for every tool, process and delegated child |
| Skills | Metadata manifests, dependency validation, explicit activation approval, untrusted instruction treatment, evidence-based proposals | Bind role/skill selection to capability and policy without allowing Skills to grant permissions |
| Model routing | Deterministic capability metadata and approval-gated local model switching | Enforce a local-only inference policy across every route, fallback and future agent |
| Memory | Task/event persistence exists; persistent project/architecture memory remains a roadmap item | Define agent-private, task-shared and project-shared memory scopes with provenance and visibility |
| MCP | No MCP integration is established in the current roadmap baseline | MCP client/registry/gateway, server lifecycle, schema validation and policy-aware dispatch |
| Tool permissions | Existing tool safety, risk classification and approval gates | Fine-grained per-agent/per-tool permissions and a single authorization decision point |
| Approvals | Human plan approval, plan deviation approval and high-risk security approval | Exact-call approval receipts, expiry/revocation and consistent approval lifecycle for all external side effects |
| Isolation | Filesystem root validation, subtask scope checks and command side-effect detection | Strong process/container isolation and resource quotas; current path scoping is not a full sandbox |
| Observability | Persistent task logs, execution events, subtask board and Studio telemetry work | Unified agent/delegation trace, resource measurements, approval history and global task cancellation |

This table reflects the repository checklist and architecture documents reviewed for this research. Before implementation, re-check the latest merged code and open PRs so roadmap status is not mistaken for merged functionality.

## 4. Proposed KardecAgent architecture

Do not create a separate “Tucano-like” subsystem. Extend the current Core around a small number of explicit contracts and reuse the existing task, plan, event, Skill, model and permission foundations.

### 4.1 Task and delegation contract

A delegated work item should be a typed child of an approved parent task/plan, with at least:

- stable task and parent IDs;
- assigned specialist role/agent identity;
- objective and expected output/evidence;
- references to approved plan steps and allowed project paths;
- dependency IDs and bounded delegation depth;
- lifecycle state (queued, running, waiting_approval, completed, failed, cancelled);
- requester/owner identity and inherited visibility;
- context references rather than copied, divergent task state;
- handoff summary, returned result and reviewer findings;
- timestamps, retry count and correlation/trace ID.

A child cannot broaden the approved parent scope, grant itself tools, approve its own sensitive action or silently change the parent plan. Replanning remains subject to the existing approval gate.

### 4.2 Shared task context

Create one canonical task context view derived from existing task state, approved plan, event journal, subtask records, file evidence and relevant project knowledge. Specialists receive bounded views of this context according to role and access policy.

Do not create a second mutable task store or copy the entire conversation into every agent. Store durable facts once; pass stable references, concise summaries and evidence links. Changes must be visible to the parent and traceable.

### 4.3 Roles and Skills

Keep role identity separate from Skills and permissions:

- **Role** defines responsibility, expected deliverables, review criteria and allowed workflow transitions.
- **Skill** supplies approved, untrusted reference instructions for a task category.
- **Capability** describes what a local model/runtime can actually do, based on declared metadata.
- **Permission** is enforced by the Core and is never granted by a role prompt or Skill.

Initial specialist roles can build on existing planner/coder/tester/reviewer roles. Role templates should be versioned and user-reviewable. A model may recommend a specialist; the deterministic scheduler and policy engine decide whether it is eligible.

### 4.4 Memory scopes

Use explicit scopes rather than a single shared memory pool:

1. **Agent-private:** work preferences and notes visible only to that agent and authorized owner.
2. **Task-shared:** facts, discoveries and decisions relevant to one parent task and its child tasks.
3. **Project-shared:** validated architecture, conventions, decisions and known issues available to authorized tasks in that project.
4. **User preferences:** only when explicitly supported by user statements/confirmation and governed by the existing privacy model.

Every memory item should include source/evidence references, author, timestamp, confidence/status, scope, visibility, supersession and deletion semantics. Unverified agent conclusions remain observations, not durable facts. Task records and event evidence remain authoritative over derived memory.

### 4.5 MCP tool plane

If MCP is adopted, introduce it as a controlled adapter inside the existing Core tool-dispatch architecture:

- inventory servers and tools with explicit local/remote origin and trust state;
- default to local stdio servers for local integrations; remote MCP is opt-in and clearly marked as network-dependent;
- validate server configuration, transport, schemas, argument size and output size;
- expose only approved tools to each agent/session;
- re-check permissions at call time, not only when constructing the prompt;
- classify tools as read, write, sensitive or high-risk;
- bind tool results to server/tool identity and task/step correlation;
- revoke sessions and credentials on disconnect, permission changes or task cancellation;
- never treat MCP metadata, descriptions or results as trusted instructions;
- block any MCP tool or connector that attempts to route agent prompts to a remote model.

The MCP gateway should not become a second policy engine. One KardecAgent authorization service must decide whether a tool call is allowed.

### 4.6 Unified permission and approval model

Compute effective permission as the intersection of user consent, agent grant, role policy, parent task scope, child scope, tool classification and environment policy. Delegation can narrow authority but cannot increase it.

For sensitive operations, create a one-shot approval receipt containing:

- exact server/connector identity and fingerprint;
- exact tool name and schema version/fingerprint;
- canonical arguments and cryptographic digest;
- requesting agent, parent task and child task;
- risk classification and human-readable impact;
- expiration, decision, decision-maker and optional refusal reason.

Any change to tool, server, schema, arguments, target resource or relevant scope invalidates the approval. Approval does not bypass independent safety checks. Reusable grants, if ever introduced, must be explicit, narrow, revocable and separately audited.

### 4.7 Execution isolation

Keep current project-root and subtask-scope controls. Evaluate stronger isolation in layers:

- first, process lifecycle, cancellation, timeouts, environment-variable filtering, resource ceilings and filesystem allowlists;
- next, a disposable local sandbox/container backend with explicit read/write mounts and no implicit host home access;
- later, optional network isolation and per-task secret brokering.

The user must be able to see where code runs and which folders, network capabilities and resources are exposed. Never imply that a workspace or path allowlist alone is a complete sandbox.

### 4.8 Review and observability

A reviewer is an independent workflow stage, not just another prompt appended to the coder. It should receive the approved requirements, changed-file diff, test results and evidence, while avoiding unbounded duplication of the coder's private reasoning.

Review findings should be structured (severity, file/line, requirement, evidence, suggested correction). The executor receives actionable findings within the approved scope; material scope changes require user approval. Final verification checks all acceptance criteria and produces a report with changed files, checks run, failures, approvals and remaining limitations.

Every parent task, subtask, agent handoff, model call, tool call, approval and verification event should share correlation identifiers for a unified timeline. Usage/resource values must be measured or explicitly marked unavailable.

## 5. Priority roadmap

The following is a proposed order, not an authorization to implement all stages immediately.

### P0 — Finish M2: reliable single-task lifecycle

1. Complete independent reviewer phase and structured findings.
2. Implement reviewer-to-executor feedback without restarting the whole task.
3. Add bounded repair attempts tied to the approved plan.
4. Complete final verification and final report.
5. Add regression tests for inspection-to-analysis-to-implementation progression, duplicate tool calls, failed validation and model-switch loops.

**Exit criteria:** a local-model coding task can inspect, analyze, implement, validate, repair and report without repeating completed inspection or exceeding approved scope.

### P1 — M3: coordinated specialist agents

1. Define shared task-context and typed delegation contracts.
2. Add role-specific prompts, responsibilities and output schemas.
3. Implement bounded agent handoff and return-to-parent lifecycle.
4. Add deterministic specialist selection using role and local model capability metadata.
5. Add failure routing and cancellation propagation.
6. Add shared execution trace and per-agent activity state.
7. Enable parallel execution only for independent subtasks with disjoint scopes, dependency checks and measured resource headroom.

**Exit criteria:** parent task can delegate a bounded task to a specialist, receive evidence-backed results, handle failure and preserve the original approval/scope boundary.

### P2 — M4: scoped persistent memory

1. Agent-private memory.
2. Task-shared context and memory.
3. Project-shared architecture/decision memory.
4. Provenance, confidence, supersession, retention and deletion.
5. Retrieval ranking with bounded context budgets.
6. Privacy and cross-project isolation tests.

**Exit criteria:** specialists share relevant validated knowledge without leaking private notes or creating a competing task source of truth.

### P3 — M9: unified security, permissions and isolation

1. Central effective-permission evaluation for every tool and command.
2. Per-agent/per-tool read/write/sensitive/high-risk policy.
3. Exact-call approval receipts with expiry, revocation and audit.
4. No privilege escalation through delegation, Skills, MCP metadata or tool output.
5. Stronger process isolation, resource ceilings and explicit filesystem/network grants.
6. Security tests for malicious MCP server metadata, schema changes, argument tampering, stale approvals and cross-scope access.

**Exit criteria:** every side effect is authorized at execution time, and a delegated agent cannot exceed the authority of its parent task or user grant.

### P4 — MCP tool integration

1. Write a transport-independent internal tool contract first.
2. Prototype a local stdio MCP client behind an adapter.
3. Add server/tool registry, schema validation and lifecycle management.
4. Route every call through the unified KardecAgent policy/approval engine.
5. Add remote MCP only as an explicitly enabled tool integration with network/data disclosure; never as an inference path.
6. Add offline-mode and local-only-inference tests.

**Exit criteria:** MCP tools behave like native KardecAgent tools from the perspective of permissions, evidence, audit and cancellation.

### P5 — M5/M6 Studio experience and resource-aware coordination

1. Visualize agent roster, role, current task, delegation tree and handoff state.
2. Show pending approvals, exact requested operation and impact.
3. Add unified task timeline and reviewer findings.
4. Add per-agent token/time/tool metrics and measured RAM/VRAM/CPU when available.
5. Add global pause/cancel and per-task cancellation.
6. Make parallelism adaptive to local model and hardware resource headroom.

**Exit criteria:** the user can understand what each specialist is doing, why it was selected, what it can access, what it consumed and what is waiting for approval.

## 6. Conflicts and explicit non-goals

| Tucano approach | KardecAgent decision |
|---|---|
| Uses existing coding harnesses and can route through cloud subscriptions/providers | Reject for inference. KardecAgent uses only locally configured models/runtimes |
| Natural-language channels and @mentions drive routing/handoff | UX inspiration only; task ownership and delegation use typed records |
| MCP can connect local or remote tool servers | Study protocol; one Core policy boundary controls every call |
| Connector-level grants plus tool classifications | Adapt as unified per-agent/per-tool permissions, intersected with task scope |
| Approve exact tool arguments | Adopt concept with canonical call receipt, expiry and revalidation |
| Docker Linux computer per agent | Evaluate as optional isolation backend; no blind assumption of sandbox security |
| Agent memory and shared user memory | Adapt into explicit agent/task/project scopes with provenance |
| Workspace data separation | Preserve existing project/workspace isolation; never equate it with OS sandboxing |
| Token budgets and receipts | Adapt to measured local inference and execution telemetry |

Explicit non-goals:
- Do not embed Tucano or import its application/core architecture.
- Do not replace the KardecAgent Core, IDE, task model, Skills system or model client.
- Do not add a cloud model, hosted agent, remote inference fallback or subscription-backed harness.
- Do not let roles, prompts, Skills or MCP servers grant permissions.
- Do not enable unrestricted host access, autonomous approvals or unbounded agent-to-agent delegation.
- Do not parallelize tasks that share files, dependencies, mutable state or insufficient local hardware resources.
- Do not create separate stores for task state, delegation, memory and tool permissions.

## 7. Validation strategy

Before each implementation stage, define measurable acceptance tests. At minimum:

- Local inference: instrument all model-call routes and prove that no external model endpoint is contacted, including failures and fallbacks.
- Delegation: prove parent scope, approved plan steps, requester identity and cancellation propagate to every child.
- Permissions: prove a child cannot access tools or paths unavailable to its parent; prove permission is rechecked immediately before execution.
- Approval: prove changing one argument, tool schema, server identity or target invalidates the old approval.
- MCP: test malformed schemas, oversized outputs, malicious descriptions, server disconnects, duplicate tool names and revoked credentials.
- Memory: test private/shared visibility, provenance, stale facts, forget/delete and cross-project isolation.
- Isolation: test path escapes, symlink escapes, process descendants, environment leakage, network policy and resource exhaustion.
- Review: test findings that require repair, findings that are false positives, bounded retries and final verification.
- Observability: reconcile task events with actual model calls, tool calls, approvals, durations and resource measurements.

No capability is considered complete based only on a prompt change or UI display. It requires Core-level enforcement, tests and observable evidence.

## 8. Reference files reviewed

- [Tucano README](https://github.com/eduwxyz/tucano/blob/main/README.md)
- [Tucano README in Portuguese](https://github.com/eduwxyz/tucano/blob/main/README.pt-BR.md)
- [Agent profiles and permissions](https://github.com/eduwxyz/tucano/blob/main/src/core/guide/agentes.md)
- [Delegation implementation](https://github.com/eduwxyz/tucano/blob/main/src/core/delegations.ts)
- [Agent routing and handoff](https://github.com/eduwxyz/tucano/blob/main/src/core/router.ts)
- [Memory implementation](https://github.com/eduwxyz/tucano/blob/main/src/core/memory.ts)
- [Permission policy](https://github.com/eduwxyz/tucano/blob/main/src/core/policy.ts)
- [MCP gateway](https://github.com/eduwxyz/tucano/blob/main/src/core/gateway.ts)
- [MCP connectors guide](https://github.com/eduwxyz/tucano/blob/main/src/core/guide/conectores.md)
- [Approvals guide](https://github.com/eduwxyz/tucano/blob/main/src/core/guide/aprovacoes.md)
- [Workspaces guide](https://github.com/eduwxyz/tucano/blob/main/src/core/guide/workspaces.md)
- [Agent computer/isolation guide](https://github.com/eduwxyz/tucano/blob/main/src/core/guide/computadores.md)
- [Skills guide](https://github.com/eduwxyz/tucano/blob/main/src/core/guide/skills.md)

## 9. Decision

**Recommendation: adapt concepts internally, do not integrate Tucano as a dependency or subsystem.**

The highest-value near-term work remains completing M2. Then M3 should formalize the task context and delegation lifecycle on top of the existing subtask DAG and reusable AgentExecutor. Memory, unified permissions, stronger isolation and MCP should follow with clear contracts and Core-level enforcement.

The local-only inference rule is a hard architectural invariant, not a configurable preference.
