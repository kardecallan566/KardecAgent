# Ollama local service recovery

## Behavior

- Recovery is attempted only after an HTTP connection-refused/connect failure.
- Automatic process startup is restricted to localhost endpoints; remote Ollama URLs are never started locally.
- The manager resolves `ollama` from PATH and starts `ollama serve` detached on Windows (and with normal subprocess semantics elsewhere).
- Startup is bounded by a readiness deadline and checks `/api/tags` before retrying the original request exactly once.
- A missing executable, early process exit, or readiness timeout produces an actionable error instead of an automatic retry loop.
- A successful request resets the per-client recovery guard, so a later service shutdown can be recovered independently.
- Both chat and native tool calls use the same OllamaClient request path. Model inventory and metadata API calls use it as well.

## Safety and authority boundaries

- No package installation, download, privilege escalation, or system service registration occurs.
- Only the local Ollama daemon is started; the configured model is not silently changed.
- The original request payload, model, context, and tool schema are preserved on retry.
- The recovery manager does not own task execution, task state, or retry policy.

## Model-change refusal

The existing routing contract requires explicit approval before switching. A refusal keeps the configured primary model selected; the refusal is persisted across subtasks. This PR deliberately does not treat refusal as consent or silently switch providers. A separate execution-policy change must ensure that work rejected for model escalation is decomposed into smaller authorized-model steps and verified, rather than marked complete or abandoned. That behavior remains an explicit follow-up acceptance criterion.
