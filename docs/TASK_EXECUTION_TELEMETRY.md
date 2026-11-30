# Task execution telemetry

The Studio Tasks and Activity views expose measurements collected by the Python executor. The UI is intentionally conservative: missing provider usage is shown as unavailable rather than estimated.

## Collected measurements

- **Model calls and latency:** each request/response event records executor wall-clock duration, selected model, and provider-reported duration when available.
- **Token usage:** OpenAI-compatible responses use `usage.prompt_tokens`, `usage.completion_tokens`, and `usage.total_tokens`. Ollama responses use `prompt_eval_count` and `eval_count`. Unknown usage remains `null`; the agent does not approximate tokens from character counts.
- **Tool execution:** successful and failed tool calls record elapsed wall-clock time. Successful calls also record UTF-8 output byte size.
- **CPU time:** `time.process_time()` is sampled relative to the start of the executor loop. This is process CPU time, not wall-clock time.
- **Process memory:** Windows reports the process working set when the OS API is available. POSIX platforms report the process peak RSS exposed by `resource.getrusage`; this is a process high-water mark, not task-exclusive memory.
- **Subtasks:** model and tool telemetry events are propagated to the parent task with the subtask identifier so the Studio view can include parallel execution.

## Deliberate limitations

- Energy consumption is not measured. No watt-hour estimate is displayed.
- Monetary cost is not calculated because provider pricing is not configured as a trusted, versioned source.
- Token usage is not fabricated when a provider omits usage metadata.
- The Studio aggregates the recent event buffer (up to 250 events); these values are session-visible telemetry, not a permanent billing ledger.
- Memory labels distinguish Windows working set from POSIX peak RSS to avoid presenting different operating-system measurements as equivalent.

## Validation

Unit tests cover OpenAI-compatible and Ollama usage normalization, missing usage, process metric labeling, and telemetry fields emitted by an executor run.


## Activity Center filters

The Activity Center supports category filters for model requests/context budgeting, tools and commands, file/resource operations, task orchestration, and alerts/errors. Summary counters for alerts, file/resource events and approvals are derived from the event buffer. These counts describe observed events only; they do not imply that every file operation or approval was captured outside the current runtime session.
