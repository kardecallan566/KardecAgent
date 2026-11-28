# Filesystem Operations Audit

This document describes the workspace file operations and the hardening in this
change set. It is a code-path review, not a claim that every filesystem edge
case is impossible.

## Execution path

1. `agent/loop.py` creates the approved plan and passes the active workspace
   and optional subtask scope into the executor.
2. `agent/tools_schema.py` validates the tool name, required arguments,
   argument types, and approved plan step.
3. `agent/executor.py` enforces subtask scope, captures workspace snapshots,
   executes the requested operation, and records integrity evidence.
4. `tools/filesystem.py` performs bounded UTF-8 filesystem operations.
5. `tools/patch.py` parses unified diffs, validates context, prepares all
   affected files, and applies guarded writes/deletions.
6. `tools/workspace.py` captures byte-level snapshots, verifies SHA-256
   fingerprints, and supports guarded recovery after failed execution.

## Supported operations

| Tool | Implementation | Purpose |
|---|---|---|
| `list_files` | `ProjectFilesystem.list_files` | List files under a workspace-relative directory |
| `read_file` | `ProjectFilesystem.read_file` | Read UTF-8 file content |
| `open_file` | `AgentExecutor._execute_tool` | Request opening a file in the Studio editor |
| `write_file` | `ProjectFilesystem.write_file` | Create or intentionally rewrite a file |
| `create_directory` | `ProjectFilesystem.create_directory` | Create nested directories |
| `append_file` | `ProjectFilesystem.append_file` | Append content with optional stale-read guard |
| `replace_in_file` | `ProjectFilesystem.replace_in_file` | Replace exact text with optional stale-read guard |
| `apply_patch` | `apply_unified_patch` | Apply a validated multi-file unified diff |

## Safety and integrity

- Paths must be relative to the configured workspace; parent traversal,
  drive-qualified paths, and symbolic links are rejected.
- Writes use a temporary file in the destination directory, flush and fsync
  the temporary content, atomically replace the target, and read back bytes.
- Write, append, replace, and delete operations support SHA-256 preconditions
  to detect stale reads or concurrent modifications.
- The executor records before/after snapshots and verifies changed artifacts
  from disk before accepting step completion.
- Patch application validates every hunk before mutation and uses
  compare-and-swap fingerprints for each target.
- If a multi-file patch commit fails, already-applied files are rolled back
  only while their expected patch result is still present. Concurrent external
  edits are preserved and reported rather than overwritten.

## Recovery boundaries

Multi-file filesystem operations cannot be made globally atomic by the
underlying filesystem API. Patch rollback is best-effort across multiple paths:
a process crash, power loss, or concurrent external mutation can still prevent
complete rollback. The result reports rollback failures instead of claiming
success. Workspace recovery similarly refuses to overwrite files whose
fingerprints no longer match the state it is authorized to restore.

## Verification protocol

The agent is instructed to inspect the target, choose the smallest suitable
mutation, read every changed file back, and provide evidence before completing
a plan step. A successful tool response alone is not accepted as proof of
artifact correctness.
