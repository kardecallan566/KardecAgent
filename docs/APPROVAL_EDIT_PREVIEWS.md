# Approval-gated edit previews

## Behavior

Deterministic file-edit plans now include a textual preview of the exact affected source carried by the approved operation:

- Python symbol replacement shows the original and replacement spans.
- Python symbol removal shows the exact removed span.
- Python symbol insertion shows the inserted block and its AST anchor/position.
- Literal line append/removal shows the exact line-level change.

The preview is deliberately labeled as the affected excerpt, not as a complete-file diff. It is rendered from the immutable operation payload already attached to the plan, so it does not ask the model to reconstruct or summarize the patch.

## Safety

The preview is informational and does not change execution authority. The existing explicit approval, SHA-256 snapshot check, AST/source-span revalidation, syntax checks, and readback validation remain required. A preview never applies a change, and approval remains bound to the exact deterministic operation.
