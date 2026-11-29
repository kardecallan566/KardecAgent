# Efficient Project Context for Small Local Models

**Status:** architecture and implementation guidance; incremental implementation only.  
**Scope:** local models with limited reasoning capacity and/or practical context budgets, including 1.5B–7B coding models.  
**Hard constraints:** inference remains 100% local; no external agent connections, MCP, hosted inference or cloud fallback.

## 1. Problem statement

A model's advertised context window is not the same as its effective working capacity. Qwen2.5-Coder-3B-Instruct is documented with a 32,768-token context window, but that does not mean a 3B model can reliably reason over a 32K-token prompt containing an entire large repository, long chat history, many tool schemas and several unrelated files.

The architecture must not ask a small model to memorize a project. KardecAgent should maintain the global project view deterministically and deliver only the evidence needed for the current decision.

## 2. Principles

1. **Index broadly, prompt narrowly.** The Core may inspect workspace metadata, but only a bounded, task-relevant slice is sent to the model.
2. **The repository is the source of truth.** Model summaries are caches with provenance, not replacements for files or execution evidence.
3. **Just-in-time retrieval.** Read file contents only when a task step needs them. Use native list/search/read tools to retrieve omitted files.
4. **Bound every context source.** Project map, conversation history, Skills, tool output, diffs and memory each have explicit budgets.
5. **Deterministic before generative.** File ranking, dependency discovery, symbol indexing, token accounting and truncation decisions should not require another model call.
6. **No hidden authority.** Context selection and model capability metadata never grant tools, expand approved scopes or authorize model switching.
7. **Graceful degradation.** If indexing fails, fall back to a small path snapshot and disclose reduced context; do not send the whole project as a workaround.

## 3. Context pipeline

### Stage A — workspace inventory

Build a metadata-only inventory of the complete workspace:

- total file count and top-level directories;
- extension/language distribution;
- important root manifests and entry points;
- task-relevant path ranking;
- generated, dependency and internal-state exclusions;
- truncation metadata.

The inventory is a compact map, not a content dump. Omitted paths remain discoverable with native tools. The first implementation adds the project_inventory function and uses a bounded relevance-ranked path list for planning and decomposition.

### Stage B — hierarchical project map

Evolve the inventory into levels:

- **L0:** project identity, stack, module map, key entry points, total size and active task scope;
- **L1:** directory/module summaries, public interfaces, dependency edges and relevant tests;
- **L2:** exact file sections, symbols, definitions and call sites fetched for the active step.

The model receives L0 by default, selected L1 summaries when useful, and L2 evidence only on demand. Indexes must be incremental and invalidated by file fingerprints, Git changes or watcher events.

### Stage C — task-aware retrieval

Rank candidate files using deterministic signals:

- exact task terms in paths and symbols;
- imports/dependency relationships;
- entry points and public interfaces;
- tests covering the affected module;
- recent changes and current Git diff;
- approved subtask path scope.

Do not rely only on filename matching. Future symbol-aware retrieval should use an incremental parser/index and return bounded code regions with file/line provenance. A selected file must not automatically imply that its entire contents belong in the prompt.

### Stage D — context assembly and budget

Use an explicit per-request budget with separate reservations for:

- system policy and tool protocol;
- approved plan and active step;
- current task and relevant conversation turns;
- project map and retrieved evidence;
- Skills explicitly approved for this task;
- recent tool results and verification evidence;
- model output reserve and safety margin.

The budget must be based on tokenizer counts when the runtime exposes a compatible tokenizer. Otherwise use a conservative, documented estimator and mark it as estimated. Never claim exact token usage from character counts.

Model metadata should eventually include declared context window, parameter count (when provider metadata supplies it), tool-calling support, tokenizer identity and measured capabilities. Unknown metadata remains unknown; do not infer capabilities from a model name alone.

A small-model profile should use a conservative working budget even if the model advertises a larger context window. The effective budget is configurable and benchmarked, not hardcoded to one model family. Reserve enough output tokens for structured responses and verification.

### Stage E — compact memory and history

- Keep canonical task state, approved plans and event journal outside the prompt.
- Include only the active task, current step, concise handoff and relevant recent turns.
- Summarize older history into factual, source-linked notes; summaries are derived and replaceable.
- Store file path, content fingerprint, line range and source event with retrieved evidence.
- Invalidate summaries when source fingerprints change.
- Never promote unverified model guesses into project memory.

## 4. Small-model execution strategy

- Prefer one atomic objective per execution step and small, explicit file scopes.
- Separate inspection, analysis, implementation and validation; do not combine broad reasoning and mutation into one step.
- Keep tool schemas and result payloads concise, typed and predictable.
- Return search results as bounded matches with path/line/snippet, not whole-file dumps.
- Return command output as bounded excerpts plus exit status, timeout and truncation metadata.
- Persist progress after each verified step so a context reset can resume from evidence rather than replay the conversation.
- Use deterministic checks for formatting, syntax, types, tests, dependency graphs and changed-file scope.
- Escalation to another local model remains approval-gated. A small model must never silently fall back to remote inference.
- Parallelism is not a default remedy for a small model: concurrency must also respect local RAM/VRAM and inference throughput.

## 5. Failure modes to prevent

| Failure | Core-level mitigation |
|---|---|
| Model sees only the first N alphabetic files | Relevance-ranked inventory plus full-workspace native search |
| Important files omitted by path ranking | Dependency/symbol retrieval and explicit evidence requests |
| Prompt exceeds context window | Token budget, output reserve, safe trimming and retry with a smaller evidence slice |
| Prompt fits but reasoning degrades | Conservative small-model working budget and atomic steps |
| Long chat dominates the request | External task journal, compact summaries and active-turn selection |
| Huge file/tool output overwhelms context | Line-range reads, snippets, pagination and output caps |
| Stale project summary misleads the model | Content fingerprints and invalidation |
| Model invents missing project details | Evidence requirements and read-before-claim checks |
| Small model loops on malformed plans/tool calls | Strict schemas, bounded repair, deterministic validation and stop conditions |
| More agents exhaust local resources | Resource-aware scheduling; sequential fallback |

## 6. Metrics and evaluation

Track measured values where available:

- prompt and completion tokens, including whether counts are exact or estimated;
- context budget allocated/used and truncation reason;
- number of files indexed, selected, read and changed;
- retrieval precision (relevant files selected) and recall (relevant files discoverable);
- duplicate reads/tool calls;
- malformed plan/tool-call rate;
- task success, verification pass rate and repair attempts;
- time-to-first-token, inference duration and model-load time;
- process RAM, GPU VRAM and concurrency.

Benchmark the same task suite with small local models and larger local models. Include synthetic repositories at 100, 1,000, 10,000 and 50,000 files, plus realistic multi-module projects. Measure correctness and resource use, not just prompt size.

## 7. Delivery sequence

1. **P0 — bounded project inventory:** full file count and extension map, relevance-ranked bounded path list, explicit truncation, planning/decomposition integration.
2. **P1 — context budget manager:** provider/tokenizer metadata, output reserve, per-source budgets, conservative small-model profile, safe trimming.
3. **P2 — hierarchical incremental index:** directory/module summaries, content fingerprints and invalidation.
4. **P3 — symbol-aware retrieval:** definitions, references, imports, tests and bounded line-range evidence.
5. **P4 — memory/history compaction:** source-linked summaries and context checkpoints.
6. **P5 — benchmark and adaptive execution:** quality/latency/resource evaluation, task sizing and resource-aware scheduling.

Each stage requires unit tests, synthetic large-repository tests and regression coverage for existing project discovery. No stage is complete merely because a prompt says “use less context”.

## 8. Reference: Qwen2.5-Coder-3B

The official Qwen2.5-Coder-3B-Instruct model card documents 3.09B parameters and a 32,768-token context window. This is a maximum model capability, not a recommendation to fill the entire window with repository contents. The model's license and deployment details must be checked for the exact artifact selected by the user.

References:
- [Qwen2.5-Coder-3B-Instruct model card](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct)
- [Qwen2.5-Coder family announcement and model-size comparison](https://qwenlm.github.io/blog/qwen2.5-coder-family/)
- [Qwen2.5-Coder technical report](https://arxiv.org/abs/2409.12186)


## 9. P1 implementation baseline

The first P1 increment introduces a provider-independent ContextBudgetManager. It accepts explicit context-window and parameter-count metadata, reserves output capacity and a safety margin, and distinguishes tokenizer-exact counts from conservative estimates. It does not infer model size or context length from a model tag.

The safe-trimming primitive removes only messages explicitly marked as ephemeral. System policy, the latest user instruction, tool results and unmarked plan/evidence messages are preserved. If canonical context alone exceeds the budget, the manager reports overflow rather than silently deleting authoritative information.

This increment is a foundation, not completion of P1. The next integration step is to connect Ollama's explicit /api/show metadata and actual request assembly, mark only replaceable history summaries as ephemeral, and surface budget/overflow telemetry in task events. Hard prompt truncation remains disabled until each context source has a clear ownership and preservation contract.


## 10. P1 Ollama integration

The Ollama client now reads explicit `/api/show` metadata once per client and caches the resulting context profile. Context length is accepted only from positive integer `model_info.*.context_length` fields; parameter count is parsed only from Ollama's explicit `details.parameter_size`. Model tags are never used to guess either value.

Every `/api/chat` request is measured by the ContextBudgetManager. The client applies the computed `num_ctx` only when an authoritative model context limit is available, and caps `num_predict` to the reserved output budget. When metadata is unavailable, it leaves Ollama's runtime context setting untouched and reports the unknown profile rather than increasing memory allocation speculatively.

Only messages explicitly marked `kardecagent_ephemeral` may be removed. The marker is stripped before sending the request. System policy, tool messages, tool-call turns, the latest user request and unmarked conversation/evidence remain intact. If preserved content still exceeds the budget, the client reports overflow; it does not silently truncate canonical content.

The client attaches `_kardecagent_context_budget` telemetry to its response. Planning and execution record this as `context_budget_measured` task events, including count quality, context limit, input/output reserve, safety margin, overflow and removed optional-message indexes. Token counts remain estimates until a compatible tokenizer is supplied.


## 11. P1 source-specific context budgets

Ollama request preparation now recognizes the structured project context produced by the AgentLoop and applies independent budgets before measuring the final prompt:

| Source | Configured cap | Policy |
|---|---:|---|
| project_files | 1,200 estimated/exact tokens | Keep the relevance-ranked prefix |
| conversation_history | 900 estimated/exact tokens | Remove oldest entries first; preserve the newest entry |
| available_skills | 400 estimated/exact tokens | Keep the catalog-order metadata prefix; never load skill instructions |
| project_memory | 1,000 estimated/exact tokens | Preserve approved memory; report overflow |
| project_brief | 1,000 estimated/exact tokens | Preserve delivery requirements and quality gates; report overflow |
| project_map | 900 estimated/exact tokens | Preserve full-workspace inventory metadata; report overflow |
| active_editor | 1,200 estimated/exact tokens | Preserve the user's active editor context; report overflow |

The first three sources are bounded because they are optional/retrievable context: omitted paths remain discoverable with native tools, conversation history keeps its newest entry, and skill metadata is only a discovery aid. The remaining sources are protected because they contain approved project facts, delivery constraints, workspace-wide counts or active user context. Their source-budget overages are surfaced rather than silently truncated.

The three optional-source caps are further scaled to the model-specific input limit: project_files receives at most 25%, conversation_history at most 20%, and available_skills at most 10%. The effective limit is the smaller of the configured cap and its input-limit share, so the optional sources cannot consume the entire prompt budget on a short-context model.

Each request reports per-source configured/effective budget, input-limit share, before/after count, removed item count, trim policy, count quality and remaining overflow in source_budget_reports. Counts use a compatible tokenizer when configured; otherwise they are explicitly marked estimated. Source trimming occurs before the overall context budget is measured, and the existing ephemeral-message rule remains a separate final safety layer.

This increment is not yet full execution-history compaction. The executor's older-turn evidence compaction still needs a token-aware policy and regression tests proving that canonical tool results, active plan state, system policy and the latest user instruction remain available.


## 12. P1 token-aware execution-history compaction

The executor now marks only plain, older assistant/user conversation turns as optional execution history. It does not mark system policy, the initial task contract, the latest user instruction, tool/function messages, tool-call turns, structured tool results, or explicitly canonical messages.

When the conversation exceeds the existing message-count compaction threshold, the executor still creates a bounded evidence summary from the task journal. That summary is explicitly canonical. It carries approved plan progress and recent tool/verification evidence and is protected from optional-history trimming.

The Ollama context manager removes marked optional turns only when the measured prompt exceeds the model-specific input budget. It reports each removed message index and source. Internal retention markers are stripped before the request reaches Ollama. If canonical evidence alone exceeds the budget, the request reports overflow instead of deleting the evidence.

This makes execution history compaction token-aware at the final provider boundary while keeping the task journal as the source of truth. It does not summarize or rewrite tool results into model-authored facts.


## 13. P2 incremental hierarchical project index

The project inventory now uses a rebuildable metadata-only index stored under the workspace's internal .kardecagent directory. L0 reports total files, top-level directories and extension distribution. L1 reports a bounded directory hierarchy with parent relationships, recursive/direct file counts, dominant extensions and a small file sample.

Each file record stores a size/stat signature and a fingerprint status. Files up to 2 MiB receive a SHA-256 fingerprint; larger assets use a stat-only fingerprint to avoid spending excessive time hashing large binaries. On later scans, unchanged files reuse their prior fingerprint state; new or changed small files are hashed, and deleted paths are removed. The index is written atomically and cache-write failures do not block agent execution. Generated, dependency and internal state directories remain excluded.

The task-aware inventory selects its bounded path sample from the indexed file records. The AgentLoop passes this inventory to the executor, which reuses it instead of building a separate 500-path snapshot. This reduces duplicate scans and keeps planning/execution context consistent.

The index is an optimization and navigation aid, not the source of truth. It does not yet extract symbols, imports, call graphs or semantic references. Files must still be read through the native tools before the agent relies on exact source contents. File fingerprints are invalidated by size, modification-time and change-time metadata; environments that preserve all these metadata fields while changing file contents may require a forced rebuild.


## 14. P2 L2 static symbol index — first parser

The first L2 increment adds an incremental Python symbol index using the standard-library AST parser. It extracts class/function/method definitions with qualified names and source line ranges, import declarations, lexical name/attribute references and candidate package-local module dependencies. The parser never imports or executes project code, and no source text is stored in the cache.

The cache lives separately at `.kardecagent/symbol-index.json`. Supported files up to 512 KiB are fingerprinted with SHA-256; unchanged files reuse their parsed metadata, while changed/new files are parsed again and deleted paths are removed. Larger Python files are skipped before reading and tracked with a size/mtime/ctime signature so they do not cause large memory spikes. Syntax errors, unreadable encodings and oversized files are reported per file and do not stop indexing other modules. Cache writes are atomic and non-blocking for task execution.

The AgentLoop builds a task-ranked, bounded summary (up to 24 symbols plus bounded lexical references) once per task and shares it with planning and execution. The task journal records indexed/reused/changed/removed counts, parse errors, cache persistence and truncation. If indexing fails, the task continues with the L0/L1 inventory and records the failure.

**Coverage boundary:** this first parser supports Python `.py` and `.pyi` files only. Import dependencies are static candidates, not a complete semantic graph; lexical references are not resolved call sites and do not prove runtime calls. Other languages remain discoverable through existing file/search tools until parser support is added and benchmarked. Exact implementation details must still be confirmed by reading the referenced source lines through native project tools.
