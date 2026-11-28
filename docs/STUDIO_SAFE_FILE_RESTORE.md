# Studio safe file restore

The Tasks file-change timeline now offers a restore preview for each recorded file change when the corresponding `integrity_change` before-image is available in the runtime event history.

## Command flow

- `files.restore.preview`: validates the project root and asks the workspace layer for a read-only preview. The Core stores the preview and immutable change record under a short-lived, one-use preview ID.
- `files.restore.apply`: accepts only a stored preview ID, rechecks the current file fingerprint, and calls the restore API only when the UI sends explicit `approved: true` after the user presses Confirm.
- `files.restore.cancel`: discards an unused preview.
- `files.restore.undo`: applies the guarded inverse record created by a successful restore, again requiring a direct user action and fingerprint validation.

All commands are scoped to the active runtime workspace. Preview and apply responses are correlated by command ID. Preview diffs are capped at 30,000 characters, and binary files are identified without attempting to render their contents.

## UI behavior

The file-change card offers a preview action. The modal shows the current-versus-restored diff, whether the file exists on each side, and a conflict warning when the current fingerprint no longer matches the recorded after-state. A conflict disables the confirmation button. Successful restores refresh the project tree and the open editor buffer; the resulting undo action is also guarded against later edits.

Older or oversized history events may not contain the before-image because runtime event payloads are bounded. In that case the UI reports that the original snapshot is unavailable rather than attempting a best-effort overwrite.

## Safety notes

The UI never sends file bytes to a direct filesystem command. The Core validates the active workspace, keeps the preview record server-side for the lifetime of the runtime process, and consumes it once. The restore API rechecks the SHA-256 immediately before its atomic replacement/deletion. This is optimistic concurrency control; portable filesystem APIs cannot completely prevent a separate process from writing in the tiny interval between the final check and replacement.

No restore occurs on card expansion, diff viewing, task replay, task failure, or application startup. A separate confirmation action is required for each restore and undo.
