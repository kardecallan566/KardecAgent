# Reliable file-edit execution

## Failure mode addressed

The executor already exposed real filesystem actions, but local model adapters sent ordinary unconstrained chat requests during tool execution. Small local models could ignore the prompt's JSON-only instruction and answer with prose or a Markdown code block. The strict tool parser correctly rejected those responses, after which the multi-model escalation path could repeatedly switch models without ever changing the workspace.

## Changes

- Tool-execution system prompts now carry the explicit `KARDECAGENT_TOOL_JSON` marker.
- The Ollama adapter enables native `format: "json"` only when that marker is present.
- The OpenAI-compatible local adapter enables `response_format: {"type": "json_object"}` only for marked tool-execution requests.
- Ordinary chat, health checks, and other non-tool requests retain their existing response behavior.
- A task may request at most one model escalation for `invalid_tool_protocol`; a second failure is journaled and stops safely rather than cycling through models.
- Regression coverage exercises a complete existing-file replacement through `AgentLoop`: read original file, write the replacement, read it back, complete the approved step, and finish with evidence.
- Adapter tests verify that constrained JSON mode is scoped to tool execution.

## Validation boundaries

JSON mode constrains the response to valid JSON; it does not guarantee that the model chooses a valid tool or supplies correct arguments. The executor still validates the schema, checks the approved plan step and workspace scope, verifies writes by reading files back, and records integrity fingerprints. If a model still fails after the single approved escalation, the task stops with a protocol failure instead of claiming success.

Run the focused regression suite with:

```bash
pytest -q tests/test_executor.py tests/test_tool_json_mode.py
```

## Deterministic microtasks for small local models

The approved-plan path now recognizes a narrowly defined operation when the user supplies one literal source line for an existing, explicitly named file (for example, adding `print("kardec")` to `loucura.py`).

- The Core prepares the operation from the user's literal text and fingerprints the target file before presenting the plan.
- The approval screen includes the exact line, target path and append operation. No write occurs before approval.
- After approval, the Core uses the existing root-confined `ProjectFilesystem` atomic append and read-back verification directly. The model is not asked to produce a tool call or an execution plan for this mechanical operation.
- The approved fingerprint is checked again immediately before mutation. A concurrent file change causes a safe failure instead of overwriting newer content.
- The task journal records the microtask, plan-step evidence, tool result, before/after integrity fingerprints and exact read-back verification.
- The inserted code is never executed as part of the append operation.
- The operation metadata is persisted with the approved plan so task resume does not need to reinterpret the user's instruction.

This is intentionally a narrow fast path: one existing file, one literal single-line append, explicit plan approval. Multi-line code, ambiguous placement, file creation, replacement, multiple files and complex edits remain on the normal approved-plan executor until their own deterministic contracts and tests exist.
