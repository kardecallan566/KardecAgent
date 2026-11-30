# KardecAgent — Implementation Checklist

Source of truth for implementation progress.

Legend: [ ] Not started | [~] In progress | [x] Completed | [!] Blocked

## M0 — Foundation

### Repository
- [x] Create GitHub repository
- [x] Add project README
- [x] Add Python .gitignore
- [x] Define architecture and principles
- [x] Create implementation checklist

### Python foundation
- [x] Create pyproject.toml
- [x] Create package structure
- [x] Add CLI entry point
- [x] Add configuration
- [x] Add logging
- [x] Add initial tests

### LLM
- [x] OpenAI-compatible client
- [x] Configurable base URL/model/API key
- [x] Timeout
- [x] Response normalization
- [x] Structured tool-call parsing
- [x] Malformed-response recovery
- [ ] Streaming

### Project tools
- [x] Project-root validation
- [x] Filesystem escape protection
- [x] Project scanner
- [x] Ignore generated/dependency directories
- [x] Read/write files
- [x] Text search
- [ ] Symbol-aware search
- [x] Language detection
- [ ] Context extraction

### Terminal
- [x] Project-root execution
- [x] Timeout
- [x] Output limits
- [x] Basic dangerous-command protection
- [x] Configurable allowlist
- [ ] Process cancellation
- [ ] Resource limits
- [ ] Interactive commands

### Agent loop
- [x] Task state
- [x] Execution events
- [x] Observe/decide/act loop skeleton
- [x] Iteration limit
- [x] Tool dispatch
- [x] Structured execution results
- [x] Execution logging
- [x] Real model-driven tool selection
- [x] Completion detection
- [x] Retry/recovery
- [x] Test-failure feedback loop

### Tests
- [x] Configuration
- [x] Root security
- [x] Filesystem
- [x] Search
- [x] Terminal policy
- [x] Agent state
- [x] Mocked end-to-end LLM test
- [ ] Real local-model end-to-end test

### M0 exit criteria
- [ ] Contact local model
- [ ] Inspect real project
- [ ] Modify real project
- [ ] Run project tests
- [ ] Interpret failures
- [ ] Correct failures
- [ ] Repeat until tests pass
- [ ] Stop at configurable maximum iterations
- [ ] Produce final execution report

## M1 — Reliable Coding Loop
- [x] Structured tool schema
- [x] Tool-call validation
- [x] Patch-based editing
- [x] File-change verification
- [x] Automatic test command discovery
- [x] Typecheck/lint/build detection
- [x] Test-result parsing
- [x] Error summarization
- [x] Git status/diff
- [x] Pre-task checkpoint (implemented as a post-approval safety checkpoint)
- [ ] Post-task checkpoint
- [x] Rollback (safety/confirmation layer with conflict guard)
- [x] Task interruption/resume
- [x] Persistent task logs

## M2 — Planning & Verification
- [x] Explicit planning phase
- [x] Structured execution plan
- [x] Human approval gate before implementation
- [x] Approved plan passed to execution context
- [x] Stored plan
- [x] Plan progress
- [x] Completion criteria
- [ ] Reviewer phase
- [ ] Reviewer findings
- [ ] Reviewer → coder feedback
- [ ] Final verification
- [ ] Final report

## M3 — Multi-Agent
- [x] Planner role
- [x] Coder role
- [x] Tester role
- [x] Reviewer role
- [ ] Shared task context
- [ ] Role prompts
- [ ] Agent handoffs
- [ ] Failure routing
- [ ] Context/execution tracking

## M4 — Persistent Memory
- [ ] Project profile
- [ ] Architecture memory
- [ ] Coding conventions
- [ ] Decisions
- [ ] Known issues
- [ ] Task history
- [ ] Memory retrieval/update/validation

## M5 — Developer Interfaces
- [ ] Local HTTP API
- [ ] Web dashboard
- [ ] Live events
- [ ] Task queue/cancellation
- [ ] Project selector
- [ ] Git diff viewer
- [ ] VS Code extension

## M6 — Advanced Autonomy
- [ ] Context ranking
- [ ] Model routing
- [ ] Context compression
- [ ] Failure classification
- [x] Recovery strategies
- [x] Evaluation benchmarks
- [x] Long-running task recovery
- [ ] Safe parallel tasks
- [x] Human approval gates

## Early-version non-goals
- [ ] Never give the model unrestricted OS access
- [ ] Avoid cloud LLM dependency
- [ ] Avoid complex UI before the core loop is reliable
- [ ] Avoid multi-agent complexity before single-agent reliability
- [ ] Avoid premature inference optimization


## M2 implementation notes

- [x] Plan tracker with sequential active-step state.
- [x] Mutating tool calls require a plan step.
- [x] Agent rejects actions outside the active approved step.
- [x] Agent requires explicit step completion with evidence.
- [x] Agent rejects finalization until all approved steps are completed.
- [x] Git checkpoint moved to after explicit plan approval.
- [x] Plan deviation flow with a second user approval gate.

- [x] Replacement plan must be complete and structurally validated before approval.
- [x] Rejected plan changes leave the currently approved plan active.


## M2 implementation notes

- [x] Completion criteria are part of the approved plan.
- [x] Finish requires one non-empty evidence item for every completion criterion.
- [x] Completion evidence is recorded in the final verification event.


## Security-Sensitive Execution

- [x] Classify tasks as normal, low-risk, sensitive, or high-risk.
- [x] Detect authentication, authorization, credentials, secrets, tokens, sessions, cryptography, and related security scope.
- [x] Automatically inject mandatory security requirements into sensitive/high-risk plans.
- [x] Show security level and requirements during plan approval.
- [x] Pass security mode and requirements into the execution context.
- [x] Add tests for security classification and mandatory requirements.
- [x] Require an additional approval gate for high-risk implementation.
- [x] Security reviewer phase with structured findings.
- [x] Automated basic secret scanning for common hardcoded credentials/keys/tokens.\n- [x] Dependency vulnerability checks.\n- [x] Independent security review phase with structured findings.


## Web Research
- [x] Explicit read-only `search_web` tool.
- [x] Structured web result output (title, URL, snippet).
- [x] Query and result-count validation.
- [x] Deterministic source provenance classification.\n- [x] Source credibility guidance and cross-check policy.
- [x] Page-content retrieval for selected sources.
- [x] Basic URL safety / SSRF protections.\n- [x] Domain allow/deny controls.


## M3 implementation notes

- [x] Logical subtask model and lifecycle states.
- [x] Dependency graph validation and cycle detection.
- [x] Subtask scope validation against project root.
- [x] Configurable subtask/depth limits.
- [x] Sequential subtask scheduler.
- [x] Approved-plan step references on subtasks.
- [x] Orchestrator decomposition prompt with JSON validation.
- [x] Orchestrator rejects subtasks outside the approved plan.
- [x] Adapter to execute subtasks through a reusable approved-plan AgentExecutor.
- [ ] Parallel execution of independent subtasks.


### M3 implementation notes — execution integration

- [x] Reusable AgentExecutor extracted from the public AgentLoop workflow.
- [x] Approved plans can execute without a second planning/approval cycle.
- [x] Parent plan context is inherited by logical subtasks.
- [x] Subtask scopes are enforced for direct file mutations.
- [x] Subtasks cannot request parent-plan changes.
- [x] Large approved plans automatically route through logical subtasks.
- [x] Parent verification runs after all subtasks complete.
- [x] Post-command changed-file scope enforcement.
- [x] Persistent subtask board.


### M3 implementation notes — command side-effect isolation

- [x] Capture working-tree paths before scoped commands.
- [x] Detect newly introduced changed paths after commands.
- [x] Fingerprint pre-existing dirty files so in-place changes are detected.
- [x] Reject command execution results that introduce changes outside the subtask scope.
- [x] Automatic safe remediation/rollback for out-of-scope command side effects.


## M7 — Local Inference Intelligence (strategic research)

Status: [~] Research and architecture planning only. No runtime implementation is authorized yet.

- [x] Register the long-term goal: stronger local models with efficient RAM/CPU/GPU use.
- [x] Initial review of OpenSet LLM, llama.cpp, ik_llama.cpp, ExLlamaV3, MLC LLM, vLLM, SGLang, mistral.rs, and MoE offload experiments.
- [x] Document candidate architectures, limitations, risks, and staged validation plan.
- [ ] Inventory target PC hardware and operating system.
- [ ] Define desktop responsiveness and resource-budget thresholds.
- [ ] Build a reproducible, same-hardware benchmark matrix.
- [ ] Compare model quality after quantization on coding/planning/tool-use tasks.
- [ ] Validate RAM/VRAM pressure, CPU limits, hybrid placement, and model lifecycle.
- [ ] Prototype isolated backend adapters only after benchmark evidence.
- [ ] Add task-aware inference routing under existing model-approval policy.
- [ ] Production hardening, version pinning, license tracking, and fallback validation.

Reference: [docs/LOCAL_INFERENCE_INTELLIGENCE.md](docs/LOCAL_INFERENCE_INTELLIGENCE.md)

Guardrails:
- This track does not replace or delay M2 planning/verification and M3 orchestration reliability.
- No automatic model download, dependency installation, engine execution, or model identity change without the required user approval.
- Keep inference engines isolated from the KardecAgent Core process.
- Prefer measured quality/resource/desktop-responsiveness gains over tokens/second alone.

## Tucano architecture research — roadmap proposal (planning only)

Reference analysis: `docs/TUCANO_ARCHITECTURE_RESEARCH.md`.

**Hard invariants:** 100% of agent inference and intelligence runs on locally configured models. All agents, coordination and tool dispatch remain inside KardecAgent. No cloud LLM, external inference API, hosted gateway, subscription-backed harness, remote model fallback, MCP integration or connection to external agent runtimes. Future internet research uses KardecAgent-owned tools; websites and repositories provide information, not agents or AI inference.

This section records future work only. It does not mark unimplemented capabilities as complete and does not authorize implementation by itself.

### M2 — finish reliable single-task lifecycle first
- [ ] Independent reviewer phase with structured findings.
- [ ] Reviewer-to-executor feedback and bounded repair within approved scope.
- [ ] Final verification of every acceptance criterion.
- [ ] Evidence-backed final report.
- [ ] Regression suite for repeated inspection/tool calls, failed validation, replanning and model-switch loops.

### M3 — coordinated specialist agents
- [ ] Define one canonical shared task-context contract derived from existing task, plan, event and subtask records.
- [ ] Define typed delegation records linked to parent task and approved plan steps.
- [ ] Add explicit role responsibilities, deliverable schemas and workflow permissions.
- [ ] Implement bounded handoff/return lifecycle with requester identity, depth limits, cycle prevention and cancellation propagation.
- [ ] Route failures to eligible specialists without expanding approved scope.
- [ ] Share evidence and context by stable references; avoid duplicated mutable task state.
- [ ] Add unified parent/child/agent trace correlation.
- [ ] Enable parallelism only after dependency, disjoint-scope and measured local-resource checks.

### M4 — scoped persistent memory
- [ ] Agent-private memory scope.
- [ ] Task-shared memory/context scope.
- [ ] Project-shared architecture and decision memory.
- [ ] Evidence provenance, confidence/status, supersession and deletion semantics.
- [ ] Retrieval budgets and cross-project/privacy isolation tests.
- [ ] Keep task state and execution journal as the source of truth; memory is derived knowledge, not a duplicate task database.

### M9 — unified security, permissions and isolation
- [ ] Central effective-permission evaluation at tool/process execution time.
- [ ] Per-agent/per-tool read, write, sensitive and high-risk grants.
- [ ] Exact-call approval receipt bound to the native tool, schema and canonical arguments.
- [ ] Approval expiry, revocation, audit and revalidation on any material call change.
- [ ] Prove delegated agents cannot gain authority beyond parent/user grants.
- [ ] Process lifecycle, cancellation, environment filtering and resource ceilings.
- [ ] Evaluate disposable local sandbox/container execution with explicit mounts and network policy.
- [ ] Security tests for tool-description/output injection, stale approvals, schema changes, path escapes and cross-scope access.

### M5/M6 — coordinated-agent Studio and resource awareness
- [ ] Agent roster, roles, delegation tree and handoff visualization.
- [ ] Approval queue with exact operation, arguments and impact.
- [ ] Unified timeline for agent/model/tool/approval/review events.
- [ ] Per-agent measured token, duration, RAM/VRAM/CPU and tool metrics; mark unavailable metrics honestly.
- [ ] Global pause and per-task/per-agent cancellation.
- [ ] Resource-aware concurrency based on actual local hardware headroom.

### Architectural decision
- [x] Tucano is a reference for patterns and design study only; no Tucano subsystem/framework is adopted.
- [x] Preserve KardecAgent Core, IDE, task model, Skills, model client and single-source-of-truth architecture.
- [x] Local-only inference is a hard invariant for planning, routing, delegation, coding, review, memory and summarization.
- [x] Roles, Skills, external tool descriptions and tool outputs cannot grant permissions or override policy.
- [x] No MCP integration or external agent-runtime connections; all agents are managed locally by KardecAgent.

