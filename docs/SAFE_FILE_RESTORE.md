# Safe file restore and conflict-aware recovery

The workspace layer exposes two operations for a previously journaled `integrity_change` record:

- `preview_file_change_restore(root, change)` builds a non-mutating preview.
- `restore_file_change(root, change, approved=True)` applies the restore and returns a separate integrity record that can be used to undo the restore.

## Safety contract

1. The record must contain a workspace-relative path, a boolean `exists_before`, and the before-image bytes in validated Base64 when the file existed.
2. Before-image bytes are checked against `sha256_before`; the recorded after fingerprint is validated before use.
3. Absolute paths, parent traversal, Windows drive paths, symlink traversal, and special files are rejected.
4. Preview compares the current on-disk SHA-256 with the recorded `sha256_after`. A mismatch is reported as a conflict and is not restorable.
5. The restore API refuses to mutate unless its caller passes `approved=True`. This flag is an enforcement boundary for the application layer, not a substitute for obtaining actual user consent in the UI.
6. The current fingerprint is checked again immediately before mutation. File replacement uses a same-directory temporary file, flush/fsync, and atomic replace; the restored bytes are read back.
7. A successful restore returns an undo record describing the exact state replaced by the restore. The existing guarded rollback operation can reverse that record only while the restored file still matches its recorded after fingerprint.

The API is deliberately one-file-at-a-time. A UI should show the preview and conflict status, ask for explicit user confirmation, then call the restore operation. If a conflict is reported, it must not offer a force-overwrite path by default; the user should inspect and reconcile the current file first.

## Limitations

The fingerprint check is optimistic concurrency control. The library revalidates immediately before mutation, but portable filesystem APIs cannot prevent an unrelated process from writing in the tiny interval between that check and the atomic replacement. The application should keep the operation short and clearly report conflicts. Binary files are restorable byte-for-byte, but the preview omits textual diffs for binary content.

No automatic restore is triggered by task failure, retry, or UI rendering. A restore always requires a separate approval action.
