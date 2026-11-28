# Native tool calling

## Execution flow

The executor now prefers provider-native function calling when the configured client exposes `chat_with_tools`. It builds function declarations from the same `TOOL_SCHEMAS` and `STEP_REQUIRED_TOOLS` used by the internal validator, so the model-facing interface and executor validation share one source of truth.

- Ollama receives the native `tools` array through `/api/chat` and returns `message.tool_calls`.
- OpenAI-compatible local servers receive `tools` plus `tool_choice: auto` through `/chat/completions` and return `message.tool_calls`.
- Native calls are normalized into the existing internal action envelope, then pass through the unchanged `parse_tool_call`, plan-step checks, workspace scope checks, approval gates, filesystem integrity snapshots, and read-back verification.
- If a provider explicitly rejects tool declarations as unsupported (HTTP 400/422 mentioning tools), the adapter falls back to the constrained JSON protocol introduced in PR #59.
- The executor also retains compatibility with clients that only implement `chat`; they continue using the JSON protocol.

## Safety properties

Native function calling does not execute tools inside the provider. It only structures the model's requested action. KardecAgent remains responsible for validating the function name and arguments, ensuring the action belongs to the active approved plan step, enforcing workspace boundaries, and performing the actual operation.

All mutating actions still require `plan_step`. Git mutations retain their separate explicit user approval. The first native function call is normalized and validated exactly like a JSON-protocol action; malformed or unknown calls are rejected.

## Validation

Focused tests cover schema parity with registered tools, required plan-step declarations, native response normalization for both adapters, and an AgentLoop file replacement using the native interface.

Run:

```bash
pytest -q tests/test_executor.py tests/test_native_tool_calling.py tests/test_tool_json_mode.py
```

Provider/model support varies. If native tools are unavailable, the JSON compatibility path remains active. Runtime behavior should be confirmed against the actual Ollama version and selected model.