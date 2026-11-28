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
