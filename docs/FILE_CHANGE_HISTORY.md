# File change history and diffs

The executor emits a `file_change` task event whenever an audited filesystem mutation records an integrity snapshot.

Each event contains a `files` array. Each file entry includes:

- `path`, `operation`, and `status` (`verified` after the mutation's existing disk/read-back verification path succeeds).
- `change_kind`: `created`, `modified`, or `deleted`.
- Before/after SHA-256 fingerprints.
- Added/removed line counts and a unified diff when snapshot contents are available.
- `plan_step` and optional `subtask_id` to associate the change with task progress.
- `diff_truncated` when the event-level diff budget is reached.

## Privacy and size limits

Diff text is capped at 30,000 characters per event. A file whose snapshot content is unavailable still gets a metadata entry with `diff_available=false`. The existing integrity journal remains the source for guarded rollback; the UI should treat diffs as review material, not as rollback instructions.

Diffs can contain source code, configuration values, or other project text. Applications should display them only in the context of the user's local project/task permissions and avoid sending them to telemetry or external analytics.

## UI integration

Task timelines can render `file_change` as a grouped file-change card with operation, verification status, line counts, and an expandable unified diff. Group entries by task event rather than inferring a transaction from adjacent events. A missing diff is not a failed edit; it means snapshot bytes were unavailable.
