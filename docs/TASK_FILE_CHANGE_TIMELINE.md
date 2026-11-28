# Task file-change timeline

The Tasks view consumes the agent's `file_change` core events and renders a review panel below the execution graph.

## Displayed information

- File path and operation (`write_file`, `append_file`, `replace_in_file`, or `apply_patch`).
- Change kind: created, modified, or deleted.
- Verification status and line addition/removal counts.
- Plan step and subtask association when present.
- Expandable unified diff with added, removed, hunk, and file-header styling.
- Expandable before/after SHA-256 fingerprints.

## Runtime contract

The frontend expects `core.event` messages with `payload.event_type === "file_change"` and `payload.data.files` as an array. Each entry is validated before rendering; malformed or unrelated events are ignored. Events without available diff bytes still display metadata and fingerprints.

The panel shows the 30 most recent file-change events. It does not execute file writes, apply patches, or perform rollback. Those actions remain responsibilities of the backend's validated filesystem and integrity journal. Diff content is treated as untrusted project text and rendered as escaped React text, never as HTML.

## Build

Run `npm run typecheck` and `npm run build` from `frontend/` to validate the TypeScript and Vite application.
