# KardecAgent — Roadmap Execution Governance

This document defines how the implementation roadmap is sequenced, decomposed, validated and reported. `CHECKLIST.md` remains the single source of truth for item-level completion. This document provides the dependency order and exit gates; it does not replace the checklist or mark work complete by declaration.

## Non-negotiable architecture constraints

- **100% local AI inference.** All agent reasoning and model inference run on models installed and served locally (currently through the local runtime). No hosted inference APIs, cloud model fallback, remote coding harnesses or subscription-based inference.
- **No MCP and no external-agent connections.** The KardecAgent may use approved information-retrieval tools, including future web research, but those tools do not delegate reasoning to external agents or models.
- **One source of truth per domain.** Task state, approved plans, evidence, project index, memory and settings must each have a clear owner and stable contracts. Avoid parallel stores that disagree.
- **Architecture before dependencies.** External repositories are research references, not frameworks to transplant. New dependencies require a concrete gap, license/security review, maintenance assessment and measured benefit.
- **Approval boundaries remain explicit.** Model switching, scope expansion, sensitive operations, plan changes and other approval-gated actions cannot be silently authorized by complexity scores, skills, routing or agent coordination.
- **Observable claims only.** Tokens, RAM/VRAM, energy, latency, test status and resource use must be measured or clearly marked unavailable/estimated. Never fabricate telemetry.

## Execution method

Every implementation increment must include:

1. **Roadmap mapping:** identify its milestone, sub-item and prerequisite work in `CHECKLIST.md`.
2. **Baseline:** inspect current branch, source contracts, existing tests, open stacked PRs and CI before editing.
3. **Small scope:** one cohesive capability per PR/increment; separate refactors from behavior changes where possible.
4. **Acceptance criteria:** define observable behavior, failure behavior, security boundaries and compatibility expectations before coding.
5. **Tests:** unit tests, integration/regression tests and negative/security cases appropriate to the capability.
6. **Documentation:** update the relevant architecture document and `CHECKLIST.md`; distinguish completed foundations from remaining work.
7. **Validation:** run CI and inspect every job. A local edit or a created test is not evidence that tests passed.
8. **Delivery:** report changed files/capabilities, test counts and CI links, limitations, branch/PR relationships and whether anything was merged. Never merge without explicit user authorization.

A milestone is complete only when its exit gate is satisfied, not when its first component lands.

## Dependency-ordered roadmap

### Wave 0 — Stabilize the current implementation stack

**Scope:** historical consolidation of the L0/L1 project inventory, Studio reliability and initial L2 Python symbol-index work.

**Implementation status:** PRs #78, #79 and #80 were closed individually after their changes were incorporated through the consolidated PR #107. They are historical references, not open work awaiting review or merge. The current checklist records the delivered inventory, symbol-index and Studio capabilities separately from their remaining benchmark and runtime-validation gates.

**Exit gate status:** the integration/consolidation work is complete. Remaining L0/L1/L2 scale benchmarks, semantic dependency resolution and cross-language retrieval remain tracked under M7; they must not be treated as completed by the historical PR consolidation.

### Wave 1 — M2: Reliable planning, review and final verification (highest priority)

**Goal:** every approved task has a verifiable lifecycle from plan to independent review and final report.

Implementation sequence:
1. Define a stable review contract and reviewer input containing the approved plan, changed-file inventory, relevant diffs, tool evidence and validation results.

**Implementation update (incremental, not milestone-complete):** the first review-gate slice is present on `feat/m2-independent-review-gate`. It adds a strict JSON review contract with severity, category, evidence, rationale, recommendation and optional workspace-relative file/line provenance. For executions that changed the workspace, the executor performs a separate reviewer call after deterministic checks, records the result, and returns actionable findings to the implementer. One correction/re-review cycle is allowed; unresolved findings or invalid reviewer output block completion. The reviewer receives the approved plan, changed-file evidence, diffs and check results, not the implementer's final completion claims. Read-only/no-change executions record that implementation review was not applicable.

This initial reviewer call uses the same configured local model in a fresh role-specific request. It is a separate review phase, not yet an independently provisioned reviewer model/agent. No model switch is performed or implied; any future switch remains subject to explicit user approval. The final report contract and independent final reconciliation remain pending.
2. Add an independent review phase after implementation and before finalization. The reviewer must not inherit the coder's unverified claims as facts.
3. Produce structured findings with severity, file/line provenance, evidence, rationale and actionable correction.
4. Add a bounded reviewer-to-coder feedback cycle. Revisions must stay inside approved scope; scope changes still require the existing approval flow.
5. Re-run affected checks after corrections; preserve failed and superseded evidence rather than overwriting history.
6. Add a final verification gate that independently checks completion criteria, changed-file scope, test/check outcomes and unresolved findings.
7. Produce a structured final report: completed work, changed files, checks run and outcomes, review findings, unresolved risks and limitations.

**Exit gate:**
- A task cannot finalize while required review or verification is missing.
- A reviewer finding cannot be marked fixed without new source/validation evidence.
- Failed checks, unavailable checks and skipped checks remain distinct.
- Feedback loops have explicit attempt limits and stop safely when blocked.
- Regression tests cover clean completion, finding/fix/re-review, unresolved critical finding, out-of-scope finding, unavailable check and exhausted review budget.

### Wave 2 — M3: Local specialist coordination

**Goal:** coordinate specialized roles without creating external-agent dependencies or duplicating task truth.

Implementation sequence:
1. Shared immutable task context plus explicit role-owned outputs.
2. Role contracts and prompts for planner, implementer, tester, reviewer and security reviewer.
3. Typed handoffs with provenance, scope, expected output and acceptance criteria.
4. Failure routing based on structured failure classes and evidence.
5. Context/execution tracing per role, including local model identity and measured usage when available.
6. Safe parallelism only for dependency-independent workspaces/outputs, with conflict detection and a deterministic integration gate.

**Implementation update (incremental, not milestone-complete):** the first typed handoff slice is now being added to the independent reviewer path. It builds a bounded immutable context snapshot from the approved plan, approved scope and task-journal evidence; the reviewer receives that envelope and its result is bound to the originating context with an output digest and evidence sequence references. This establishes a reusable contract, but planner/implementer/tester/security-reviewer adoption, role-specific prompts, failure routing and resumable handoffs remain open.

**Exit gate:**
- All specialists use local models only.
- Parent approved plan remains the source of truth.
- No specialist can expand permissions or scope.
- Handoffs are durable, attributable and resumable.
- Parallel work cannot race on the same mutable files without explicit isolation/coordination.
- Failure, cancellation and recovery tests cover partial completion.

### Wave 3 — M4: Persistent project memory

**Goal:** preserve useful project knowledge with provenance, review and controlled updates.

Implementation sequence:
1. Project profile and architecture facts with source references.
2. Coding conventions, decisions and rationale.
3. Known issues and validated task history.
4. Retrieval by project/task relevance with freshness and provenance.
5. Candidate memory extraction separated from approved memory writes.
6. User review/approval, edit and forget workflows.
7. Invalidation when source facts change; conflict and stale-memory handling.

**Exit gate:**
- No unreviewed model output becomes authoritative memory.
- Each fact has provenance, timestamp/version and confidence/state.
- User can inspect, approve, correct and forget records.
- Memory never overrides current source code, user instructions or approved plan.
- Profile memory and project memory remain clearly separated.

### Wave 4 — M5: Studio and operational observability

**Goal:** make the actual execution state understandable and controllable.

Implementation sequence:
1. Live event stream with stable event contracts and reconnection behavior.
2. Task queue, cancellation, resume and clear task lifecycle.
3. Activity Center timeline and filters with measured counters.
4. Plan/step/subtask visualization, approvals and review findings.
5. Context/model/resource telemetry with exact-vs-estimated and unavailable states.
6. Project selector, diff viewer and local API/dashboard only after Core contracts are stable.
7. IDE integrations only after a separate architecture and maintenance assessment.

**Exit gate:**
- UI state is reconciled with Core acknowledgements and durable storage.
- No optimistic UI action can falsely claim persistence.
- Cancellation and reconnect do not corrupt task state.
- Metrics are sourced from actual events/runtime measurements.
- Accessibility, error, loading and empty states are tested.

### Wave 5 — M6: Adaptive execution and autonomy

**Goal:** improve efficiency and recovery without relaxing user control.

Implementation sequence:
1. Deterministic task/failure classification.
2. Context ranking and source-aware compression with canonical evidence preservation.
3. Model capability profiles based on observed/declared metadata, not model-name guesses.
4. Local model routing and model-switch proposal requiring user approval.
5. Retry/recovery policy with bounded attempts and idempotency protection.
6. Safe parallel task scheduling after M3 isolation and conflict detection.
7. Benchmark-based adaptation for small local models.

**Exit gate:**
- Model changes always request approval.
- No automatic permission or scope expansion.
- Canonical instructions, tool results and approved evidence are never silently discarded.
- Every retry has a reason, limit and trace.
- Performance improvements are demonstrated by reproducible benchmarks.

### Wave 6 — M7: Project Intelligence Index

**Goal:** move from bounded path context to precise, incremental code navigation for large projects and small local models.

Implementation sequence:
1. L0/L1 workspace and directory inventory (foundation already implemented; validate).
2. L2 Python definitions/imports/references (initial foundation in PR #80; validate).
3. Native symbol-search tool with bounded results and file/line provenance.
4. On-demand symbol expansion and focused source-range retrieval.
5. More language parsers (initial candidates: TypeScript/JavaScript and Rust), selected by repository evidence and dependency review.
6. Better symbol identity, import resolution, reference resolution and candidate dependency graph; clearly distinguish lexical matches from semantically resolved edges.
7. Incremental invalidation and cache integrity/recovery tests.
8. Synthetic and real-project benchmarks at 1k/10k/50k files, measuring scan time, incremental time, memory, prompt reduction, retrieval precision and task success.

**Exit gate:**
- Indexing is deterministic, incremental, bounded and rebuildable.
- Project code is never executed during indexing.
- Cache corruption or parser failures degrade safely to native file/search tools.
- Search results always include source provenance and bounded output.
- No language is advertised as supported until parser tests and benchmarks exist.
- Small-model performance is measured against a baseline.

### Wave 7 — M8: IDE code intelligence

**Goal:** integrate project intelligence into the existing IDE rather than replacing the editor/framework.

Implementation sequence:
1. Audit current editor architecture and extension points.
2. Share the Core project index through a stable local contract.
3. Add symbol navigation, references, diagnostics and code context where the current editor supports them.
4. Evaluate LSP, Tree-sitter, SCIP or other technologies individually against concrete gaps.
5. Add incremental refresh, cancellation, stale-result handling and project switching.
6. Consider debugger/terminal/editor enhancements only after the baseline is documented.

**Exit gate:**
- No editor/framework migration without separate user approval.
- IDE and Agent use one project-index source of truth.
- Indexing does not block editing or destabilize the Core.
- Navigation results are versioned and stale results are detectable.

### Wave 8 — M9: Security and controlled execution

**Goal:** strengthen isolation and auditability as capabilities grow.

Implementation sequence:
1. Threat model for filesystem, shell, network, credentials, plugins and project content.
2. Explicit capability grants and least-privilege tool policy.
3. Process cancellation, timeouts and resource ceilings.
4. Workspace isolation and side-effect monitoring for commands/subtasks.
5. Secret handling, redaction and audit log hardening.
6. Dependency/license/supply-chain review for new parsers and integrations.
7. Adversarial tests for prompt injection, path traversal, symlinks, malicious project files and approval bypass.

**Exit gate:**
- No unrestricted OS access.
- Sensitive/high-risk operations retain explicit approvals.
- Isolation claims match tested enforcement; workspace separation alone is not described as a sandbox.
- Security events are auditable and recovery is tested.

### Small-model output headroom follow-up (incremental)

The Ollama request path now derives an effective `num_predict` from measured prompt usage, the conservative working limit and the safety margin. This prevents a fixed 1024-token output reservation from exceeding the remaining safe context on longer prompts. Requests with fewer than 64 safe output tokens fail before inference with a diagnostic instead of knowingly issuing a request likely to terminate empty. This is a bounded budget correction, not a claim that the LFM3 empty-response issue is fully resolved; actual model behavior still requires local validation and regression CI.

### Failure-class recovery and native skills (incremental)

Failure diagnosis now distinguishes model context exhaustion, empty model output,
truncated output and malformed tool-call protocols from transient provider and
tool failures. The diagnostic persists a machine-readable recovery strategy
with the original error. Context/empty/truncated/protocol failures are excluded
from blind automatic retries; they require a bounded, class-specific response
rather than repeating the same request or silently changing models.

The IDE distribution also bundles seven read-only native skills for project
analysis, safe file editing, Python, frontend, testing/debugging, Git workflow
and security review. They share the existing dependency, fingerprint and
explicit session-approval lifecycle; bundled skills cannot grant permissions or
be overwritten by workspace packages.

## Cross-cutting work that must not disappear from the roadmap

- **M0/M1 exit criteria:** real local-model end-to-end workflow, inspect/modify/test/fix loop, configurable iteration stop and final report; post-task checkpoint and process cancellation/resource limits remain tracked until verified.
- **Small-model readiness:** context-budget regression tests, synthetic large-context benchmarks, model metadata correctness and local hardware measurements.
- **Skills:** metadata-only ranking; instruction loading only after explicit user approval. Skills do not grant permissions.
- **Memory:** user-controlled capture/approval, review and forget.
- **Testing:** unit, integration, security, regression and benchmark coverage, with CI evidence attached to the relevant PR.
- **Documentation:** architecture contracts and roadmap updated with every cohesive increment.

## Current priority queue

1. **M2 runtime closure:** validate report restoration and the full plan → execution → review → reconciliation lifecycle after Core/Studio restart and with real local Ollama models.
2. **M3 specialist completion:** finish role-specific prompts, shared context rollout, handoff identity/depth/cancellation guarantees and complete per-role trace correlation; retain explicit approval for reassignment.
3. **M4 controlled memory:** implement scoped project/task/agent memory with provenance, user approval, freshness and cross-project isolation.
4. **M5 Studio observability:** complete nested-task/delegation visualization, approval details, cancellation and durable UI/Core reconciliation.
5. **M6 small-model execution:** calibrate context budgets and task-aware routing using repeatable local-model benchmarks; keep model switching approval-gated.
6. **M7 project intelligence:** add resolved semantic dependencies/cross-language retrieval and 1k/10k/50k synthetic scale benchmarks.
7. **M8 IDE intelligence and M9 security:** advance shared-index editor features, unified permission checks, process lifecycle/resource ceilings and adversarial validation in dependency order.

The former Wave 0 PR stack (#78–#80) is historical and was consolidated through PR #107; it is no longer an open priority. No item above is considered complete without its checklist evidence and exit gate.

The priority queue is reviewed after each milestone based on test evidence, user feedback and architectural dependencies. It is not permission to skip approval gates or silently change the roadmap.


### M2 final report and reconciliation (incremental)

The execution report is now schema version 2 and is assembled from the durable task journal. It includes approved plan, completed step events, criterion/evidence pairs, changed-file records, verification checks, independent review, subtask board and measured model/context/resource events. Metrics remain absent unless recorded by the runtime.

For tasks marked completed, reconciliation now blocks a consistent-success result when approved plan steps are missing completion events, completion criteria lack exactly one matching non-empty evidence item, evidence references unapproved criteria, verification did not pass, independent review did not pass, or a present subtask board is incomplete. Non-completed tasks retain diagnostic reports without being misrepresented as successful.

Remaining M2 work: reconcile journal file-change claims against a fresh workspace snapshot and artifact fingerprints at report time; add subtask-parent evidence aggregation coverage; validate persisted reports after restart and exercise the contract with real local-model runs. This increment does not claim the M2 exit gate is complete.


### M2 workspace snapshot reconciliation and specialist Skills

Execution reports now optionally receive the task workspace root and compare every journaled file change against its latest integrity fingerprint on disk. Missing fingerprints, mismatched content, path escapes and symlink traversal are reported as blockers for completed tasks. This is a read-only final snapshot check; it does not repair, overwrite or roll back workspace files. The report preserves per-file expected and observed SHA-256 values when safely measurable.

Five additional native instruction-only Skills cover backend/API engineering, database engineering, DevOps/CI, performance profiling and technical documentation. They reuse existing foundational Skill dependencies and do not add tools, permissions, network access or automatic execution. Packaging/Studio validation and local runtime tests remain open.


### M2/M3 subtask evidence and report recovery

The parent execution report now aggregates completed-subtask evidence from the parent task's append-only journal and cross-checks it against the persisted task board. A completed board entry without a matching durable completion event and non-empty identical evidence blocks a completed parent report. TaskStore exposes a read-only report-reopen operation that reconstructs the task from its integrity-checked snapshot and hash-chained journal, then returns the latest supported report without allowing caller mutation to alter persisted state. Unit coverage validates both positive and negative reconciliation and reopening after constructing a fresh store instance. Studio/Core restart integration and real local-model validation remain open; this increment does not claim the M2/M3 exit gates are complete.


### M3 typed specialist handoffs (incremental)

Subtask execution now receives an immutable typed handoff containing its specialist role, objective, approved parent-plan step numbers, declared file scope, and evidence from completed dependencies. The handoff explicitly carries no granted permissions and preserves separate approval requirements for model switching and Skill loading. Specialist outcomes are validated against the originating handoff and require non-empty evidence for completed status. Creation and return events are recorded in the parent journal. Decomposition now recognizes security reviewer, documenter, and planner roles in addition to the existing roles. Studio visualization, richer failure routing, and real local Ollama integration remain open; no M3 exit gate is claimed complete.


### M3 approval-gated specialist failure routing (incremental)

Classified subtask failures now produce a deterministic specialist-role recommendation (for example, verification to tester, tool execution to debugger, context exhaustion to planner). The recommendation is journaled for coordinator/UI review. This is advisory only: it does not reassign the task, switch the local model, activate Skills, retry, or change permissions. Any future reassignment requires a separate explicit user approval flow. Studio approval/resume integration and real Ollama failure validation remain open.


### M3/M4 reliable single-file editing and evidence-grounded chat confirmations

A clearly scoped one-file edit now uses a deterministic inspect/edit/read-back plan instead of spending a model call on a predictable planning envelope. The target path is resolved from the current instruction, the active editor when the request is referential, or the most recent user turn that explicitly named one file. The deterministic path still goes through the existing plan-approval gate and does not write files or grant permissions.

The Studio runtime also retains a bounded in-memory summary of recent task outcomes. Follow-up questions such as "então conseguiu?" are answered from the task status and append-only execution events, not from a free-form model response. A file edit is only reported as verified when the journal contains a file-change event followed by a later read_file result for that same path. Failed or incomplete tasks are never described as successful. These outcomes are process-local; after a runtime restart, the assistant conservatively says it cannot confirm unless a durable task record is explicitly loaded.

This increment addresses the observed planner context exhaustion for simple edits and the false-success conversational response. It does not claim that every local model can reliably produce valid tool calls: the existing tool schema, approval gates, bounded recovery, scope checks, and post-write verification remain authoritative. End-to-end Studio testing with LFM3 and smaller local models remains an exit criterion.


### M3 specialist visibility in the Activity Center (incremental)

The Studio Activity Center now derives a read-only specialist view from the existing append-only Core events. It presents typed handoff role, objective, declared path scope, returned status/summary/evidence, and conservative failure-routing recommendations. The view does not create approvals, reassign specialists, switch models, activate Skills, or resume tasks. This is an observability increment only; explicit approval and safe subtask resume remain separate work and continue to be required before any reassignment can occur.


### M3 explicit specialist reassignment approval and resume (incremental)

The Studio now offers an explicit action to approve a recommended specialist role and resume a recoverable failed task. The Core validates the submitted approval against the latest persisted failure-routing recommendation, current role, failed subtask state, and supported specialist role set. The board resets only that failed subtask to pending, preserves its resume cursor and completed dependencies, and clears the previous attempt's result/evidence so it cannot be mistaken for the new attempt. An append-only approval event is recorded before execution resumes. This action does not switch models, load Skills, grant permissions, widen declared scope, or retry unrelated subtasks. End-to-end persistence/restart and local Ollama validation remain required.


### Wave 4 — Small-model execution efficiency (incremental update)

**Implemented slice:** explicit one-file literal append requests can be represented as persisted deterministic microtasks. The Core prepares the exact operation and file fingerprint, requests the existing plan approval, performs the atomic append through the root-confined filesystem, and verifies the final UTF-8 content by read-back. This mechanical path uses no model inference after approval and records task-journal evidence. Optional context is compacted for the remaining deterministic single-file execution path.

**Remaining work:** extend only through separately specified and tested operation contracts (exact replacement, bounded patches, safe creation); make context budgeting output-headroom-aware for all model calls; validate on real installed small models and the Studio runtime; and retain explicit approval for any model switch or expanded scope. This slice does not mark the broader small-model milestone complete.
