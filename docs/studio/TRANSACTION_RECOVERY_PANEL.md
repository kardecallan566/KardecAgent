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

## Multi-file change review

The task execution view provides a searchable review list for recorded file
changes. It summarizes the number of change records, verified records, and
records whose diff is unavailable. Users can search by relative path,
operation, or change kind and filter by verification state or diff
availability.

Each matching record retains its event timestamp, change kind, line counts,
operation, plan/subtask metadata, bounded diff preview, and SHA-256
fingerprints. The diff is evidence for inspection only: opening or filtering
it does not approve a plan, write a file, restore a snapshot, or resolve a
transaction conflict. Restore remains a separate preview action and still
requires the existing approval and fingerprint checks.

The list is bounded to the most recent 50 matching event groups. A no-results
message is shown when the current search and filters exclude all recorded
changes; this must not be interpreted as proof that no other changes exist
outside the retained runtime event history.
