# Studio transaction recovery panel

The Approvals sidebar includes an **Integridade das transações** section for the
active workspace. The Studio requests the bounded
`files.transaction.recovery.status` command when the runtime becomes available.

The Core validates that the requested project root matches the active runtime,
initializes the workspace filesystem, and therefore runs the durable journal's
normal fail-closed recovery procedure. The response contains only unresolved
transaction identifiers, relative paths, and conflict status; it never sends
file contents or backup bytes to the UI.

When recovery can safely restore interrupted replacements, the journal is
cleaned up and the UI reports no pending conflicts. If a target contains
external content that matches neither the original nor the intended
replacement, that content is preserved and the journal remains available.
The UI lists affected paths and makes no automatic overwrite, discard, or
conflict-resolution decision. Recovery data remains on disk for explicit
future inspection and resolution tooling.

A status-query error is displayed separately from a clean result. The Studio
must not interpret an unavailable status as proof that the workspace has no
pending recovery.
