# Local model response recovery

KardecAgent treats an HTTP 200 response as transport success, not proof that a model produced a usable answer.

## Empty responses

- The Ollama client rejects empty assistant content with the configured model and provider completion reason in the error.
- When constrained JSON mode returns an empty response, the client retries once without the provider-side JSON format constraint. The original system prompt still requires the structured plan.
- When native tool calling returns neither a tool call nor assistant content, the client retries through the existing JSON action protocol. This does not change the configured model.

## Execution safety

- Empty planning output is recorded as a provider/planning error. It is not mislabeled as malformed JSON and is not converted into an invented plan.
- The executor still validates every JSON tool action against its schema, active plan step, approved scope, and filesystem verification requirements.
- No model is silently substituted. Any escalation to another installed model remains subject to the existing explicit user-approval flow.

## Truncated conversational answers

When Ollama reports that generation ended because of the output length limit, Studio requests one continuation and joins it to the partial answer. If the continuation is also truncated or empty, Studio reports an explicit failure rather than presenting a knowingly incomplete answer as complete.

## Model compatibility

These fallbacks improve protocol tolerance; they do not claim that every local model can reliably plan, reason, or use tools. Capability claims must be based on observed outcomes and provider metadata. A model that repeatedly fails a required protocol should be marked as unsupported for that capability and surfaced to the user with an approval-gated alternative.
