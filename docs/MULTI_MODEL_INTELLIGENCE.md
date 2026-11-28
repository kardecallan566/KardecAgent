# Multi-Model Intelligence

The capability catalog inventories model clients and proposes a model for each
logical subtask using deterministic matching against explicitly declared
provider metadata.

## Capability metadata

Clients may expose a `model_capabilities` or `capabilities` dictionary with:
- `strengths`: coding, reasoning, testing, review, documentation, vision
- `context_window`: positive integer
- `tool_calling`: boolean
- `reasoning_level`: basic, standard, advanced, expert
- `latency_tier`: fast, balanced, slow

Missing or invalid values remain unknown. Ollama clients expose context length,
tool support, and vision support from their `/api/show` metadata. The catalog
does not infer coding or reasoning capability from a model name or claim that
a model supports tools/context sizes without provider evidence. Provider
inventories are refreshed before recommendations when a discovery callback is
configured.

## Routing and safety

The orchestrator records a recommendation for each subtask in the task journal.
When a recommendation selects a model other than the configured primary, the
orchestrator asks the existing explicit model-switch approval callback before
the subtask starts. Approval creates a subtask-scoped client wrapper with the
selected model first and the remaining configured clients as consent-gated
fallbacks. Rejection, a missing callback, or an unavailable model keeps the
primary client. A future fallback also uses the same approval callback.
Recommendations carry `requires_approval=true`; the recommendation itself is
never treated as authorization. Independent subtasks may execute concurrently
under the existing dependency and non-overlapping file-scope constraints.

## Validation

Unit tests cover metadata normalization, capability matching, unknown metadata,
unavailable clients, and invalid provider declarations.
