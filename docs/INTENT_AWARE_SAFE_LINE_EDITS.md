# Intent-aware safe line edits

## Problem

Natural-language file requests contain both intent and source text. Treating every word after a marker such as "linha", "comando" or "código" as literal content can append the explanation itself. Deletion requests also need an exact target line; a model-generated plan is not a substitute for resolving what should be removed.

## Deterministic operation boundary

The one-file microtask path now supports:
- **Append one literal line:** extract one unambiguous source expression from the request, rather than copying the surrounding prose.
- **Remove one literal line:** match the requested source text against the current file and prepare removal only when exactly one existing line matches.
- **Contextual removal:** a phrase such as "apague o comando que acabamos de adicionar" may resolve against a recent user message only when that message contains one exact source line that still occurs uniquely in the named file.

The fast path deliberately declines multiline snippets, ambiguous source expressions, duplicate matching lines, missing targets and uncertain references. Those requests return to the normal planning path or require clarification; the Core must not guess.

## Approval and integrity

- The approval plan names the file, operation and exact source line.
- No mutation occurs before the existing explicit plan-approval callback accepts the plan.
- The prepared SHA-256 fingerprint is checked before mutation.
- A changed file is never overwritten to force the operation through. A concurrent edit causes a safe failure, unless the requested final state is already satisfied without another write.
- Removal deletes exactly one complete line, preserving all unrelated bytes and line endings.
- Every operation is read back from disk and compared byte-for-byte with the expected final content before task completion is recorded.
- Inserted or removed code is not executed by the microtask.

## Regression coverage

The tests cover the user's reported natural-language append, exact line removal, contextual reference to the previously added command, duplicate-line ambiguity, approval rejection, concurrent edits and read-back verification.
