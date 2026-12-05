# Approval-gated multi-file edit transactions

## Scope

A deterministic plan may request a coordinated replacement of 2–20 existing UTF-8 files using `batch_write_files`. Each entry carries:

- workspace-relative `path`;
- exact `original_content` captured during inspection;
- complete replacement `content`;
- SHA-256 of the original UTF-8 bytes.

The plan parser verifies the original-content digest, exact entry shape, unique paths, and file-count bounds. The approval review renders a per-file unified diff from the exact before/after text. Execution never asks the model to reconstruct the approved edits.

## Commit and recovery behavior

The filesystem transaction validates every path and fingerprint before staging. It stages every replacement in its destination directory, rechecks source fingerprints immediately before each replacement, commits with atomic per-file replacement, and verifies every file by reading it back.

If a later replacement or read-back fails, already committed files are restored from their original bytes, but only if the current target still contains the transaction's own bytes. If an external writer changed a target after commit, rollback preserves that external edit and reports an incomplete rollback rather than overwriting it.

This is a recoverable multi-file transaction, not a filesystem-wide atomic commit: a process crash or power loss between individual replacements can still leave a partially committed set. Rollback only restores a target when it still contains the transaction's own committed bytes; if an external writer changed it, that external edit is preserved and rollback reports a conflict. The implementation does not claim cross-file crash atomicity. A later iteration can add a durable journal and startup recovery.

## Safety

- One existing-plan approval authorizes the exact complete operation.
- No automatic model switching or cloud fallback is introduced.
- Paths remain confined to the project root; symlinks and traversal are rejected.
- All snapshots are revalidated before writes.
- Exact read-back evidence is required for success.
