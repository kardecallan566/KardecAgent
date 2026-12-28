# KardecAgent — Implementation Checklist

Source of truth for implementation progress.

Roadmap sequencing, dependencies, exit gates and implementation governance: [`docs/ROADMAP_EXECUTION_GOVERNANCE.md`](docs/ROADMAP_EXECUTION_GOVERNANCE.md). This checklist remains the item-level source of truth; a milestone is not complete until its documented exit gate is satisfied.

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
- [x] Symbol-aware search
- [x] Language detection
- [ ] Context extraction

### Terminal
- [x] Project-root execution
- [x] Timeout
- [x] Output limits
- [x] Basic dangerous-command protection
- [x] Configurable allowlist
- [x] Process cancellation
- [x] Cancel the running task from the Studio (stops model waiting and further tools; a command already running finishes on its own)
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
- [x] Post-task checkpoint (undo a task's file edits from the Studio)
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
- [~] Reviewer phase (structured independent implementation review for changed workspaces; uses the configured local model in a separate review call)
- [~] Reviewer findings (severity, category, evidence, rationale, recommendation and optional file/line provenance)
- [~] Reviewer → coder feedback (one bounded correction/re-review cycle; unresolved findings block completion)
- [~] Final verification (existing deterministic checks plus review gate; independent scope/evidence reconciliation remains)
- [x] Final report contract: versioned report generated from the task journal with plan, completed steps, criteria evidence, changed files, checks, review, model/context/resource events.
- [~] Final independent reconciliation: approved steps, criterion evidence, verification, review, subtask completion and journaled file changes are reconciled against workspace fingerprints; packaged-runtime and real local-model validation remain.

## M3 — Multi-Agent
- [x] Planner role
- [x] Coder role
- [x] Tester role
- [x] Reviewer role
- [~] Shared task context (immutable reviewer context snapshot with approved plan, scope and journal provenance; rollout to all roles remains)
- [ ] Role prompts (role records and typed handoffs exist; dedicated, complete prompts for every specialist remain)
- [~] Agent handoffs (typed reviewer handoff with context identity and output digest; other specialist roles remain)
- [~] Failure routing (deterministic specialist recommendations and approval-gated reassignment exist; real-model validation remains)
- [~] Context/execution tracking (task journal, subtask hierarchy, handoff events and model/context telemetry exist; complete per-role tracing remains)

## M4 — Persistent Memory
- [ ] Project profile
- [ ] Architecture memory
- [x] Coding conventions (KARDEC.md / AGENTS.md read when planning and executing)
- [ ] Decisions
- [ ] Known issues
- [x] Task history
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
- [~] Evidence-backed model capability profiles from local runtime metadata (context, parameter size, family, quantization, tool/vision/embedding support; behavioral reliability probes remain)
- [ ] Per-model behavioral benchmark profiles (tool-call validity, structured output, coding, planning, latency and context reliability)
- [~] Capability-aware context/output budgeting and task decomposition (task-aware context compiler integrated; calibration and task-decomposition adaptation remain)
- [ ] Adaptive routing based on observed task outcomes, not model-name heuristics
- [~] Context ranking (task-aware source allocation is in place; evidence-based ranking calibration remains)
- [~] Model routing (approval-gated escalation and deterministic fast/primary routing; capability-aware task routing remains)
- [x] Context compression (source-aware budgets, canonical evidence preservation and ephemeral-history trimming)
- [x] Failure classification (bounded deterministic recovery categories; model-specific behavioral diagnosis remains)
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


## M6 / Small-model context efficiency

- [x] P1 foundation: explicit context budget, output reserve, safety margin and exact/estimated token-count distinction.
- [x] P1 foundation: safe trimming primitive restricted to explicitly ephemeral messages.
- [x] P1 integration: Ollama model metadata, request assembly and task telemetry.
- [x] P1 integration: model-scaled source budgets for ranked project paths, conversation history and skill metadata.
- [x] P1 integration: token-aware execution-history compaction with canonical evidence preservation.
- [x] P1 integration: derive Ollama output-token reservation from measured prompt headroom and reject requests below the minimum safe generation budget.
- [ ] P1 verification: validate adaptive output headroom against LFM3 and other small local models with regression and synthetic large-context benchmarks.

- [x] P1 integration: Ollama `/api/show` context and parameter metadata with unknown-state fallback.
- [x] P1 integration: per-request context measurement and bounded `num_ctx`/`num_predict` when metadata is authoritative.
- [x] P1 telemetry: planning and execution context-budget events, including per-source trim/overflow reports.
- [x] P1 safety: only explicitly ephemeral, non-tool messages may be trimmed; approved project memory and active context are preserved.
- [ ] P1 verification: regression and synthetic large-context benchmarks.


## M7 / Project Intelligence Index

- [x] P2 L0 workspace inventory: total files, top-level directories and extension distribution.
- [x] P2 L1 directory hierarchy: parent relationships, recursive/direct counts, extension summaries and bounded file samples.
- [x] Incremental file fingerprints with stat-based invalidation, SHA-256 for small files, stat-only handling for large assets, deleted-file removal and atomic cache persistence.
- [x] Reuse the same bounded project inventory between planning and execution.
- [x] P2 L2 initial Python symbol index: class/function/method definitions, source lines, imports, lexical references and package-local module dependency candidates.
- [x] P2 task-aware bounded symbol summary shared with planning and execution; parse failures degrade to L0/L1 context.
- [~] P2 semantic dependency graph and cross-language symbol retrieval (Python-only initial coverage; lexical references are not resolved call graphs).
- [ ] P2 verification: synthetic repositories with 1k/10k/50k files and incremental update benchmarks.


## Studio reliability follow-up

- [x] Ground chat identity in the KardecAgent runtime and configured local Ollama model.
- [x] Answer installed local-model questions from the live Ollama model list.
- [x] Confirm task-history deletion in the Core before removing the UI record.
- [x] Delete task snapshots by stable ID, independent of the bounded recent-history listing.
- [x] Implement memory list/forget protocol responses for profile preferences and project knowledge.
- [x] Migrate project memory reads from legacy .kardecagent/project-memory.json to .kardecagent/memory.json without discarding the legacy source.
- [x] Add bounded memory-request timeout and explicit error state in Studio.
- [x] Add category filters and alert/file/approval counters to the Activity Center.
- [x] Set qwen3.5:4b as the new default while preserving custom model selections.
- [ ] Add explicit user-preference capture/approval workflow; listing and forgetting are implemented, but automatic memory extraction remains disabled.


### M2 implementation notes — independent review gate

- [x] Add a strict structured review contract with validated severity, evidence, rationale, recommendation and workspace-relative path/line provenance.
- [x] Run a separate reviewer call after deterministic verification for executions that changed the workspace; read-only/no-change executions record that code review was not applicable.
- [x] Supply the reviewer with the approved plan, changed-file inventory/diffs, validation results and bounded execution evidence rather than the implementer's completion claims.
- [x] Record review attempts and findings as durable task events.
- [x] Return actionable findings to the implementer without changing the approved plan or scope.
- [x] Bound correction/re-review to one correction cycle; unresolved findings or invalid review output block completion.
- [ ] Independent reviewer identity/model separation; current phase is role-separated but uses the same configured local model to preserve local-only inference and avoid unapproved model switching.
- [x] Final report contract.
- [~] Final independent reconciliation (journal and workspace reconciliation are implemented; packaged-runtime and real local-model validation remain).

- [x] M6 incremental: classify model context exhaustion, empty responses, truncated output and malformed tool protocols with explicit recovery strategies; persist the diagnostic and avoid blind retries.
- [x] M3/M6 incremental: bundle seven native, read-only skills with dependency-aware selection and explicit session approval.
- [ ] Verify native skill resources are present in wheel/sdist and Windows Studio packaging; verify Studio displays native entries as read-only.
- [ ] Validate failure-class recovery against real Ollama/LFM3 runs and ensure no model switch or unsafe tool retry occurs without approval.


## Native specialist Skills (incremental)
- [x] Backend/API engineering
- [x] Database engineering
- [x] DevOps and CI/CD engineering
- [x] Performance profiling and measurement discipline
- [x] Technical documentation and architecture records
- [~] Validate wheel/sdist/Windows packaging and Studio catalog rendering for all twelve native Skills.

## M2 workspace reconciliation
- [x] Compare journal file paths and after-fingerprints with a fresh workspace snapshot at report generation; reject path escapes and symlink traversal.
- [~] Parent/subtask evidence aggregation, persistence-after-restart validation, and real local-model end-to-end validation remain.


## M2/M3 — evidências compostas e retomada de relatórios
- [x] Agregar evidências das subtarefas concluídas a partir dos eventos duráveis da tarefa pai.
- [x] Bloquear conclusão quando o board e o journal divergem ou não possuem evidência correspondente.
- [x] Reabrir o relatório final pelo journal validado após reconstruir o TaskStore.
- [ ] Validar restauração de relatório com execução real e reinicialização do Studio/Core.


## M3 — handoffs tipados entre especialistas
- [x] Definir envelope imutável de handoff com papel, objetivo, etapas aprovadas, escopo declarado e evidências de dependências concluídas.
- [x] Definir contrato tipado de retorno vinculado ao mesmo handoff e à mesma subtarefa; conclusão exige evidência.
- [x] Registrar criação e retorno dos handoffs no journal da tarefa pai.
- [x] Expandir papéis para revisão de segurança, documentação e planejamento, sem conceder permissões adicionais.
- [x] Integrar visualização de handoffs e resultados no Activity Center/Studio.
- [ ] Validar handoffs e roteamento de falhas em execução local real com Ollama.


## M3 — roteamento conservador de falhas
- [x] Mapear categorias de falha para recomendações determinísticas de especialista.
- [x] Registrar recomendação no journal da tarefa pai sem reatribuir subtarefa automaticamente.
- [x] Exigir aprovação explícita para qualquer reatribuição futura; manter troca de modelo e ativação de Skills em gates separados.
- [x] Implementar fluxo de aprovação/retomada de handoff no Studio.
- [ ] Validar roteamento com falhas reais de modelos locais e ferramentas.


## M3/M4 — edição confiável de arquivo único e confirmação baseada em evidências
- [x] Resolver o arquivo-alvo de pedidos referenciais ("altere esse código") usando a última referência explícita do usuário ou o arquivo ativo no editor.
- [x] Criar plano determinístico de inspeção → edição → releitura para uma única edição de arquivo, sem depender de uma chamada de planejamento sujeita a estouro de contexto.
- [x] Manter aprovação explícita do plano antes de qualquer mutação; o caminho determinístico não concede permissões nem executa ferramentas por conta própria.
- [x] Responder perguntas de confirmação usando o resultado da tarefa e o journal, exigindo leitura posterior à mutação para confirmar edição.
- [ ] Validar o fluxo ponta a ponta no Studio com LFM3 e modelos locais pequenos, incluindo aprovação, escrita, releitura, falha de escrita e reinicialização do Core.


## M3 — visibilidade de especialistas no Activity Center
- [x] Exibir handoffs tipados registrados pelo Core com papel, objetivo, escopo declarado e status.
- [x] Exibir retorno do especialista com resumo e evidências associadas.
- [x] Exibir recomendação de roteamento de falha, categoria e razão sem permitir reatribuição automática.
- [x] Adicionar ação explícita de aprovação de reatribuição no Studio, validada contra a recomendação mais recente persistida para a subtarefa.
- [x] Retomar somente subtarefa em falha, preservando cursor e dependências concluídas; limpar resultado/evidências da tentativa anterior para não mascarar a nova execução.
- [ ] Validar fluxo ponta a ponta com reinicialização do Core, recuperação de workspace e modelos Ollama reais.
- [ ] Validar a experiência com execução real usando Ollama e modelos locais pequenos.


### M6 implementation notes — small-model deterministic file microtasks

- [x] Route explicit chat file mutations through the approval-gated task pipeline.
- [x] Compact optional execution context for deterministic single-file operations.
- [x] Prepare a literal one-line append operation from explicit user-supplied source text.
- [x] Include exact target path and source line in the approval plan.
- [x] Persist the deterministic operation and its pre-approval file fingerprint.
- [x] Apply the approved append through the root-confined atomic filesystem implementation.
- [x] Reject concurrent file changes before mutation.
- [x] Verify the exact UTF-8 file contents by reading the file back.
- [x] Record microtask, plan-step, tool and integrity evidence without model inference.
- [ ] Extend deterministic contracts to exact text replacement, bounded multi-line patches and safe file creation.
- [ ] Validate real local-model behavior in Studio with LFM3 and Qwen 3.5 4B.


## M6 / Task-aware Context Compiler

- [x] Define explicit task classes for conversation, planning, coding, debugging, testing, review and security review.
- [x] Compile deterministic source shares from explicit Core metadata; unknown metadata uses the conservative conversation policy.
- [x] Integrate task labels into planning, decomposition, execution and review requests.
- [x] Preserve system policy, latest user request, approved plan, completion criteria, tool evidence and canonical project context.
- [x] Strip internal task metadata before sending provider requests and expose compiler decisions in context telemetry.
- [ ] Calibrate task shares using real local-model benchmark outcomes before using them for adaptive model routing.

## M7 / Safe Behavioral Benchmark Engine

- [x] Add non-mutating probes for JSON structure, instruction following, tool-envelope formatting, planning decomposition and bounded context retention.
- [x] Record per-probe outcomes, latency, generated tokens, throughput and errors.
- [x] Keep tool-protocol probes format-only; never execute model-generated tools or code.
- [x] Add TTL cache keyed by model identity, optional explicit model digest, runtime version and probe definitions.
- [x] Aggregate behavioral probe outcomes as a separate per-task evaluation suite; retain no-global-score policy.
- [x] Discover the exact model digest from the Ollama manifest and include it in the cache key.
- [ ] Persist benchmark evidence across application restarts.
- [ ] Calibrate and repeat probes against installed Qwen, LFM and DeepSeek models before routing decisions consume the results.

## M8 / Evidence-based Model Recommendations

- [x] Compare models only within the same task and evaluation suite.
- [x] Require high-confidence evidence and at least five samples for both current and candidate models.
- [x] Require a minimum success rate and material correctness improvement before recommending a candidate.
- [x] Use latency only as a tie-breaker; never let speed compensate for weaker task success.
- [x] Return an advisory recommendation with explicit approval requirement; never switch models automatically.
- [ ] Connect recommendations to the Studio approval UX and persist user decisions.
- [ ] Calibrate thresholds using repeated behavioral and agentic runs on locally installed models.

## M9 / Intent-aware Safe File Editing

- [x] Extract a single literal source line without copying natural-language instructions into the file.
- [x] Recognize explicit delete/remove intents and resolve a uniquely matching line in the named file.
- [x] Resolve "remove the command just added" only from a unique recent user-supplied literal line.
- [x] Require explicit plan approval with the exact path, operation and line before mutation.
- [x] Guard edits with the approved SHA-256 fingerprint and refuse concurrent overwrites.
- [x] Preserve unrelated file content and verify the final file by exact read-back.
- [x] Reject ambiguous and duplicate line matches instead of guessing.
- [ ] Validate the new flow against real local models and Studio approval UX.

## M10 / Semantic and Structural Python Editing

- [x] Resolve one uniquely named Python function, async function, method or class through AST source ranges.
- [x] Include decorators and preserve unrelated source when removing a symbol.
- [x] Replace one top-level function/class from one user-supplied fenced Python snippet with the same symbol name.\n- [x] Insert one new top-level function/class before or after a unique AST anchor.
- [x] Require explicit plan approval, exact SHA-256 snapshot, source-span revalidation and read-back.
- [x] Parse the complete Python file before and after structural mutation.
- [x] Reject duplicate names, mismatched snippets, invalid syntax and concurrent edits.
- [ ] Add bounded block-level replace/remove operations and multi-symbol edit transactions.
- [ ] Add multi-edit transactions with one aggregate diff and approval.
- [ ] Surface structured diff previews and syntax diagnostics directly in the Studio approval UI.
- [ ] Extend structural editing to other languages through language-specific parsers, never regex-only guessing.


## M11 / Runtime Task-aware Model Routing and Diagnostics

- [x] Infer task requirements from explicit task metadata, tool schemas, image payloads and structured-output protocol markers.
- [x] Assess installed model capabilities and context headroom using provider metadata rather than model-name heuristics.
- [x] Integrate routing into planning and execution before the first model request/action.
- [x] Keep the active model when it already satisfies the task requirements and context budget.
- [x] Require explicit user approval before a capability-driven model switch; preserve the one-switch-per-task limit.
- [x] Record candidate eligibility, task signals, estimated prompt tokens, input limits, overflow, compaction and approval outcome in task events.
- [x] Show model selection, candidate comparisons and decision status in the Studio Tasks telemetry.
- [x] Surface Ollama `/api/show` template metadata as a diagnostic without conflating it with GGUF `tokenizer.chat_template` or daemon Go TEMPLATE support.
- [x] Add opt-in live Ollama checks for native tool protocol and the exact numeric line-range deletion/read-back scenario.
- [ ] Execute the opt-in checks in the user's local Ollama environment with the installed small and large models; capture model digests and actual context/template diagnostics.
- [ ] Add provider conformance suites for native tools, JSON mode, context reporting, vision payloads and error semantics.
- [ ] Feed persisted behavioral benchmark evidence into task-aware candidate ranking only after repeated task-specific samples.
- [ ] Validate end-to-end approval UX, resume behavior and model switch telemetry in the packaged Studio build.


## M12 / Recursive Execution Without Model-Switch Consent

- [x] Treat model switching as an optional optimization; a declined or unavailable switch must not cancel an otherwise permitted task.
- [x] Retry the approved plan only through the existing bounded recovery policy before decomposing further.
- [x] Split oversized multi-step subtasks into balanced, ordered child slices.
- [x] Split a single oversized step into inspect, smallest-change implementation, and verification phases.
- [x] Recursively split eligible context, output, protocol and iteration-limit failures up to depth 5 and a shared 32-child budget.
- [x] Preserve the same selected model, approved parent plan, exact file scope, specialist role and permissions for every descendant; never request or perform an implicit model switch.
- [x] Make a planning-time refusal sticky for the entire task; descendant subtasks do not prompt for the same switch again.
- [x] Revoke future switch prompts without resetting a different model that was already explicitly approved earlier in the task.
- [x] Reject model-generated subtask scopes broader than `impact_analysis.planned_paths` when approved path metadata exists.
- [x] Persist hierarchy metadata and emit recursive decomposition start/progress/completion events with child evidence.
- [x] Add regression coverage proving a declined large-model recommendation still completes through the small model's recursive child tasks.
- [ ] Validate on real Ollama models, including a task requiring more than five leaf operations and interruption/resume during nested execution.
- [ ] Surface nested task hierarchy, depth, retries, remaining decomposition budget and per-child verification in Studio Tasks.
- [ ] Extend resumability to restore the exact nested child cursor rather than replaying the parent subtask after interruption.


## M13 / Durable Nested Task Resume

- [x] Persist nested child boards recursively instead of retaining only the root board snapshot.
- [x] Preserve child execution steps, parent IDs, depth, evidence, cursors and shared decomposition-budget metadata.
- [x] Recover interrupted RUNNING nodes recursively while keeping completed descendants untouched.
- [x] Resume an existing persisted child tree before re-executing its parent objective.
- [x] Add regression tests for three-level recovery, nested serialization and hierarchy validation.
- [ ] Validate restart/resume end-to-end through the packaged Studio runtime and confirm no completed leaf is executed again.
- [ ] Add fault-injection coverage for process termination between journal append and atomic snapshot replacement.


## M14 / Capability routing and bounded Ollama protocol execution

- [x] Separate native tool-calling capability from provider-side JSON-schema output mode; a supplied tool schema must not create a redundant structured-output requirement.
- [x] Keep explicit response_format / standalone JSON-schema tasks strict.
- [x] Preserve the selected provider/model identity on request exceptions, including when a user-approved switch occurs during the request.
- [x] Apply one wall-clock deadline to native tool calling and all same-model protocol fallback attempts.
- [x] Add regression tests for tool-capable Ollama models with structured_output=unknown and for shared fallback deadlines.
- [ ] Validate full Python suite and Studio CI on the final SHA.
- [ ] Run Ollama behavioral tests against installed small models (including qwen2.5-coder:3b and lfm3:latest) and capture actual provider/model identity, request duration and protocol outcome.
- [ ] Review whether unknown capability cases need a bounded behavioral probe for tasks that explicitly require JSON Schema output.


## M15 / Complex single-file work must remain decomposable

- [x] Distinguish a generic one-file approval plan from a prepared deterministic microtask.
- [x] Keep compact single-file context while allowing complex tasks to enter the decomposer.
- [x] Add adaptive complexity signals for calculator/application creation in a single file.
- [x] Force decomposition for multi-step calculator creation even when the approved target is one file.
- [x] Preserve the deterministic path for literal append/remove and other fully prepared operations.
- [ ] Validate regression suite and Studio CI on the final SHA.
- [ ] Validate with Ollama small model: create a calculator in `loucura.py`, decompose after protocol failure, execute inspect/implement/verify and read back the file.

## Tucano architecture research — roadmap proposal (planning only)

Reference analysis: `docs/TUCANO_ARCHITECTURE_RESEARCH.md`.

**Hard invariants:** 100% of agent inference and intelligence runs on locally configured models. All agents, coordination and tool dispatch remain inside KardecAgent. No cloud LLM, external inference API, hosted gateway, subscription-backed harness, remote model fallback, MCP integration or connection to external agent runtimes. Future internet research uses KardecAgent-owned tools; websites and repositories provide information, not agents or AI inference.

This section records future work only. It does not mark unimplemented capabilities as complete and does not authorize implementation by itself.

### M2 — finish reliable single-task lifecycle first
- [x] Independent reviewer phase with structured findings (role-separated call using the configured local model).
- [x] Reviewer-to-executor feedback and bounded repair within approved scope (one correction/re-review cycle).
- [x] Final verification of every acceptance criterion (each criterion requires recorded evidence and reconciliation gates completion).
- [x] Evidence-backed final report (versioned report assembled from the durable task journal).
- [ ] Regression suite for repeated inspection/tool calls, failed validation, replanning and model-switch loops.

### M3 — coordinated specialist agents
- [~] Define one canonical shared task-context contract derived from existing task, plan, event and subtask records (immutable reviewer snapshot exists; adoption by every specialist remains).
- [x] Define typed delegation records linked to parent task and approved plan steps.
- [~] Add explicit role responsibilities, deliverable schemas and workflow permissions (typed reviewer/security/documentation/planning roles exist; complete role prompts and coverage remain).
- [~] Implement bounded handoff/return lifecycle with typed, evidence-linked returns and durable parent-journal events; requester identity, depth/cycle controls and cancellation propagation remain.
- [x] Route failures to eligible specialists without expanding approved scope (recommendation is deterministic; reassignment requires explicit approval).
- [x] Share evidence and context by stable references; avoid duplicated mutable task state.
- [~] Add unified parent/child/agent trace correlation (parent journal and subtask/handoff provenance exist; full per-role correlation remains).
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
- [~] Agent roster, roles, delegation tree and handoff visualization (handoffs and specialist outcomes are visible; full roster/delegation tree remains).
- [ ] Approval queue with exact operation, arguments and impact.
- [~] Unified timeline for agent/model/tool/approval/review events (Activity Center has event categories, counters, handoffs and review-related visibility; full per-role timeline remains).
- [ ] Per-agent measured token, duration, RAM/VRAM/CPU and tool metrics; mark unavailable metrics honestly.
- [ ] Global pause and per-task/per-agent cancellation.
- [ ] Resource-aware concurrency based on actual local hardware headroom.

### Architectural decision
- [x] Tucano is a reference for patterns and design study only; no Tucano subsystem/framework is adopted.
- [x] Preserve KardecAgent Core, IDE, task model, Skills, model client and single-source-of-truth architecture.
- [x] Local-only inference is a hard invariant for planning, routing, delegation, coding, review, memory and summarization.
- [x] Roles, Skills, external tool descriptions and tool outputs cannot grant permissions or override policy.
- [x] No MCP integration or external agent-runtime connections; all agents are managed locally by KardecAgent.

## Studio: análise e dados

- [x] Executar o arquivo alterado e devolver o erro ao modelo (com aprovação)
- [x] Navegador SQLite somente leitura e ferramentas de banco para o agente
- [x] Painel do projeto (linguagens, comandos, Git, tarefas)
- [x] Checagem de sintaxe de JavaScript, Go, PHP e Ruby; comandos de Go, Rust, Java e .NET
- [x] 60 novas skills nativas e seleção que envia só as relevantes
- [x] Catálogo de aplicativos MCP com conexão persistente e teste de conexão (GitHub, Obscura, apps)
